# routers/ai_router.py
import os
import json
import re
import time
import traceback
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Form, Request, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, load_only
from sqlalchemy import text, func, or_
from google import genai
from google.genai import types

from app.database import get_db, get_logs_db
from app import models
from auth import get_current_user
from routers.activity_logger import record_neon_activity
from services.hybrid_mailer import send_email_async, send_email_background

from routers.nominal_roll import (
    calculate_exact_years,
    calculate_deployment_length_bracket,
    normalize_personnel_status,
    normalize_station_name,
    is_invalid_roster_entry,
)

try:
    from embedding_service import get_embedding_vector
except ImportError:
    from app.embedding_service import get_embedding_vector

router = APIRouter(prefix="/api/v1/ai", tags=["Tactical AI Console"])

EAT_TZ = timezone(timedelta(hours=3))

_RETRYABLE_STATUS_CODES = {404, 408, 429, 500, 502, 503, 504}
_RETRYABLE_PHRASES = (
    "NOT_FOUND",
    "RESOURCE_EXHAUSTED",
    "UNAVAILABLE",
    "OVERLOADED",
    "INTERNAL",
    "ABORTED",
    "DEADLINE_EXCEEDED",
    "TIMED OUT",
    "TIMEOUT",
    "TEMPORARILY UNAVAILABLE",
    "CONNECTION RESET",
    "CONNECTION ABORTED",
)


def _get_candidate_models() -> List[str]:
    env_primary = (os.getenv("GEMINI_MODEL") or "").strip()
    env_fallbacks = [
        m.strip()
        for m in (os.getenv("GEMINI_FALLBACK_MODELS") or "").split(",")
        if m.strip()
    ]
    defaults = [
        "gemini-helium",
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
    ]
    ordered = ([env_primary] if env_primary else []) + env_fallbacks + defaults

    seen = set()
    result = []
    for model_name in ordered:
        clean = model_name.removeprefix("models/").strip()
        if (
            clean
            and clean not in seen
            and not clean.startswith("gemini-2.0")
            and not clean.startswith("gemini-2.5")
        ):
            seen.add(clean)
            result.append(clean)
    return result


def _make_gen_config(
    system_instruction: str,
    tools: Optional[list] = None,
    model_name: str = "",
) -> types.GenerateContentConfig:
    kwargs: Dict[str, Any] = {"system_instruction": system_instruction}
    if tools:
        kwargs["tools"] = tools

    m = (model_name or "").lower()
    try:
        if any(tag in m for tag in ("gemini-helium", "gemini-4", "gemini-3.")):
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="low")
    except Exception:
        pass
    return types.GenerateContentConfig(**kwargs)


def _format_friendly_ai_error(err: Optional[Exception]) -> str:
    if not err:
        return "AI service is temporarily unavailable. Please try again shortly."
    msg = str(err).upper()
    if any(k in msg for k in ("503", "UNAVAILABLE", "OVERLOADED", "429", "RESOURCE_EXHAUSTED")):
        return "AI service is temporarily busy due to high demand. Please try again in 20–30 seconds."
    if any(k in msg for k in ("404", "NOT_FOUND")):
        return "Configured AI model is unavailable. Command ICT should verify GEMINI_MODEL / GEMINI_FALLBACK_MODELS."
    if any(k in msg for k in ("TIMEOUT", "DEADLINE_EXCEEDED")):
        return "AI request timed out. Please retry with a shorter or more specific query."
    if any(k in msg for k in ("401", "403", "UNAUTHENTICATED", "PERMISSION_DENIED")):
        return "AI service authentication failed. Command ICT should verify GEMINI_API_KEY."
    return "AI processing encountered a temporary error. Please try again shortly."


def _make_genai_client(api_key: str) -> genai.Client:
    """Caps SDK timeout and disables hidden SDK retry loops so fallback switching stays fast."""
    try:
        http_opts = types.HttpOptions(
            timeout=20000,
            retry_options=types.HttpRetryOptions(attempts=1),
        )
        return genai.Client(api_key=api_key, http_options=http_opts)
    except Exception:
        return genai.Client(api_key=api_key, http_options={"timeout": 20000})


def _make_gen_config(
    system_instruction: str,
    tools: Optional[list] = None,
    model_name: str = "",
) -> types.GenerateContentConfig:
    kwargs: Dict[str, Any] = {"system_instruction": system_instruction}
    if tools:
        kwargs["tools"] = tools

    m = (model_name or "").lower()
    try:
        if "2.5" in m:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        elif "3." in m:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="low")
    except Exception:
        pass
    return types.GenerateContentConfig(**kwargs)


def _generate_content_with_fallback(
    client: genai.Client,
    contents: Any,
    system_instruction: str,
    tools: Optional[list] = None,
    max_attempts_per_model: int = 2,
):
    last_err = None
    candidates = _get_candidate_models()
    for m_idx, model_name in enumerate(candidates):
        cfg = _make_gen_config(system_instruction, tools=tools, model_name=model_name)
        for attempt in range(max_attempts_per_model):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=cfg,
                )
                if resp is not None:
                    return resp, model_name
            except Exception as err:
                last_err = err
                print(f"[AI Fallback] model={model_name} attempt={attempt + 1} failed: {err}")
                if not _is_retryable_model_error(err):
                    raise
                msg = str(err).upper()
                if "404" in msg or "NOT_FOUND" in msg:
                    break
                if attempt < max_attempts_per_model - 1:
                    time.sleep(0.8 * (attempt + 1))
                elif m_idx < len(candidates) - 1:
                    time.sleep(0.4)
    raise RuntimeError(_format_friendly_ai_error(last_err))


MANUAL_KEYWORDS = (
    "how do i", "how to", "where is", "what is", "guide", "manual", "steps",
    "help", "error", "glitch", "crash", "cannot", "can't", "failed", "why",
    "lockout", "otp", "desk verification", "dns", "zip password", "decrypt",
    "failover", "gmail", "email not", "read-only", "observer", "update button",
    "statement", "sign up", "signup", "password reset", "forgot", "policy",
)

LIVE_DB_KEYWORDS = (
    "today", "yesterday", "this week", "last week", "recent", "latest", "count",
    "how many", "total", "summary", "summarize", "list", "show", "active",
    "999", "eru", "dispatch", "response time", "handover", "desk", "lockup",
    "lock-up", "suspect", "overstay", "crime", "case", "sd ref", "crb",
    "exhibit", "impounded", "accident", "agric", "arrest", "remand", "convict",
    "nominal roll", "census", "rank", "manpower", "officer", "overdue", "rotation",
    "station", "region", "mukono", "kawempe", "seeta", "katwe", "jinja road",
    "document", "uploaded", "report", "stats", "statistics",
)


def _needs_manual_rag(prompt: str) -> bool:
    p = (prompt or "").lower()
    return any(k in p for k in MANUAL_KEYWORDS)


def _needs_live_db(prompt: str) -> bool:
    p = (prompt or "").lower()
    return any(k in p for k in LIVE_DB_KEYWORDS)


class QueryPayload(BaseModel):
    prompt: str
    target_region: str = "ALL REGIONS"
    target_station: str = "ALL STATIONS"


class PublicQueryPayload(BaseModel):
    prompt: str
    history: Optional[List[Dict[str, str]]] = None


class DiagnosisVerificationPayload(BaseModel):
    glitch_category: str
    page_name: str
    element_point: str
    description: str
    console_logs: list[str] = []
    network_errors: list[str] = []


# ====================================================================
# 1. CLEARANCE & GOVERNANCE HELPERS
# ====================================================================
def _parse_user_perms(user) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def is_db_query_globally_enabled(user, db: Session) -> bool:
    role = (user.role or "").upper()
    if role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]:
        return True

    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel:
        return True
    config = db.query(ConfigModel).filter(ConfigModel.config_key == "ai_database_query_enabled").first()
    if config and str(config.config_value).lower() == "false":
        return False
    return True


def check_ai_db_query_clearance(user) -> bool:
    role = (user.role or "").upper()
    if role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]:
        return True

    perms = _parse_user_perms(user)
    is_super_tier = role == "ADMIN"
    has_delegated_power = (
        perms.get("can_approve") is True
        or perms.get("system_admin") is True
        or perms.get("ai_hr_access") is True
    )
    return is_super_tier or has_delegated_power


def _is_global_eru_999_ai_user(user) -> bool:
    if not user:
        return False

    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    reg = str(getattr(user, "region", "") or "").strip().upper()
    stn = str(getattr(user, "station", "") or "").strip().upper()
    perms = _parse_user_perms(user)

    if "A/2408" in fnum or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "IGP", "DIGP"}:
        return True

    if any(
        perms.get(k) is True
        for k in ("eru_999_global", "global_open", "bypass_jurisdiction", "view_global_roster", "global_observer")
    ):
        return True

    if role in {"RPC", "DEPUTY_RPC", "D_RPC", "DEPUTY COMMANDER", "REGIONAL_ADMIN"}:
        return False
    if any(kw in pos for kw in ("RPC", "D/RPC", "DEP RPC", "DEPUTY RPC", "REGIONAL COMMANDER")):
        return False

    if any(
        kw in pos
        for kw in (
            "KMP COMMANDER",
            "DEPUTY KMP COMMANDER",
            "COMD KMP",
            "DEPUTY COMD KMP",
            "KMP ADMIN",
            "ADMIN KMP",
            "KMP OPERATIONS",
            "OPERATIONS KMP",
            "KMP OPS",
            "DIRECTOR OPS",
            "DIRECTOR OPERATIONS",
            "KMP 999",
            "999 ERU COMMANDER",
            "COMMANDER ERU 999",
        )
    ):
        return True

    return reg in {"KMP HEADQUARTERS", "POLICE HEADQUARTERS"} and any(
        "999" in f or "ERU" in f for f in (pos, stn, fnum)
    )


def check_ai_eru_999_clearance(user) -> bool:
    if not user:
        return False
    role = (getattr(user, "role", "") or "").strip().upper()
    pos = (getattr(user, "position", "") or "").strip().upper()
    stn = (getattr(user, "station", "") or "").strip().upper()
    fnum = (getattr(user, "fnum", "") or "").strip().upper()
    perms = _parse_user_perms(user)

    if "A/2408" in fnum or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}:
        return True
    if perms.get("acc_eru_999") is False:
        return False
    if any(perms.get(k) is True for k in ("acc_eru_999", "eru_999_global", "global_open", "global_observer")):
        return True

    if role in {"RPC", "DEPUTY_RPC", "D_RPC", "DEPUTY COMMANDER"}:
        return True
    if any(
        kw in pos
        for kw in (
            "RPC", "D/RPC", "DEP RPC", "DEPUTY RPC", "REGIONAL COMMANDER", "DEPUTY COMMANDER",
            "KMP COMMANDER", "DEPUTY KMP COMMANDER", "COMD KMP",
            "KMP ADMIN", "ADMIN KMP", "KMP OPERATIONS", "OPERATIONS KMP", "KMP OPS",
            "DIRECTOR OPS", "DIRECTOR OPERATIONS",
        )
    ):
        return True
    if any("999" in f or "ERU" in f for f in (role, pos, stn, fnum)):
        return True
    return False


def check_diagnostic_clearance(user) -> bool:
    role = (user.role or "").strip().upper()
    pos = (user.position or "").strip().upper()
    return (
        role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or "KMP COMMANDER" in pos
        or "DEPUTY KMP COMMANDER" in pos
    )


def _parse_history(raw_history: Optional[str]) -> List[Dict[str, str]]:
    if not raw_history:
        return []
    try:
        parsed = json.loads(raw_history) if isinstance(raw_history, str) else raw_history
        if not isinstance(parsed, list):
            return []
        cleaned = []
        for item in parsed[-8:]:  # Keep last 8 turns for fast context
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "user")).strip().lower()
            content = str(item.get("content", item.get("text", ""))).strip()
            if content:
                mapped_role = "model" if role in ("assistant", "model", "ai") else "user"
                if cleaned and cleaned[-1]["role"] == mapped_role:
                    cleaned[-1]["content"] = (cleaned[-1]["content"] + "\n" + content)[:1500]
                else:
                    cleaned.append({"role": mapped_role, "content": content[:1500]})
        # Avoid leading model turn without a preceding user turn
        while cleaned and cleaned[0]["role"] == "model":
            cleaned.pop(0)
        return cleaned
    except Exception:
        return []


def _build_conversation_contents(
    history: List[Dict[str, str]],
    prompt: str,
    file_bytes: Optional[bytes] = None,
    file_mime: Optional[str] = None,
) -> List[types.Content]:
    contents: List[types.Content] = []
    for turn in history:
        contents.append(
            types.Content(
                role=turn["role"],
                parts=[types.Part.from_text(text=turn["content"])],
            )
        )

    user_parts = [types.Part.from_text(text=prompt)]
    if file_bytes and file_mime:
        user_parts.append(types.Part.from_bytes(data=file_bytes, mime_type=file_mime))

    contents.append(types.Content(role="user", parts=user_parts))
    return contents


def _extract_suggested_followups(reply_text: str) -> tuple[str, List[str]]:
    if not reply_text:
        return "", []
    match = re.search(r"(?:^|\n)FOLLOWUPS:\s*(.+)$", reply_text.strip(), flags=re.IGNORECASE)
    if not match:
        return reply_text.strip(), []
    chips = [c.strip(" -•") for c in match.group(1).split("|") if c.strip()]
    clean_text = reply_text[: match.start()].strip()
    return clean_text, chips[:3]


# ====================================================================
# 2. FAST SINGLE-PASS MANUAL RAG & ON-DEMAND DATABASE TOOLS
# ====================================================================
def _fetch_manual_context(
    db: Session,
    query_text: str,
    current_page: Optional[str],
    tracker: Dict[str, Any],
    limit: int = 3,
) -> str:
    """Single-pass pgvector retrieval from manual_chunks (avoids extra Gemini tool round-trip)."""
    try:
        active_mod = (current_page or "").strip()
        search_input = f"{active_mod} {query_text}".strip()
        vec = get_embedding_vector(search_input)

        rows = db.execute(
            text("""
                SELECT section_title, page_number, module_key, content
                FROM manual_chunks
                ORDER BY
                    (CASE WHEN :mod <> '' AND LOWER(module_key) = LOWER(:mod) THEN 0.08 ELSE 0 END)
                    + (1 - (embedding <=> CAST(:vec AS vector))) DESC
                LIMIT :lim
            """),
            {"vec": str(vec), "mod": active_mod, "lim": limit},
        ).fetchall()

        if not rows:
            return ""

        tracker["tools_used"].append("KMP Master Manual")
        for r in rows:
            src = {"section": r.section_title, "page": r.page_number}
            if src not in tracker["sources"]:
                tracker["sources"].append(src)

        return (
            "OFFICIAL KMP MASTER MANUAL EXCERPTS:\n"
            + "\n\n".join(
                f"[{r.section_title} | Page {r.page_number}]\n{str(r.content)[:950]}"
                for r in rows
            )
        )
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"Manual RAG: {str(e)}")
        return ""


def _build_user_scoped_tools(
    db: Session,
    current_user: models.Users,
    is_top_admin: bool,
    has_ai_hr_access: bool,
    can_view_confidential_hr: bool,
    tracker: Dict[str, Any],
):
    user_station_val = str(current_user.station).strip().upper() if current_user.station else "HQ"
    user_reg_val = str(getattr(current_user, "region", "") or "").strip().upper()
    is_global_eru = is_top_admin or _is_global_eru_999_ai_user(current_user)

    def query_eru_999_dispatches(
        region: str = "",
        unit: str = "",
        category: str = "",
        date_str: str = "",
        search: str = "",
        limit: int = 25,
    ) -> str:
        """Query live 999 ERU emergency dispatches, response times, and category breakdowns.
        date_str accepts 'TODAY', 'DD/MM/YYYY', or empty for recent entries.
        """
        tracker["tools_used"].append("999 ERU Ledger")
        if not check_ai_eru_999_clearance(current_user):
            return "ACCESS_DENIED: User does not have 999 ERU clearance."
        try:
            EruModel = getattr(models, "Eru999Incident", None)
            if not EruModel:
                return "999 ERU table is not configured."

            q = db.query(EruModel)
            if not is_global_eru:
                if not user_reg_val:
                    return "ACCESS_DENIED: Your account has no assigned region for 999 ERU."
                if hasattr(EruModel, "region"):
                    q = q.filter(func.upper(EruModel.region) == user_reg_val)
            elif region and region.strip().upper() not in ("ALL", "ALL REGIONS"):
                q = q.filter(func.upper(EruModel.region) == region.strip().upper())

            if unit and unit.strip().upper() not in ("ALL", "ALL UNITS"):
                q = q.filter(func.upper(EruModel.unit).ilike(f"%{unit.strip().upper()}%"))
            if category and category.strip().upper() not in ("ALL", "ALL CATEGORIES"):
                q = q.filter(func.upper(EruModel.category).ilike(f"%{category.strip().upper()}%"))

            d_filter = (date_str or "").strip().upper()
            if d_filter == "TODAY":
                d_filter = datetime.now(EAT_TZ).strftime("%d/%m/%Y")
            if d_filter and hasattr(EruModel, "date"):
                q = q.filter(EruModel.date == d_filter)

            recs = q.order_by(EruModel.id.desc()).limit(min(max(limit, 1), 50)).all()
            if search and search.strip():
                s = search.strip().upper()
                recs = [
                    r for r in recs
                    if s in f"{r.eru_ref} {r.category} {r.incident} {r.place_location} {r.responsible_officer} {r.unit}".upper()
                ]

            if not recs:
                scope_lbl = f" for {d_filter}" if d_filter else ""
                return f"No matching 999 ERU dispatches found{scope_lbl}."

            tracker["records_scanned"] += len(recs)
            cat_counts: Dict[str, int] = {}
            resp_mins: List[int] = []
            lines = []
            for r in recs:
                cat = str(getattr(r, "category", "CRIMINAL ACTIVITY") or "CRIMINAL ACTIVITY").strip().upper()
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
                if getattr(r, "response_minutes", None) is not None:
                    resp_mins.append(int(r.response_minutes))
                lines.append(
                    f"- [{r.region}/{r.unit}] {r.eru_ref} | {r.date} | {r.time_of_reporting}->{r.response_time} "
                    f"({r.response_minutes} mins) | {cat} | {r.incident} @ {r.place_location} | "
                    f"Officer: {r.responsible_officer} | Vehicle: {r.patrol_vehicle or 'N/A'}"
                )

            avg_resp = round(sum(resp_mins) / len(resp_mins), 1) if resp_mins else 0
            return (
                f"999 ERU Summary ({len(recs)} records | Avg Response: {avg_resp} mins | Categories: {json.dumps(cat_counts)}):\n"
                + "\n".join(lines[:25])
            )
        except Exception as e:
            db.rollback()
            tracker["errors"].append(f"999 ERU: {str(e)}")
            return f"Error querying 999 ERU: {str(e)}"

    def query_charge_office_status(station: str = "", include_desks: bool = True, limit: int = 20) -> str:
        """Query Charge Office Station Diary handovers and active locked 12-hour desk sessions."""
        tracker["tools_used"].append("Charge Office Diary & Desks")
        out_parts = []
        try:
            COHandoverModel = getattr(
                models, "ChargeOfficeShiftHandover", getattr(models, "ChargeOfficeHandovers", None)
            )
            if COHandoverModel:
                q = db.query(COHandoverModel)
                if not is_top_admin and hasattr(COHandoverModel, "station"):
                    q = q.filter(func.upper(COHandoverModel.station) == user_station_val)
                elif station and station.strip().upper() not in ("ALL", "ALL STATIONS"):
                    q = q.filter(func.upper(COHandoverModel.station).ilike(f"%{station.strip().upper()}%"))
                co_recs = q.order_by(COHandoverModel.id.desc()).limit(min(max(limit, 1), 30)).all()
                tracker["records_scanned"] += len(co_recs)
                if co_recs:
                    out_parts.append(
                        "Charge Office Handovers:\n"
                        + "\n".join(
                            f"- [{r.region}/{r.station}] SD {r.sd_ref} | {r.date_recorded} {r.time_recorded} | "
                            f"{r.shift_label} | By: {r.created_by_account} | {str(r.handover_narrative or '')[:140]}"
                            for r in co_recs
                        )
                    )

            if include_desks:
                CODeskModel = getattr(models, "ChargeOfficeDeskSession", None)
                if CODeskModel:
                    dq = db.query(CODeskModel).filter(CODeskModel.active == True)
                    if not is_top_admin and hasattr(CODeskModel, "station"):
                        dq = dq.filter(func.upper(CODeskModel.station) == user_station_val)
                    elif station and station.strip().upper() not in ("ALL", "ALL STATIONS"):
                        dq = dq.filter(func.upper(CODeskModel.station).ilike(f"%{station.strip().upper()}%"))
                    desks = dq.order_by(CODeskModel.id.desc()).limit(25).all()
                    tracker["records_scanned"] += len(desks)
                    if desks:
                        out_parts.append(
                            "Active Locked Desks:\n"
                            + "\n".join(
                                f"- [{d.region}/{d.station}] {d.account_fnum} ({d.desk_label}) | Verified: {d.is_verified} | "
                                f"Officer: {d.desk_officer_rank} {d.desk_officer_name} ({d.desk_officer_fnum}) | Expires: {d.shift_expires_at}"
                                for d in desks
                            )
                        )
            return "\n\n".join(out_parts) if out_parts else "No Charge Office records found for that scope."
        except Exception as e:
            db.rollback()
            tracker["errors"].append(f"Charge Office: {str(e)}")
            return f"Error querying Charge Office: {str(e)}"

    def query_lockup_matrix(station: str = "", limit: int = 25) -> str:
        """Query Daily Suspects Lock-up Matrix (suspects, male/female counts, >3 days overstays)."""
        tracker["tools_used"].append("Daily Lock-up Matrix")
        try:
            LockupModel = getattr(models, "Lockup_Matrix", getattr(models, "LockupMatrix", getattr(models, "SuspectLockup", None)))
            if not LockupModel:
                return "Lock-up Matrix table not configured."
            q = db.query(LockupModel)
            if not is_top_admin and hasattr(LockupModel, "station"):
                q = q.filter(func.upper(LockupModel.station) == user_station_val)
            elif station and station.strip().upper() not in ("ALL", "ALL STATIONS"):
                q = q.filter(func.upper(LockupModel.station).ilike(f"%{station.strip().upper()}%"))
            recs = q.order_by(LockupModel.id.desc()).limit(min(max(limit, 1), 40)).all()
            if not recs:
                return "No lock-up matrix records found."
            tracker["records_scanned"] += len(recs)
            return "Lock-up Matrix:\n" + "\n".join(
                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] Date: {getattr(r, 'date', 'N/A')} | "
                f"Total: {getattr(r, 'suspects', 0)} (M:{getattr(r, 'male_count', 0)}, F:{getattr(r, 'female_count', 0)}) | "
                f">3 Days: {getattr(r, 'detention_3days_over', 0)}"
                for r in recs
            )
        except Exception as e:
            db.rollback()
            tracker["errors"].append(f"Lockup: {str(e)}")
            return f"Error querying Lock-up Matrix: {str(e)}"

    def query_crime_and_ops_stats(domain: str = "ALL", station: str = "", keyword: str = "") -> str:
        """Query Crime Reports, Disruptive OPS Statistics, Impounded Exhibits, Traffic Accidents, or Agricultural Crimes.
        domain can be: CRIME, OPS, EXHIBITS, ACCIDENTS, AGRIC, or ALL.
        """
        tracker["tools_used"].append(f"Ops & Crime ({domain.upper()})")
        dom = (domain or "ALL").strip().upper()
        stn_filter = station.strip().upper() if station else ""
        parts = []

        def _scope(q, Model):
            if not is_top_admin and hasattr(Model, "station"):
                return q.filter(func.upper(Model.station) == user_station_val)
            if stn_filter and stn_filter not in ("ALL", "ALL STATIONS") and hasattr(Model, "station"):
                return q.filter(func.upper(Model.station).ilike(f"%{stn_filter}%"))
            return q

        try:
            if dom in ("ALL", "CRIME"):
                CrimeModel = getattr(models, "Crime_Reports", getattr(models, "CrimeReports", None))
                if CrimeModel:
                    q = _scope(db.query(CrimeModel), CrimeModel)
                    offence_col = getattr(CrimeModel, "offence_category", None) or getattr(CrimeModel, "offence", None)
                    narrative_col = getattr(CrimeModel, "narrative", None)
                    if keyword:
                        kw = f"%{keyword.strip()}%"
                        conds = []
                        if offence_col is not None:
                            conds.append(offence_col.ilike(kw))
                        if narrative_col is not None:
                            conds.append(narrative_col.ilike(kw))
                        if conds:
                            q = q.filter(or_(*conds))
                    recs = q.order_by(CrimeModel.id.desc()).limit(20).all()
                    tracker["records_scanned"] += len(recs)
                    if recs:
                        parts.append(
                            "Crime Registry:\n"
                            + "\n".join(
                                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] {getattr(r, 'sd_ref', '')} | "
                                f"{getattr(r, 'offence_category', None) or getattr(r, 'offence', 'N/A')}: {str(getattr(r, 'narrative', ''))[:120]}"
                                for r in recs
                            )
                        )

            if dom in ("ALL", "OPS"):
                StatsModel = getattr(models, "Operational_Statistics", getattr(models, "OperationalStatistics", None))
                if StatsModel:
                    recs = _scope(db.query(StatsModel), StatsModel).order_by(StatsModel.id.desc()).limit(15).all()
                    tracker["records_scanned"] += len(recs)
                    if recs:
                        parts.append(
                            "Disruptive OPS:\n"
                            + "\n".join(
                                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] {getattr(r, 'date', '')} | "
                                f"Arr={getattr(r, 'arrested', 0)}, Rem={getattr(r, 'remanded', 0)}, Conv={getattr(r, 'convicted', 0)}"
                                for r in recs
                            )
                        )

            if dom in ("ALL", "EXHIBITS"):
                ExModel = getattr(
                    models,
                    "Impounded_Exhibits",
                    getattr(models, "Exhibits", getattr(models, "ImpoundedExhibits", None)),
                )
                if ExModel:
                    recs = _scope(db.query(ExModel), ExModel).order_by(ExModel.id.desc()).limit(15).all()
                    tracker["records_scanned"] += len(recs)
                    if recs:
                        parts.append(
                            "Impounded Exhibits:\n"
                            + "\n".join(
                                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] Reg: {getattr(r, 'reg_no', 'N/A')} | "
                                f"{getattr(r, 'type_make', getattr(r, 'category', 'N/A'))} | Status: {getattr(r, 'status', 'UNKNOWN')}"
                                for r in recs
                            )
                        )

            if dom in ("ALL", "ACCIDENTS"):
                AccModel = getattr(models, "Accidents_Statistics", getattr(models, "AccidentsStatistics", None))
                if AccModel:
                    recs = _scope(db.query(AccModel), AccModel).order_by(AccModel.id.desc()).limit(15).all()
                    tracker["records_scanned"] += len(recs)
                    if recs:
                        parts.append(
                            "Traffic Accidents:\n"
                            + "\n".join(
                                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] Minor:{getattr(r, 'minor', 0)}, "
                                f"Serious:{getattr(r, 'serious', 0)}, Fatal:{getattr(r, 'fatal', 0)}, Victims:{getattr(r, 'victims', 0)}"
                                for r in recs
                            )
                        )

            if dom in ("ALL", "AGRIC"):
                AgricModel = getattr(
                    models, "Agricultural_Crime_Summary",
                    getattr(models, "AgriculturalCrimeSummary", getattr(models, "AgricCrimesStatistics", None)),
                )
                if AgricModel:
                    recs = _scope(db.query(AgricModel), AgricModel).order_by(AgricModel.id.desc()).limit(15).all()
                    tracker["records_scanned"] += len(recs)
                    if recs:
                        parts.append(
                            "Agricultural Crimes:\n"
                            + "\n".join(
                                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] {getattr(r, 'agric_crime_report', 'N/A')}: "
                                f"Stolen={getattr(r, 'number_count', 0)}, Rec={getattr(r, 'recoveries', 0)}"
                                for r in recs
                            )
                        )

            return "\n\n".join(parts) if parts else "No matching operational records found."
        except Exception as e:
            db.rollback()
            tracker["errors"].append(f"Ops/Crime: {str(e)}")
            return f"Error querying operational stats: {str(e)}"

    def query_nominal_roll_analytics(search_term: str = "", overdue_rotation_only: bool = False) -> str:
        """Query Nominal Roll workforce analytics, rank/gender/station distributions, or look up specific officers."""
        tracker["tools_used"].append("Nominal Roll HR")
        if not has_ai_hr_access:
            return "ACCESS_DENIED: User does not have AI Nominal Roll HR clearance."
        try:
            HrModel = getattr(models, "Nominal_Roll", getattr(models, "NominalRoll", None))
            if not HrModel:
                return "Nominal Roll table not configured."

            base_q = db.query(HrModel)
            if not is_top_admin and hasattr(HrModel, "station"):
                base_q = base_q.filter(func.upper(HrModel.station) == user_station_val)

            # Fast SQL-filtered lookup when searching for a specific officer/station/rank
            if search_term and search_term.strip() and not overdue_rotation_only:
                kw = f"%{search_term.strip()}%"
                conds = []
                for col_name in ("f_num", "fnum", "name", "ipps", "station", "region", "rank"):
                    col = getattr(HrModel, col_name, None)
                    if col is not None:
                        conds.append(col.ilike(kw))
                if conds:
                    matches = [r for r in base_q.filter(or_(*conds)).limit(25).all() if not is_invalid_roster_entry(r)][:20]
                    tracker["records_scanned"] += len(matches)
                    if not matches:
                        return f"No officers matched '{search_term}' in your jurisdiction."
                    lines = []
                    for r in matches:
                        srv_y = calculate_exact_years(getattr(r, "doe", None))
                        dep_y = calculate_exact_years(getattr(r, "do_post", getattr(r, "dopost", None)))
                        line = (
                            f"- {getattr(r, 'f_num', getattr(r, 'fnum', 'N/A'))} {getattr(r, 'rank', '')} {getattr(r, 'name', '')} | "
                            f"{getattr(r, 'station', '')}/{getattr(r, 'region', '')} | Pos: {getattr(r, 'position', 'N/A')} | "
                            f"Status: {getattr(r, 'status', 'ACTIVE')} | Service: {srv_y}y | At Station: {dep_y}y"
                        )
                        if can_view_confidential_hr:
                            line += f" | [CONFIDENTIAL] Contact:{getattr(r, 'contact', 'N/A')} NIN:{getattr(r, 'nin', 'N/A')}"
                        lines.append(line)
                    return f"Matched Officers ({len(lines)}):\n" + "\n".join(lines)

            # Low-memory summary scan using only required columns + yield_per
            summary_cols = [
                getattr(HrModel, c)
                for c in ("id", "f_num", "fnum", "rank", "name", "sex", "status", "station", "region", "do_post", "dopost")
                if hasattr(HrModel, c)
            ]
            scan_q = base_q.options(load_only(*summary_cols)) if summary_cols else base_q

            rank_dist, sex_dist, status_dist, station_dist = {}, {}, {}, {}
            overdue_matches = []
            total_active = 0

            for r in scan_q.yield_per(500):
                if is_invalid_roster_entry(r):
                    continue
                total_active += 1
                rk = str(getattr(r, "rank", "") or "UNKNOWN").strip().upper()
                sx = "FEMALE" if "F" in str(getattr(r, "sex", "M") or "M").upper() else "MALE"
                st = normalize_personnel_status(getattr(r, "status", "ACTIVE"))
                stn = normalize_station_name(getattr(r, "station", None))
                rank_dist[rk] = rank_dist.get(rk, 0) + 1
                sex_dist[sx] = sex_dist.get(sx, 0) + 1
                status_dist[st] = status_dist.get(st, 0) + 1
                station_dist[stn] = station_dist.get(stn, 0) + 1

                if overdue_rotation_only and len(overdue_matches) < 20:
                    do_post_val = getattr(r, "do_post", getattr(r, "dopost", None))
                    if calculate_deployment_length_bracket(do_post_val) == "5+ YEARS (OVERDUE ROTATION)":
                        overdue_matches.append(
                            f"- {getattr(r, 'f_num', getattr(r, 'fnum', 'N/A'))} {getattr(r, 'rank', '')} {getattr(r, 'name', '')} | "
                            f"{getattr(r, 'station', '')}/{getattr(r, 'region', '')} | At Station: {calculate_exact_years(do_post_val)}y"
                        )

            tracker["records_scanned"] += total_active
            if total_active == 0:
                return "No active Nominal Roll records found in your jurisdiction."

            summary = (
                f"Nominal Roll Summary (Total Active: {total_active}):\n"
                f"- Gender: {json.dumps(sex_dist)}\n"
                f"- Status: {json.dumps(status_dist)}\n"
                f"- Top Ranks: {json.dumps(dict(sorted(rank_dist.items(), key=lambda x: x[1], reverse=True)[:15]))}\n"
                f"- Top Stations: {json.dumps(dict(sorted(station_dist.items(), key=lambda x: x[1], reverse=True)[:15]))}\n"
            )

            if overdue_rotation_only and overdue_matches:
                summary += "\nOverdue for Rotation (5+ yrs):\n" + "\n".join(overdue_matches)

            return summary
        except Exception as e:
            db.rollback()
            tracker["errors"].append(f"Nominal Roll: {str(e)}")
            return f"Error querying Nominal Roll: {str(e)}"

    def search_uploaded_command_docs(query_text: str) -> str:
        """Search uploaded operational documents, policies, and command guides via semantic vector search."""
        tracker["tools_used"].append("Uploaded Command Documents")
        try:
            prompt_vector = get_embedding_vector(query_text)
            rows = db.execute(
                text("SELECT title, content, region, station FROM operational_document_embeddings ORDER BY embedding <=> CAST(:vector AS vector) LIMIT 3"),
                {"vector": str(prompt_vector)},
            ).fetchall()
            if not rows:
                return "No matching uploaded documents found."
            return "\n".join(
                f"--- [{r.title} | {r.region}/{r.station}] ---\n{str(r.content)[:800]}"
                for r in rows
            )
        except Exception as e:
            db.rollback()
            tracker["errors"].append(f"Vector Search: {str(e)}")
            return f"Document search unavailable: {str(e)}"

    return [
        query_eru_999_dispatches,
        query_charge_office_status,
        query_lockup_matrix,
        query_crime_and_ops_stats,
        query_nominal_roll_analytics,
        search_uploaded_command_docs,
    ]


def _try_direct_db_fallback(prompt: str, tools_list: Optional[list]) -> Optional[str]:
    """Provides a direct scoped SQL readout when Gemini servers return 503/429 on live operational queries."""
    if not tools_list:
        return None
    tool_map = {fn.__name__: fn for fn in tools_list}
    p = (prompt or "").lower()

    try:
        if any(k in p for k in ("999", "eru", "dispatch", "response time")) and "query_eru_999_dispatches" in tool_map:
            res = tool_map["query_eru_999_dispatches"](date_str="TODAY" if "today" in p else "")
            return f"AI model servers are temporarily busy; displaying live 999 ERU database readout:\n\n{res}\n\n[OPEN:eru_999]"
        if any(k in p for k in ("charge office", "active desk", "handover", "duty officer")) and "query_charge_office_status" in tool_map:
            res = tool_map["query_charge_office_status"](include_desks=True)
            return f"AI model servers are temporarily busy; displaying live Charge Office readout:\n\n{res}\n\n[OPEN:charge_office_handover]"
        if any(k in p for k in ("lockup", "lock-up", "overstay", "detainee", "cell census")) and "query_lockup_matrix" in tool_map:
            res = tool_map["query_lockup_matrix"]()
            return f"AI model servers are temporarily busy; displaying live Lock-up Matrix readout:\n\n{res}\n\n[OPEN:lockup-matrix]"
    except Exception as fb_err:
        print(f"[AI Direct DB Fallback] failed: {fb_err}")
    return None


def _build_system_rules(
    current_user: models.Users,
    can_view_confidential_hr: bool,
    is_first_turn: bool,
    current_page: Optional[str] = None,
) -> str:
    officer_short = f"{current_user.rank or ''} {current_user.name or ''}".strip() or current_user.fnum
    greeting_rule = (
        f"This is the first message—greet {officer_short} briefly, then answer directly."
        if is_first_turn
        else "Ongoing conversation—do NOT repeat greetings. Answer directly."
    )
    pii_rule = (
        "CONFIDENTIAL HR ACCESS GRANTED: You may cite Nominal Roll fields returned by tools. Never invent data."
        if can_view_confidential_hr
        else "OPSEC PII RULE: Never disclose or fabricate Contact/Phone, NIN, TIN, Bank Account Number, or Exact DOB."
    )

    return (
        "You are the Kampala Metropolitan Police (KMP) Tactical AI Assistant—sharp, concise, and direct.\n"
        f"{greeting_rule}\n"
        f"- Active Screen: `{current_page or 'Home Dashboard'}`.\n"
        "- If OFFICIAL KMP MASTER MANUAL EXCERPTS are provided in the prompt, use them to give concise numbered steps matching the exact UI labels.\n"
        "- Only call live DB tools when asked for live operational data/records.\n"
        "- You may include inline route buttons like [OPEN:eru_999], [OPEN:charge_office_handover], [OPEN:lockup-matrix], [OPEN:reports], [OPEN:nominal-roll], [OPEN:Admin_Communication], [OPEN:exhibits], [OPEN:consolidated], or [OPEN:hr_establishments].\n"
        "- End with a single line `FOLLOWUPS: chip1 | chip2 | chip3`.\n"
        f"{pii_rule}"
    )


# ====================================================================
# 3. STATUS, KILL-SWITCH & DIAGNOSTICS ENDPOINTS
# ====================================================================
@router.get("/db-query-status")
def get_ai_db_query_status(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    enabled = is_db_query_globally_enabled(current_user, db)
    has_clearance = check_ai_db_query_clearance(current_user)
    return {
        "status": "online",
        "ai_database_query_enabled": bool(enabled),
        "global_db_query_enabled": bool(enabled),
        "can_run_db_query": bool(enabled and has_clearance),
        "user": current_user.fnum,
    }


@router.post("/admin/toggle-db-query")
def toggle_ai_database_queries(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    role = (current_user.role or "").upper()
    if role not in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]:
        perms = _parse_user_perms(current_user)
        has_delegated_power = (
            perms.get("can_approve") is True
            or perms.get("system_admin") is True
            or perms.get("ai_hr_access") is True
        )
        if not has_delegated_power:
            raise HTTPException(
                status_code=403,
                detail="Clearance Denied: Super Admin, Assistant Super Admin, or delegated authorization required to toggle the global AI kill switch.",
            )

    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel:
        raise HTTPException(status_code=500, detail="SystemConfig model is not initialized.")

    config = db.query(ConfigModel).filter(ConfigModel.config_key == "ai_database_query_enabled").first()
    if config:
        current_state = str(config.config_value).lower() == "true"
        new_state_str = "false" if current_state else "true"
        config.config_value = new_state_str
    else:
        new_state_str = "false"
        db.add(ConfigModel(config_key="ai_database_query_enabled", config_value=new_state_str))

    db.commit()
    new_bool_state = new_state_str == "true"

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="TACTICAL_AI",
        target_id="AI_DATABASE_KILLSWITCH",
        changes_summary=f"{current_user.fnum} {current_user.rank} {current_user.name} toggled AI Database Querying kill-switch to: {new_state_str.upper()}.",
    )

    return {
        "status": "success",
        "ai_database_query_enabled": new_bool_state,
        "message": f"AI Database Querying has been {'ENABLED' if new_bool_state else 'DISABLED (Navigation & Docs Only for standard users)'}.",
    }


@router.get("/crashes")
def get_recent_crashes(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not check_diagnostic_clearance(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Restricted to Super Admins and KMP Commanders.")
    try:
        LogModel = getattr(models, "AI_Command_Logs", getattr(models, "AICommandLogs", None))
        if not LogModel:
            return []
        logs = db.query(LogModel).order_by(LogModel.id.desc()).limit(30).all()
        return [
            {
                "id": l.id,
                "fnum": getattr(l, "fnum", "UNKNOWN"),
                "prompt": getattr(l, "prompt", ""),
                "response": getattr(l, "response", ""),
                "created_at": str(getattr(l, "created_at", "")),
            }
            for l in logs
        ]
    except Exception:
        return []


@router.post("/verify-diagnosis")
def verify_client_diagnosis(
    payload: DiagnosisVerificationPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not check_diagnostic_clearance(current_user):
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Technical glitch diagnostics are restricted to Super Admins and KMP Commanders.",
        )

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    try:
        client = _make_genai_client(api_key)
        verification_prompt = (
            f"Verify this technical glitch diagnosis submitted by {current_user.fnum} {current_user.rank} {current_user.name}.\n"
            f"Category: {payload.glitch_category} | Page: {payload.page_name} | Element: {payload.element_point}\n"
            f"Description: {payload.description}\n"
            f"Console Logs: {json.dumps(payload.console_logs)}\n"
            f"Network Errors: {json.dumps(payload.network_errors)}\n\n"
            "Return: 1. Assessment (VALID, PLAUSIBLE, or FALSE POSITIVE), 2. Technical reasoning, 3. Recommended fix."
        )

        response, _ = _generate_content_with_fallback(
            client=client,
            contents=verification_prompt,
            system_instruction="You are a strict technical auditor for law enforcement IT infrastructure. Be concise and precise.",
        )

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="VERIFY",
            module="TACTICAL_AI",
            target_id="GLITCH_VERIFICATION",
            changes_summary=f"{current_user.fnum} audited technical glitch diagnosis on [{payload.page_name}].",
        )

        return {"status": "success", "verification_report": response.text if hasattr(response, "text") else str(response)}
    except Exception as e:
        print(f"[AI Diagnosis Error]: {e}")
        raise HTTPException(status_code=503, detail=_format_friendly_ai_error(e))


# ====================================================================
# 4. PUBLIC ASSISTANT (CONVERSATIONAL + DOCS ONLY)
# ====================================================================
@router.post("/public-query")
def process_public_tactical_query(
    payload: PublicQueryPayload,
    db: Session = Depends(get_db),
):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    try:
        client = _make_genai_client(api_key)
        system_rules = (
            "You are the friendly, concise public-facing Kampala Metropolitan Police (KMP) System Support Assistant. "
            "Help visitors with login/signup, Charge Office desk OTP gates, password resets, email failover, account approvals, and platform navigation. "
            "You have NO access to live operational data, crime records, or nominal rolls—never fabricate live metrics. "
            "End with a `FOLLOWUPS:` line containing 2-3 short helpful next questions separated by `|`."
        )

        retrieved_docs = ""
        try:
            prompt_vector = get_embedding_vector(payload.prompt)
            manual_rows = []
            try:
                manual_rows = db.execute(
                    text("""
                        SELECT section_title, page_number, content
                        FROM manual_chunks
                        WHERE audience = 'public_login'
                        ORDER BY embedding <=> CAST(:vector AS vector)
                        LIMIT 3
                    """),
                    {"vector": str(prompt_vector)},
                ).fetchall()
            except Exception:
                db.rollback()

            if manual_rows:
                retrieved_docs = "SYSTEM MANUAL EXCERPTS:\n" + "\n".join(
                    f"--- [{r.section_title} | Page {r.page_number}] ---\n{str(r.content)[:700]}"
                    for r in manual_rows
                )
        except Exception as embed_err:
            db.rollback()
            print(f"Public vector search notice: {embed_err}")

        history = _parse_history(payload.history)
        full_prompt = f"{retrieved_docs}\n\n{payload.prompt}" if retrieved_docs else payload.prompt
        contents = _build_conversation_contents(history, full_prompt)

        response, used_model = _generate_content_with_fallback(
            client=client,
            contents=contents,
            system_instruction=system_rules,
        )

        raw_text = response.text if hasattr(response, "text") else str(response)
        clean_reply, followups = _extract_suggested_followups(raw_text)

        return {
            "response": clean_reply,
            "suggested_followups": followups,
            "metadata": {
                "database_query_status": "Public / Restricted to System Docs Only",
                "ai_model_used": used_model,
            },
        }
    except Exception as e:
        print(f"[Public AI Error]: {e}")
        raise HTTPException(status_code=503, detail=_format_friendly_ai_error(e))


# ====================================================================
# 5. AUTHENTICATED TACTICAL AI (MULTI-TURN + FAST PRE-ROUTING)
# ====================================================================
@router.post("/query")
def process_tactical_query(
    prompt: str = Form(...),
    target_region: str = Form("ALL REGIONS"),
    target_station: str = Form("ALL STATIONS"),
    current_page: Optional[str] = Form(default=None),
    history: Optional[str] = Form(default=None),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    try:
        client = _make_genai_client(api_key)

        user_role_upper = (current_user.role or "").upper()
        is_top_admin = user_role_upper in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        db_queries_allowed = is_db_query_globally_enabled(current_user, db)
        can_run_db_query = check_ai_db_query_clearance(current_user)
        user_perms = _parse_user_perms(current_user)

        has_ai_hr_access = (
            is_top_admin
            or user_role_upper == "ADMIN"
            or user_perms.get("ai_hr_access") is True
            or user_perms.get("can_approve") is True
        )
        can_view_confidential_hr = is_top_admin or user_perms.get("ai_hr_confidential") is True
        user_tier_scope = f"Station: {current_user.station}, Region: {current_user.region}"

        parsed_history = _parse_history(history)
        system_rules = _build_system_rules(
            current_user,
            can_view_confidential_hr,
            is_first_turn=(len(parsed_history) == 0),
            current_page=current_page,
        )

        tracker = {"records_scanned": 0, "tools_used": [], "sources": [], "errors": []}

        # Fast single-pass manual RAG only when needed
        manual_context = _fetch_manual_context(db, prompt, current_page, tracker) if _needs_manual_rag(prompt) else ""
        enriched_prompt = f"{manual_context}\n\nUSER QUESTION: {prompt}" if manual_context else prompt

        # Only attach live DB tools when the prompt actually asks for live data
        db_tools_active = bool(db_queries_allowed and can_run_db_query and _needs_live_db(prompt))
        tools_list = (
            _build_user_scoped_tools(
                db=db,
                current_user=current_user,
                is_top_admin=is_top_admin,
                has_ai_hr_access=has_ai_hr_access,
                can_view_confidential_hr=can_view_confidential_hr,
                tracker=tracker,
            )
            if db_tools_active
            else None
        )

        file_bytes = file.file.read() if file else None
        file_mime = file.content_type if file else None
        contents = _build_conversation_contents(parsed_history, enriched_prompt, file_bytes, file_mime)

        try:
            response, used_model = _generate_content_with_fallback(
                client=client,
                contents=contents,
                system_instruction=system_rules,
                tools=tools_list,
            )
            raw_text = response.text if hasattr(response, "text") else str(response)
            clean_reply, followups = _extract_suggested_followups(raw_text)
        except Exception as ai_err:
            direct_reply = _try_direct_db_fallback(prompt, tools_list)
            if not direct_reply:
                raise ai_err
            clean_reply = direct_reply
            followups = []
            used_model = "direct-sql-fallback"

        try:
            LogModel = getattr(models, "AI_Command_Logs", getattr(models, "AICommandLogs", None))
            if LogModel:
                db.add(
                    LogModel(
                        fnum=str(current_user.fnum or "UNKNOWN"),
                        prompt=str(prompt),
                        response=clean_reply,
                        target_region=str(target_region or current_user.region or "ALL REGIONS"),
                        target_station=str(target_station or current_user.station or "ALL STATIONS"),
                    )
                )
                db.commit()
        except Exception:
            db.rollback()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="REGISTER",
            module="TACTICAL_AI",
            target_id="AI_QUERY",
            changes_summary=f"{current_user.fnum} queried Tactical AI (Tools: {', '.join(tracker['tools_used']) or 'None'}): \"{prompt[:120]}\"",
        )

        return {
            "response": clean_reply,
            "suggested_followups": followups,
            "sources": tracker["sources"],
            "metadata": {
                "database_query_status": "Active (On-Demand Tools)" if db_tools_active else "Fast Mode (Manual RAG / Chat)",
                "jurisdiction_tier": user_tier_scope,
                "structured_records_count": tracker["records_scanned"],
                "tools_used": tracker["tools_used"],
                "ai_model_used": used_model,
                "diagnostic_errors": tracker["errors"],
            },
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=503, detail=_format_friendly_ai_error(e))


# ====================================================================
# 6. STREAMING SSE ENDPOINT (FAST WORD-BY-WORD LIVE RESPONSE)
# ====================================================================
@router.post("/query/stream")
def stream_tactical_query(
    prompt: str = Form(...),
    target_region: str = Form("ALL REGIONS"),
    target_station: str = Form("ALL STATIONS"),
    current_page: Optional[str] = Form(default=None),
    history: Optional[str] = Form(default=None),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    file_bytes = file.file.read() if file else None
    file_mime = file.content_type if file else None
    parsed_history = _parse_history(history)

    user_role_upper = (current_user.role or "").upper()
    is_top_admin = user_role_upper in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
    db_queries_allowed = is_db_query_globally_enabled(current_user, db)
    can_run_db_query = check_ai_db_query_clearance(current_user)
    user_perms = _parse_user_perms(current_user)
    has_ai_hr_access = (
        is_top_admin or user_role_upper == "ADMIN" or user_perms.get("ai_hr_access") is True or user_perms.get("can_approve") is True
    )
    can_view_confidential_hr = is_top_admin or user_perms.get("ai_hr_confidential") is True

    system_rules = _build_system_rules(
        current_user,
        can_view_confidential_hr,
        is_first_turn=(len(parsed_history) == 0),
        current_page=current_page,
    )
    tracker = {"records_scanned": 0, "tools_used": [], "sources": [], "errors": []}

    need_manual = _needs_manual_rag(prompt)
    need_live_db = bool(db_queries_allowed and can_run_db_query and _needs_live_db(prompt))

    tools_list = (
        _build_user_scoped_tools(
            db=db,
            current_user=current_user,
            is_top_admin=is_top_admin,
            has_ai_hr_access=has_ai_hr_access,
            can_view_confidential_hr=can_view_confidential_hr,
            tracker=tracker,
        )
        if need_live_db
        else None
    )

    def event_generator():
        client = _make_genai_client(api_key)
        full_reply = []
        used_model = None
        last_err = None

        yield f"data: {json.dumps({'type': 'status', 'text': 'Searching manual...' if need_manual else 'Analyzing request...'})}\n\n"

        manual_context = _fetch_manual_context(db, prompt, current_page, tracker) if need_manual else ""
        if tracker["sources"]:
            yield f"data: {json.dumps({'type': 'sources', 'sources': tracker['sources']})}\n\n"

        enriched_prompt = f"{manual_context}\n\nUSER QUESTION: {prompt}" if manual_context else prompt
        contents = _build_conversation_contents(parsed_history, enriched_prompt, file_bytes, file_mime)

        candidates = _get_candidate_models()
        for m_idx, m in enumerate(candidates):
            gen_config = _make_gen_config(system_rules, tools=tools_list, model_name=m)
            for attempt in range(2):
                try:
                    stream = client.models.generate_content_stream(
                        model=m,
                        contents=contents,
                        config=gen_config,
                    )
                    used_model = m
                    for chunk in stream:
                        chunk_text = getattr(chunk, "text", None)
                        if chunk_text:
                            full_reply.append(chunk_text)
                            yield f"data: {json.dumps({'type': 'token', 'text': chunk_text})}\n\n"
                    break
                except Exception as err:
                    last_err = err
                    print(f"[AI Stream Fallback] model={m} attempt={attempt + 1} failed: {err}")
                    if full_reply or not _is_retryable_model_error(err):
                        break
                    msg = str(err).upper()
                    if "404" in msg or "NOT_FOUND" in msg:
                        break
                    if attempt == 0:
                        time.sleep(0.8)
                    elif m_idx < len(candidates) - 1:
                        time.sleep(0.4)
            if full_reply:
                break

        if not full_reply and last_err:
            direct_reply = _try_direct_db_fallback(prompt, tools_list)
            if not direct_reply and manual_context:
                direct_reply = (
                    "AI servers are temporarily busy; displaying the matching KMP Master Manual excerpts:\n\n"
                    f"{manual_context}"
                )
            if direct_reply:
                full_reply.append(direct_reply)
                used_model = "direct-fallback"
                yield f"data: {json.dumps({'type': 'token', 'text': direct_reply})}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'error', 'text': _format_friendly_ai_error(last_err)})}\n\n"
                return


        clean_reply, followups = _extract_suggested_followups("".join(full_reply))

        try:
            LogModel = getattr(models, "AI_Command_Logs", getattr(models, "AICommandLogs", None))
            if LogModel:
                db.add(
                    LogModel(
                        fnum=str(current_user.fnum or "UNKNOWN"),
                        prompt=str(prompt),
                        response=clean_reply,
                        target_region=str(target_region or current_user.region or "ALL REGIONS"),
                        target_station=str(target_station or current_user.station or "ALL STATIONS"),
                    )
                )
                db.commit()
        except Exception:
            db.rollback()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="REGISTER",
            module="TACTICAL_AI",
            target_id="AI_QUERY_STREAM",
            changes_summary=f"{current_user.fnum} streamed Tactical AI query (Tools: {', '.join(tracker['tools_used']) or 'None'}): \"{prompt[:120]}\"",
        )

        yield f"data: {json.dumps({'type': 'done', 'response': clean_reply, 'suggested_followups': followups, 'sources': tracker['sources'], 'tools_used': tracker['tools_used'], 'records_scanned': tracker['records_scanned'], 'ai_model_used': used_model})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache, no-transform"},
    )


# ====================================================================
# 7. CRASH TELEMETRY & BACKGROUND PROCESSING
# ====================================================================
class CrashTelemetryPayload(BaseModel):
    glitch_category: str
    page_name: str
    element_point: str
    description: str
    console_logs: list[str] = []
    network_errors: list[str] = []


async def send_email_notification(recipients: list[str], subject: str, html_body: str):
    await send_email_async(recipients, subject, html_body)


def process_and_diagnose_crash_bg(payload: CrashTelemetryPayload, fnum_val: str):
    telemetry_blob = f"{payload.glitch_category} {json.dumps(payload.network_errors)} {json.dumps(payload.console_logs)}".upper()
    if any(code in telemetry_blob for code in ["HTTP_400", "400 BAD REQUEST", "HTTP_401", "HTTP_403", "HTTP_422"]):
        return
    db_gen = get_db()
    logs_db_gen = get_logs_db()
    db = next(db_gen)
    logs_db = next(logs_db_gen)

    try:
        UserModel = getattr(models, "Users", getattr(models, "User", None))
        user_name = "Unknown Officer"
        if UserModel and fnum_val != "PUBLIC_VISITOR":
            user_record = db.query(UserModel).filter(func.trim(func.upper(UserModel.fnum)) == fnum_val.strip().upper()).first()
            if user_record:
                user_name = f"{user_record.rank or ''} {user_record.name or ''}".strip()

        api_key = os.getenv("GEMINI_API_KEY")
        ai_diagnosis = "AI diagnostics unavailable (API Key missing or timeout)."
        prompt = (
            f"Analyze this KMP frontend system crash.\n"
            f"User: {fnum_val} ({user_name})\n"
            f"Page: {payload.page_name} | Element: {payload.element_point}\n"
            f"User Description: {payload.description}\n"
            f"Console Logs: {json.dumps(payload.console_logs)}\n"
            f"Network Errors: {json.dumps(payload.network_errors)}\n\n"
            "Provide a clean, plain-text technical report addressing strictly these 4 points:\n"
            "1. The Glitch: What exactly failed?\n"
            "2. The Location: Where in the UI or codebase is it happening?\n"
            "3. The User: Who experienced this?\n"
            "4. The Remedy: Actionable fix for the development/admin team."
        )

        if api_key and (payload.console_logs or payload.network_errors):
            client = _make_genai_client(api_key)
            try:
                response, _ = _generate_content_with_fallback(
                    client=client,
                    contents=prompt,
                    system_instruction="You are the KMP System Diagnostic AI. Return only the requested report concisely.",
                )
                ai_diagnosis = response.text if hasattr(response, "text") else str(response)
            except Exception as ai_err:
                print(f"AI Auto-Diagnosis failed: {ai_err}")

        try:
            LogModel = getattr(models, "AI_Command_Logs", getattr(models, "AICommandLogs", None))
            if LogModel:
                db.add(
                    LogModel(
                        fnum=fnum_val,
                        prompt=f"CRASH DIAGNOSTIC FOR {payload.page_name}: {payload.description} | CONSOLE: {json.dumps(payload.console_logs)}",
                        response=ai_diagnosis,
                        target_region="KMP HEADQUARTERS",
                        target_station="KMP HEADQUARTERS",
                    )
                )
                db.commit()
        except Exception as log_err:
            db.rollback()
            print(f"⚠️ Failed to commit AI Command Log: {log_err}")

        glitch_summary = (
            f"<div style='background-color: #fef2f2; border-left: 4px solid #b91c1c; padding: 15px; margin-bottom: 20px;'>"
            f"<h3 style='color: #991b1b; margin-top: 0;'>SYSTEM CRASH TELEMETRY</h3>"
            f"<p><strong>Category:</strong> {payload.glitch_category}</p>"
            f"<p><strong>Page Location:</strong> {payload.page_name}</p>"
            f"<p><strong>Trigger Element:</strong> {payload.element_point}</p>"
            f"</div>"
            f"<div style='background-color: #f8fafc; border: 1px solid #cbd5e1; padding: 15px; white-space: pre-wrap;'>"
            f"<h4 style='color: #1e293b; margin-top: 0;'>🤖 AI ROOT-CAUSE ANALYSIS</h4>"
            f"{ai_diagnosis}"
            f"</div>"
            f"<hr/><p style='font-size: 11px; color: #64748b;'><strong>Raw Console Trace:</strong><br/>{json.dumps(payload.console_logs)}</p>"
        )

        try:
            import pytz
            uganda_now = datetime.now(pytz.timezone("Africa/Nairobi")).replace(tzinfo=None)
            AdminCommsModel = getattr(
                models, "AdminCommunications",
                getattr(models, "Admin_Communications", getattr(models, "Admin_Communication", getattr(models, "AdminCommunication", None))),
            )
            if AdminCommsModel:
                db.add(
                    AdminCommsModel(
                        msg_ref=f"CRASH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{fnum_val[:4]}",
                        sender_fnum="SYSTEM_AUTO",
                        sender_name="KMP AI DIAGNOSTICS",
                        target_audience="ADMINS_ONLY",
                        target_region="KMP HEADQUARTERS",
                        target_fnum="ROLE:SUPER_ADMIN,ROLE:ADMIN,ROLE:SYSTEM_MANAGER",
                        subject=f"⚠️ CRASH DETECTED: {payload.page_name} [{fnum_val}]",
                        message=glitch_summary,
                        message_type="TECHNICAL_GLITCH_ALERT",
                        status="ACTIVE",
                        created_at=uganda_now,
                    )
                )
                db.commit()
        except Exception as comm_err:
            db.rollback()
            print(f"⚠️ Failed to dispatch Admin Communication alert: {comm_err}")

        try:
            high_command_emails = [
                email[0]
                for email in db.query(models.Users.email).filter(
                    models.Users.is_approved == True,
                    models.Users.email.isnot(None),
                    models.Users.role != "REVOKED",
                    or_(
                        models.Users.role.in_(["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]),
                        func.upper(models.Users.position).like("%KMP COMMANDER%"),
                        func.upper(models.Users.position).like("%DEPUTY KMP COMMANDER%"),
                    ),
                ).all()
                if email[0] and "@" in email[0]
            ]
            if high_command_emails:
                email_html = f"""
                <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
                    <h2 style="color: #b91c1c; margin-top: 0;">SYSTEM CRASH TELEMETRY</h2>
                    {glitch_summary}
                </div>
                """
                send_email_background(high_command_emails, f"⚠️ CRASH DETECTED: {payload.page_name} [{fnum_val}]", email_html)
        except Exception as mail_err:
            print(f"❌ Failed to dispatch glitch alert email: {mail_err}")

        try:
            record_neon_activity(
                logs_db=logs_db,
                fnum=fnum_val,
                action_type="REGISTER",
                module="FRONTEND_TELEMETRY",
                target_id="CRASH_REPORT",
                changes_summary=f"Automated AI crash diagnostic generated for [{payload.page_name}] and routed to High Command.",
            )
        except Exception as act_err:
            print(f"⚠️ Failed to record activity log: {act_err}")
    except Exception as e:
        print(f"🚨 Background Glitch Processor Critical Failure: {str(e)}")
    finally:
        db.close()
        logs_db.close()


@router.post("/report-crash")
async def report_client_crash(
    payload: CrashTelemetryPayload,
    background_tasks: BackgroundTasks,
    request: Request = None,
):
    try:
        fnum_val = "PUBLIC_VISITOR"
        if request:
            auth_header = request.headers.get("Authorization")
            if auth_header and auth_header.startswith("Bearer "):
                token = auth_header.split(" ")[1]
                try:
                    from jose import jwt
                    from app.core import security
                    decoded = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
                    if decoded.get("sub"):
                        fnum_val = decoded.get("sub").strip().upper()
                except Exception:
                    pass

        background_tasks.add_task(process_and_diagnose_crash_bg, payload=payload, fnum_val=fnum_val)
        return {"status": "success", "message": "Crash telemetry received. AI diagnostics in progress."}
    except Exception as e:
        print(f"🚨 Telemetry Receiver Failed: {str(e)}")
        return {"status": "error", "message": "Failed to queue crash telemetry."}
