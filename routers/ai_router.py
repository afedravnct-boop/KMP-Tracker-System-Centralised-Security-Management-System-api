# routers/ai_router.py
import os
import json
import re
import time
import traceback
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, Body, HTTPException, Depends, UploadFile, File, Form, Request, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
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

# ====================================================================
# 0. MODEL FALLBACK CHAIN, RETRY POLICY & PRIVACY GATE
# ====================================================================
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

_RETIRED_MODEL_PREFIXES = ("gemini-2.0", "gemini-2.5", "gemini-4-argon")

# Default False: hard-redacts NIN, TIN, Phone/Contact, Bank Account, DOB in Python before LLM egress.
# Only set AI_ALLOW_PII_TO_LLM=true on Paid Gemini API / Vertex AI / Private Self-Hosted models.
def _allow_pii_to_llm() -> bool:
    return os.getenv("AI_ALLOW_PII_TO_LLM", "false").strip().lower() in ("1", "true", "yes", "on")


def _get_candidate_models() -> List[str]:
    env_primary = (os.getenv("GEMINI_MODEL") or "").strip()
    env_fallbacks = [
        m.strip()
        for m in (os.getenv("GEMINI_FALLBACK_MODELS") or "").split(",")
        if m.strip()
    ]
    defaults = [
        "gemini-helium",
        "gemini-4-hydrogen",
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
            and not any(clean.startswith(pref) for pref in _RETIRED_MODEL_PREFIXES)
        ):
            seen.add(clean)
            result.append(clean)
    return result


def _is_retryable_model_error(err: Exception) -> bool:
    code = getattr(err, "code", None) or getattr(err, "status_code", None)
    if isinstance(code, int) and code in _RETRYABLE_STATUS_CODES:
        return True

    msg = str(err).upper()
    if any(k in msg for k in ("PERMISSION_DENIED", "UNAUTHENTICATED", "INVALID_ARGUMENT")) or re.search(
        r"\b(401|403)\b", msg
    ):
        return False

    if any(phrase in msg for phrase in _RETRYABLE_PHRASES):
        return True

    return bool(re.search(r"\b(404|408|429|500|502|503|504)\b", msg))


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


def _make_gen_config(system_instruction: str, model_name: str = "") -> types.GenerateContentConfig:
    kwargs: Dict[str, Any] = {"system_instruction": system_instruction}
    m = (model_name or "").lower()
    try:
        if any(tag in m for tag in ("gemini-helium", "gemini-4", "gemini-3.")):
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="low")
    except Exception:
        pass
    return types.GenerateContentConfig(**kwargs)


def _generate_content_with_fallback(
    client: genai.Client,
    contents: Any,
    system_instruction: str,
    max_attempts_per_model: int = 2,
):
    last_err = None
    candidates = _get_candidate_models()
    for m_idx, model_name in enumerate(candidates):
        cfg = _make_gen_config(system_instruction, model_name=model_name)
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


# ====================================================================
# 1. PYDANTIC PAYLOADS
# ====================================================================
class QueryPayload(BaseModel):
    prompt: str
    target_region: str = "ALL REGIONS"
    target_station: str = "ALL STATIONS"


class PublicQueryPayload(BaseModel):
    prompt: str
    history: Optional[List[Dict[str, str]]] = None


class ToggleDbQueryPayload(BaseModel):
    scope: Optional[str] = "GLOBAL"


class DiagnosisVerificationPayload(BaseModel):
    glitch_category: str
    page_name: str
    element_point: str
    description: str
    console_logs: list[str] = []
    network_errors: list[str] = []


class CrashTelemetryPayload(BaseModel):
    glitch_category: str
    page_name: str
    element_point: str
    description: str
    console_logs: list[str] = []
    network_errors: list[str] = []


# ====================================================================
# 2. CLEARANCE, RBAC SCOPING & PYTHON PII SANITIZATION
# ====================================================================
KMP_GLOBAL_COMMAND_POSITIONS = (
    "PRINCIPAL SUPER ADMIN",
    "SUPER ADMIN",
    "ASSISTANT SUPER ADMIN",
    "KMP COMMANDER",
    "DEPUTY KMP COMMANDER",
    "COMD KMP",
    "DEPUTY COMD KMP",
    "KMP ADMIN",
    "KMP ADMIN OFFICER",
    "ADMIN KMP",
    "KMP OPERATIONS",
    "OPERATIONS KMP",
    "KMP OPS",
    "KMP CID",
    "KMP CI",
    "KMP TRAFFIC",
    "DIRECTOR HRM",
    "DIRECTOR OPS",
    "DIRECTOR OPERATIONS",
    "DIRECTOR CID",
    "DIRECTOR CI",
    "DIRECTOR CT",
    "IGP",
    "DIGP",
)

REGIONAL_COMMAND_ROLES = {
    "RPC",
    "DEPUTY_RPC",
    "D_RPC",
    "DEPUTY COMMANDER",
    "REGIONAL_ADMIN",
    "SYSTEM_MANAGER",
    "ASSISTANT_SYSTEM_MANAGER",
}

REGIONAL_COMMAND_POSITIONS = (
    "RPC",
    "D/RPC",
    "DEP RPC",
    "DEPUTY RPC",
    "REGIONAL COMMANDER",
    "DEPUTY COMMANDER",
    "REGIONAL HR",
    "HR OFFICER",
    "HUMAN RESOURCE",
    "REGIONAL ADMIN",
    "REGIONAL DATA",
)


def _parse_user_perms(user) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def _is_high_command_admin(user) -> bool:
    if not user:
        return False
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        "A/2408" in fnum
        or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "IGP", "DIGP"}
        or any(kw in pos for kw in KMP_GLOBAL_COMMAND_POSITIONS)
    )


def _get_ai_hr_scope(user) -> Optional[str]:
    """
    Deterministic 3-tier Nominal Roll scope for Tactical AI:
      - GLOBAL: Super Admin, A/2408, Assistant Super Admin, KMP Top Tiers, or global HR flags
      - REGIONAL: RPCs, Deputy RPCs, Regional HR Officers, Regional Admins
      - STATION: Station ADMIN or officers explicitly granted ai_hr_access / can_approve
      - None: No Nominal Roll access
    """
    if not user:
        return None

    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    perms = _parse_user_perms(user)

    if (
        _is_high_command_admin(user)
        or perms.get("ai_hr_global") is True
        or perms.get("view_global_roster") is True
        or perms.get("global_open") is True
        or perms.get("global_observer") is True
    ):
        return "GLOBAL"

    if role in REGIONAL_COMMAND_ROLES or any(kw in pos for kw in REGIONAL_COMMAND_POSITIONS):
        return "REGIONAL"

    if (
        role == "ADMIN"
        or perms.get("ai_hr_access") is True
        or perms.get("can_approve") is True
        or perms.get("system_admin") is True
    ):
        return "STATION"

    return None


def _get_ai_ops_scope(user) -> str:
    """Returns 'GLOBAL', 'REGIONAL', or 'STATION' for operational modules (Crime, Lock-up, Charge Office, Exhibits)."""
    hr_scope = _get_ai_hr_scope(user)
    if hr_scope in {"GLOBAL", "REGIONAL"}:
        return hr_scope
    return "STATION"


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
            "KMP COMMANDER", "DEPUTY KMP COMMANDER", "COMD KMP", "DEPUTY COMD KMP",
            "KMP ADMIN", "ADMIN KMP", "KMP OPERATIONS", "OPERATIONS KMP", "KMP OPS",
            "DIRECTOR OPS", "DIRECTOR OPERATIONS", "KMP 999", "999 ERU COMMANDER", "COMMANDER ERU 999",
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
    return any("999" in f or "ERU" in f for f in (role, pos, stn, fnum))


def is_db_query_globally_enabled(user, db: Session) -> bool:
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    role = (getattr(user, "role", "") or "").upper()
    if "A/2408" in fnum or role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]:
        return True

    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel:
        return True
    config = db.query(ConfigModel).filter(ConfigModel.config_key == "ai_database_query_enabled").first()
    if config and str(config.config_value).lower() == "false":
        return False
    return True


def check_ai_db_query_clearance(user) -> bool:
    if _get_ai_hr_scope(user) in {"GLOBAL", "REGIONAL", "STATION"}:
        return True
    if check_ai_eru_999_clearance(user):
        return True
    role = (getattr(user, "role", "") or "").upper()
    perms = _parse_user_perms(user)
    return role == "ADMIN" or perms.get("can_approve") is True or perms.get("system_admin") is True


def check_diagnostic_clearance(user) -> bool:
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    role = (getattr(user, "role", "") or "").strip().upper()
    pos = (getattr(user, "position", "") or "").strip().upper()
    return (
        "A/2408" in fnum
        or role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or "KMP COMMANDER" in pos
        or "DEPUTY KMP COMMANDER" in pos
    )


def _sanitize_context_for_llm(text_blob: str, allow_pii: bool = False) -> str:
    """Hard Python-side PII scrubber run before any database readout is sent to Gemini."""
    if not text_blob or allow_pii:
        return text_blob
    # Mask Ugandan National IDs (14-char CM/CF format)
    redacted = re.sub(r"\b(?:CM|CF)[A-Z0-9]{12}\b", "[NIN-REDACTED]", text_blob, flags=re.IGNORECASE)
    # Mask explicit labeled PII fields
    redacted = re.sub(
        r"\b(NIN|TIN|BANK\s*ACCOUNT|ACCOUNT\s*NO|DOB|CONTACT|PHONE)\s*[:=]\s*[^\s,|;]+",
        r"\1:[REDACTED]",
        redacted,
        flags=re.IGNORECASE,
    )
    # Mask Ugandan +256 / 07x mobile numbers
    redacted = re.sub(r"(?<!\d)(?:\+?256|0)7\d{8}(?!\d)", "[PHONE-REDACTED]", redacted)
    return redacted


# ====================================================================
# 3. CONVERSATION & INTENT ROUTING HELPERS
# ====================================================================
MANUAL_KEYWORDS = (
    "how do i", "how to", "where is", "what is", "guide", "manual", "steps",
    "help", "error", "glitch", "crash", "cannot", "can't", "failed", "why",
    "lockout", "otp", "desk verification", "dns", "zip password", "decrypt",
    "failover", "gmail", "email not", "read-only", "observer", "update button",
    "sign up", "signup", "password reset", "forgot", "policy", "without duplicating",
)

LIVE_INTENT_SIGNALS = (
    "today", "yesterday", "this week", "last week", "recent", "latest", "count",
    "how many", "total", "summary", "summarize", "list", "show", "active", "find",
    "lookup", "look up", "search", "breakdown", "census", "stats", "statistics",
    "which officers", "who is", "overdue", "rotation", "status of",
)

KNOWN_REGIONS = (
    "KMP NORTH",
    "KMP SOUTH",
    "KMP EAST",
    "KMP HEADQUARTERS",
    "POLICE HEADQUARTERS",
)

KNOWN_STATIONS = (
    "OLD KAMPALA", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "WAKISO", "WANDEGEYA",
    "JINJA ROAD", "KIRA ROAD", "KIRA DIV", "KIRA", "MUKONO", "NAGGALAMA", "SEETA",
    "CPS KAMPALA", "NATEETE", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI",
    "KATWE", "KYENGERA", "NSANGI", "NAGURU",
)


def _needs_manual_rag(prompt: str) -> bool:
    p = (prompt or "").lower()
    return any(k in p for k in MANUAL_KEYWORDS)


def _is_pure_manual_question(prompt: str) -> bool:
    p = (prompt or "").lower()
    if not _needs_manual_rag(p):
        return False
    # If the user asks "how do I..." without asking for live counts/lists/records, keep it pure Manual RAG
    return not any(sig in p for sig in LIVE_INTENT_SIGNALS)


def _extract_region_hint(prompt: str) -> str:
    upper = (prompt or "").upper()
    for reg in KNOWN_REGIONS:
        if reg in upper:
            return reg
    return ""


def _extract_station_hint(prompt: str) -> str:
    upper = (prompt or "").upper()
    for stn in KNOWN_STATIONS:
        if stn in upper:
            return stn
    return ""


def _extract_officer_search_term(prompt: str) -> str:
    """Extracts a Force Number, IPPS number, or explicit officer name lookup from the prompt."""
    txt = (prompt or "").strip()
    # Match Force Number like A/2408 or 5-6 digit Force/IPPS number
    fnum_match = re.search(r"\b([A-Z]{1,2}/\d{3,6}|\d{5,10})\b", txt, flags=re.IGNORECASE)
    if fnum_match:
        return fnum_match.group(1).strip().upper()

    # Match "who is <name>", "find officer <name>", "lookup <name>", "details for <name>"
    name_match = re.search(
        r"(?:who\s+is|find\s+(?:officer|personnel)|look\s*up|search\s+(?:officer|for)|details\s+(?:of|for))\s+([A-Za-z][A-Za-z\s.'-]{2,40})",
        txt,
        flags=re.IGNORECASE,
    )
    if name_match:
        candidate = re.sub(r"\b(in|at|from|on|the|nominal|roll|kmp|station|region)\b.*$", "", name_match.group(1), flags=re.IGNORECASE).strip(" ?.,")
        if len(candidate) >= 3:
            return candidate
    return ""


def _parse_history(raw_history: Optional[str]) -> List[Dict[str, str]]:
    if not raw_history:
        return []
    try:
        parsed = json.loads(raw_history) if isinstance(raw_history, str) else raw_history
        if not isinstance(parsed, list):
            return []
        cleaned = []
        for item in parsed[-8:]:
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
# 4. SERVER-SIDE PRE-FETCH ENGINE (MANUAL RAG + SCOPED SQL BRIEFINGS)
# ====================================================================
def _fetch_manual_context(
    db: Session,
    query_text: str,
    current_page: Optional[str],
    tracker: Dict[str, Any],
    limit: int = 3,
) -> str:
    """Single-pass pgvector retrieval from manual_chunks."""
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


def _prefetch_eru_999(
    db: Session,
    current_user: models.Users,
    prompt: str,
    region_hint: str,
    station_hint: str,
    tracker: Dict[str, Any],
) -> str:
    tracker["tools_used"].append("999 ERU Ledger")
    if not check_ai_eru_999_clearance(current_user):
        return "999 ERU ACCESS DENIED: User does not hold 999 ERU clearance."
    try:
        EruModel = getattr(models, "Eru999Incident", None)
        if not EruModel:
            return "999 ERU table is not configured."

        user_reg_val = str(getattr(current_user, "region", "") or "").strip().upper()
        is_global_eru = _is_global_eru_999_ai_user(current_user)
        p_low = prompt.lower()

        q = db.query(EruModel)
        if not is_global_eru:
            if not user_reg_val:
                return "999 ERU ACCESS DENIED: Your account has no assigned region."
            if hasattr(EruModel, "region"):
                q = q.filter(func.upper(func.trim(EruModel.region)) == user_reg_val)
        elif region_hint and hasattr(EruModel, "region"):
            q = q.filter(func.upper(func.trim(EruModel.region)) == region_hint)

        if station_hint and hasattr(EruModel, "unit"):
            q = q.filter(func.upper(EruModel.unit).ilike(f"%{station_hint}%"))

        date_label = "Recent"
        if "today" in p_low and hasattr(EruModel, "date"):
            today_str = datetime.now(EAT_TZ).strftime("%d/%m/%Y")
            q = q.filter(EruModel.date == today_str)
            date_label = f"Today ({today_str} EAT)"
        elif "yesterday" in p_low and hasattr(EruModel, "date"):
            yday_str = (datetime.now(EAT_TZ) - timedelta(days=1)).strftime("%d/%m/%Y")
            q = q.filter(EruModel.date == yday_str)
            date_label = f"Yesterday ({yday_str} EAT)"

        recs = q.order_by(EruModel.id.desc()).limit(40).all()
        scope_label = "GLOBAL" if is_global_eru else user_reg_val
        if not recs:
            return f"999 ERU ({date_label} | Scope: {scope_label}): 0 dispatches recorded."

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
        fastest = min(resp_mins) if resp_mins else 0
        return (
            f"999 ERU SUMMARY ({date_label} | Scope: {scope_label} | Count: {len(recs)} | "
            f"Avg Response: {avg_resp} mins | Fastest: {fastest} mins | Categories: {json.dumps(cat_counts)}):\n"
            + "\n".join(lines[:25])
        )
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"999 ERU: {str(e)}")
        return f"999 ERU query error: {str(e)}"


def _prefetch_charge_office(
    db: Session,
    current_user: models.Users,
    ops_scope: str,
    region_hint: str,
    station_hint: str,
    tracker: Dict[str, Any],
) -> str:
    tracker["tools_used"].append("Charge Office Diary & Desks")
    user_reg_val = str(getattr(current_user, "region", "") or "").strip().upper()
    user_stn_val = str(getattr(current_user, "station", "") or "").strip().upper()
    out_parts = []

    def _apply_scope(q, Model):
        if ops_scope == "STATION" and hasattr(Model, "station"):
            return q.filter(func.upper(func.trim(Model.station)) == user_stn_val)
        if ops_scope == "REGIONAL" and user_reg_val and hasattr(Model, "region"):
            q = q.filter(func.upper(func.trim(Model.region)) == user_reg_val)
        elif ops_scope == "GLOBAL" and region_hint and hasattr(Model, "region"):
            q = q.filter(func.upper(func.trim(Model.region)) == region_hint)
        if station_hint and hasattr(Model, "station"):
            q = q.filter(func.upper(Model.station).ilike(f"%{station_hint}%"))
        return q

    try:
        CODeskModel = getattr(models, "ChargeOfficeDeskSession", None)
        if CODeskModel:
            dq = _apply_scope(db.query(CODeskModel).filter(CODeskModel.active == True), CODeskModel)
            desks = dq.order_by(CODeskModel.id.desc()).limit(30).all()
            tracker["records_scanned"] += len(desks)
            if desks:
                out_parts.append(
                    f"ACTIVE CHARGE OFFICE DESKS ({len(desks)} | Scope: {ops_scope}):\n"
                    + "\n".join(
                        f"- [{d.region}/{d.station}] {d.account_fnum} ({d.desk_label}) | Verified: {d.is_verified} | "
                        f"Officer: {d.desk_officer_rank} {d.desk_officer_name} ({d.desk_officer_fnum}) | Expires: {d.shift_expires_at}"
                        for d in desks
                    )
                )
            else:
                out_parts.append(f"ACTIVE CHARGE OFFICE DESKS (Scope: {ops_scope}): None currently active.")

        COHandoverModel = getattr(
            models, "ChargeOfficeShiftHandover", getattr(models, "ChargeOfficeHandovers", None)
        )
        if COHandoverModel:
            hq = _apply_scope(db.query(COHandoverModel), COHandoverModel)
            co_recs = hq.order_by(COHandoverModel.id.desc()).limit(20).all()
            tracker["records_scanned"] += len(co_recs)
            if co_recs:
                out_parts.append(
                    f"RECENT CHARGE OFFICE HANDOVERS ({len(co_recs)}):\n"
                    + "\n".join(
                        f"- [{r.region}/{r.station}] SD {r.sd_ref} | {r.date_recorded} {r.time_recorded} | "
                        f"{r.shift_label} | By: {r.created_by_account} | {str(r.handover_narrative or '')[:140]}"
                        for r in co_recs
                    )
                )
        return "\n\n".join(out_parts) if out_parts else "No Charge Office records found."
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"Charge Office: {str(e)}")
        return f"Charge Office query error: {str(e)}"


def _prefetch_lockup_matrix(
    db: Session,
    current_user: models.Users,
    ops_scope: str,
    region_hint: str,
    station_hint: str,
    tracker: Dict[str, Any],
) -> str:
    tracker["tools_used"].append("Daily Lock-up Matrix")
    user_reg_val = str(getattr(current_user, "region", "") or "").strip().upper()
    user_stn_val = str(getattr(current_user, "station", "") or "").strip().upper()
    try:
        LockupModel = getattr(
            models, "Lockup_Matrix", getattr(models, "LockupMatrix", getattr(models, "SuspectLockup", None))
        )
        if not LockupModel:
            return "Lock-up Matrix table not configured."
        q = db.query(LockupModel)
        if ops_scope == "STATION" and hasattr(LockupModel, "station"):
            q = q.filter(func.upper(func.trim(LockupModel.station)) == user_stn_val)
        elif ops_scope == "REGIONAL" and user_reg_val and hasattr(LockupModel, "region"):
            q = q.filter(func.upper(func.trim(LockupModel.region)) == user_reg_val)
        elif ops_scope == "GLOBAL" and region_hint and hasattr(LockupModel, "region"):
            q = q.filter(func.upper(func.trim(LockupModel.region)) == region_hint)
        if station_hint and hasattr(LockupModel, "station"):
            q = q.filter(func.upper(LockupModel.station).ilike(f"%{station_hint}%"))

        recs = q.order_by(LockupModel.id.desc()).limit(30).all()
        if not recs:
            return f"DAILY LOCK-UP MATRIX (Scope: {ops_scope}): No matching records found."
        tracker["records_scanned"] += len(recs)
        total_s = sum(int(getattr(r, "suspects", 0) or 0) for r in recs)
        total_over = sum(int(getattr(r, "detention_3days_over", 0) or 0) for r in recs)
        return (
            f"DAILY LOCK-UP MATRIX ({len(recs)} recent entries | Scope: {ops_scope} | "
            f"Sum Suspects: {total_s} | >3 Days Overstays: {total_over}):\n"
            + "\n".join(
                f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] Date: {getattr(r, 'date', 'N/A')} | "
                f"Total: {getattr(r, 'suspects', 0)} (M:{getattr(r, 'male_count', 0)}, F:{getattr(r, 'female_count', 0)}) | "
                f">3 Days: {getattr(r, 'detention_3days_over', 0)}"
                for r in recs[:25]
            )
        )
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"Lockup: {str(e)}")
        return f"Lock-up Matrix query error: {str(e)}"


def _prefetch_crime_and_ops(
    db: Session,
    current_user: models.Users,
    ops_scope: str,
    domains: List[str],
    region_hint: str,
    station_hint: str,
    tracker: Dict[str, Any],
) -> str:
    tracker["tools_used"].append(f"Ops & Crime ({', '.join(domains)})")
    user_reg_val = str(getattr(current_user, "region", "") or "").strip().upper()
    user_stn_val = str(getattr(current_user, "station", "") or "").strip().upper()
    parts = []

    def _scope(q, Model):
        if ops_scope == "STATION" and hasattr(Model, "station"):
            return q.filter(func.upper(func.trim(Model.station)) == user_stn_val)
        if ops_scope == "REGIONAL" and user_reg_val and hasattr(Model, "region"):
            q = q.filter(func.upper(func.trim(Model.region)) == user_reg_val)
        elif ops_scope == "GLOBAL" and region_hint and hasattr(Model, "region"):
            q = q.filter(func.upper(func.trim(Model.region)) == region_hint)
        if station_hint and hasattr(Model, "station"):
            q = q.filter(func.upper(Model.station).ilike(f"%{station_hint}%"))
        return q

    try:
        if "CRIME" in domains:
            CrimeModel = getattr(models, "Crime_Reports", getattr(models, "CrimeReports", None))
            if CrimeModel:
                recs = _scope(db.query(CrimeModel), CrimeModel).order_by(CrimeModel.id.desc()).limit(20).all()
                tracker["records_scanned"] += len(recs)
                if recs:
                    parts.append(
                        f"CRIME REGISTRY ({len(recs)} recent | Scope: {ops_scope}):\n"
                        + "\n".join(
                            f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] {getattr(r, 'sd_ref', '')} | "
                            f"{getattr(r, 'offence_category', None) or getattr(r, 'offence', 'N/A')}: {str(getattr(r, 'narrative', ''))[:120]}"
                            for r in recs
                        )
                    )

        if "OPS" in domains:
            StatsModel = getattr(models, "Operational_Statistics", getattr(models, "OperationalStatistics", None))
            if StatsModel:
                recs = _scope(db.query(StatsModel), StatsModel).order_by(StatsModel.id.desc()).limit(15).all()
                tracker["records_scanned"] += len(recs)
                if recs:
                    parts.append(
                        f"DISRUPTIVE OPS ({len(recs)} recent):\n"
                        + "\n".join(
                            f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] {getattr(r, 'date', '')} | "
                            f"Arr={getattr(r, 'arrested', 0)}, Rem={getattr(r, 'remanded', 0)}, Conv={getattr(r, 'convicted', 0)}"
                            for r in recs
                        )
                    )

        if "EXHIBITS" in domains:
            ExModel = getattr(
                models, "Impounded_Exhibits", getattr(models, "Exhibits", getattr(models, "ImpoundedExhibits", None))
            )
            if ExModel:
                recs = _scope(db.query(ExModel), ExModel).order_by(ExModel.id.desc()).limit(15).all()
                tracker["records_scanned"] += len(recs)
                if recs:
                    parts.append(
                        f"IMPOUNDED EXHIBITS ({len(recs)} recent):\n"
                        + "\n".join(
                            f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] Reg: {getattr(r, 'reg_no', 'N/A')} | "
                            f"{getattr(r, 'type_make', getattr(r, 'category', 'N/A'))} | Status: {getattr(r, 'status', 'UNKNOWN')}"
                            for r in recs
                        )
                    )

        if "ACCIDENTS" in domains:
            AccModel = getattr(models, "Accidents_Statistics", getattr(models, "AccidentsStatistics", None))
            if AccModel:
                recs = _scope(db.query(AccModel), AccModel).order_by(AccModel.id.desc()).limit(15).all()
                tracker["records_scanned"] += len(recs)
                if recs:
                    parts.append(
                        f"TRAFFIC ACCIDENTS ({len(recs)} recent):\n"
                        + "\n".join(
                            f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] Minor:{getattr(r, 'minor', 0)}, "
                            f"Serious:{getattr(r, 'serious', 0)}, Fatal:{getattr(r, 'fatal', 0)}, Victims:{getattr(r, 'victims', 0)}"
                            for r in recs
                        )
                    )

        if "AGRIC" in domains:
            AgricModel = getattr(
                models, "Agricultural_Crime_Summary",
                getattr(models, "AgriculturalCrimeSummary", getattr(models, "AgricCrimesStatistics", None)),
            )
            if AgricModel:
                recs = _scope(db.query(AgricModel), AgricModel).order_by(AgricModel.id.desc()).limit(15).all()
                tracker["records_scanned"] += len(recs)
                if recs:
                    parts.append(
                        f"AGRICULTURAL CRIMES ({len(recs)} recent):\n"
                        + "\n".join(
                            f"- [{getattr(r, 'region', 'KMP')}/{getattr(r, 'station', 'HQ')}] {getattr(r, 'agric_crime_report', 'N/A')}: "
                            f"Stolen={getattr(r, 'number_count', 0)}, Rec={getattr(r, 'recoveries', 0)}"
                            for r in recs
                        )
                    )

        return "\n\n".join(parts) if parts else "No matching operational records found for that scope."
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"Ops/Crime: {str(e)}")
        return f"Ops/Crime query error: {str(e)}"


def _prefetch_nominal_roll(
    db: Session,
    current_user: models.Users,
    prompt: str,
    region_hint: str,
    station_hint: str,
    can_view_confidential_hr: bool,
    tracker: Dict[str, Any],
) -> str:
    tracker["tools_used"].append("Nominal Roll HR")
    hr_scope = _get_ai_hr_scope(current_user)
    if not hr_scope:
        return "NOMINAL ROLL ACCESS DENIED: Your account does not hold AI Nominal Roll HR clearance."

    user_reg_val = str(getattr(current_user, "region", "") or "").strip().upper()
    user_stn_val = str(getattr(current_user, "station", "") or "").strip().upper()
    p_low = prompt.lower()
    overdue_only = any(k in p_low for k in ("overdue", "rotation", "5+ year", "5 years", "long serving"))
    oc_duty_lookup = any(k in p_low for k in ("oc station", "oc ", "duty officer", "commander"))
    search_term = _extract_officer_search_term(prompt)
    include_pii = bool(can_view_confidential_hr and _allow_pii_to_llm())

    try:
        HrModel = getattr(models, "Nominal_Roll", getattr(models, "NominalRoll", None))
        if not HrModel:
            return "Nominal Roll table not configured."

        base_q = db.query(HrModel)
        if hr_scope == "REGIONAL":
            if not user_reg_val:
                return "NOMINAL ROLL ACCESS DENIED: Your account has no assigned region."
            if hasattr(HrModel, "region"):
                base_q = base_q.filter(func.upper(func.trim(HrModel.region)) == user_reg_val)
        elif hr_scope == "STATION":
            if hasattr(HrModel, "station"):
                base_q = base_q.filter(func.upper(func.trim(HrModel.station)) == user_stn_val)
        else:
            # GLOBAL (Super Admin & KMP Top Tiers): honor optional region filter from prompt
            if region_hint and hasattr(HrModel, "region"):
                base_q = base_q.filter(func.upper(func.trim(HrModel.region)) == region_hint)

        if station_hint and hasattr(HrModel, "station"):
            base_q = base_q.filter(func.upper(HrModel.station).ilike(f"%{station_hint}%"))

        # 1. Targeted Officer Lookup (by Force Number, IPPS, or Name)
        if search_term and not overdue_only:
            kw = f"%{search_term}%"
            conds = [
                getattr(HrModel, col_name).ilike(kw)
                for col_name in ("f_num", "fnum", "name", "ipps", "station", "region", "rank", "position")
                if hasattr(HrModel, col_name)
            ]
            if conds:
                matches = [r for r in base_q.filter(or_(*conds)).limit(35).all() if not is_invalid_roster_entry(r)][:25]
                tracker["records_scanned"] += len(matches)
                if matches:
                    lines = []
                    for r in matches:
                        srv_y = calculate_exact_years(getattr(r, "doe", None))
                        dep_y = calculate_exact_years(getattr(r, "do_post", getattr(r, "dopost", None)))
                        line = (
                            f"- {getattr(r, 'f_num', getattr(r, 'fnum', 'N/A'))} {getattr(r, 'rank', '')} {getattr(r, 'name', '')} | "
                            f"{getattr(r, 'station', '')}/{getattr(r, 'region', '')} | Pos: {getattr(r, 'position', 'N/A')} | "
                            f"Status: {getattr(r, 'status', 'ACTIVE')} | Service: {srv_y}y | At Station: {dep_y}y"
                        )
                        if include_pii:
                            line += f" | [CONFIDENTIAL] Contact:{getattr(r, 'contact', 'N/A')} NIN:{getattr(r, 'nin', 'N/A')}"
                        lines.append(line)
                    return (
                        f"NOMINAL ROLL OFFICER MATCHES (Query: '{search_term}' | Scope: {hr_scope} | Matches: {len(lines)}):\n"
                        + "\n".join(lines)
                    )

        # 2. Full-Scope Nominal Roll Census & Analytics (PgBouncer-safe .all())
        all_recs = [r for r in base_q.all() if not is_invalid_roster_entry(r)]
        tracker["records_scanned"] += len(all_recs)
        if not all_recs:
            return f"NOMINAL ROLL (Scope: {hr_scope}): 0 active records found."

        region_dist: Dict[str, int] = {}
        rank_dist: Dict[str, int] = {}
        sex_dist: Dict[str, int] = {}
        status_dist: Dict[str, int] = {}
        station_dist: Dict[str, int] = {}
        overdue_matches: List[str] = []
        leadership_matches: List[str] = []

        for r in all_recs:
            rg = str(getattr(r, "region", "") or "UNSPECIFIED").strip().upper()
            rk = str(getattr(r, "rank", "") or "UNKNOWN").strip().upper()
            sx = "FEMALE" if "F" in str(getattr(r, "sex", "M") or "M").upper() else "MALE"
            st = normalize_personnel_status(getattr(r, "status", "ACTIVE"))
            stn = normalize_station_name(getattr(r, "station", None))
            pos_str = str(getattr(r, "position", "") or "").strip().upper()

            region_dist[rg] = region_dist.get(rg, 0) + 1
            rank_dist[rk] = rank_dist.get(rk, 0) + 1
            sex_dist[sx] = sex_dist.get(sx, 0) + 1
            status_dist[st] = status_dist.get(st, 0) + 1
            station_dist[stn] = station_dist.get(stn, 0) + 1

            if overdue_only and len(overdue_matches) < 30:
                do_post_val = getattr(r, "do_post", getattr(r, "dopost", None))
                if calculate_deployment_length_bracket(do_post_val) == "5+ YEARS (OVERDUE ROTATION)":
                    overdue_matches.append(
                        f"- {getattr(r, 'f_num', getattr(r, 'fnum', 'N/A'))} {rk} {getattr(r, 'name', '')} | "
                        f"{stn}/{rg} | Pos: {pos_str or 'N/A'} | At Station: {calculate_exact_years(do_post_val)}y"
                    )

            if oc_duty_lookup and len(leadership_matches) < 25:
                if any(k in pos_str for k in ("OC STATION", "OC POST", "O/C", "DUTY OFFICER", "DPC")):
                    leadership_matches.append(
                        f"- [{rg}/{stn}] {pos_str}: {getattr(r, 'f_num', getattr(r, 'fnum', 'N/A'))} {rk} {getattr(r, 'name', '')}"
                    )

        pii_note = "Confidential PII Redacted in Python" if not include_pii else "Confidential HR Mode"
        summary = (
            f"NOMINAL ROLL ANALYTICS (Scope: {hr_scope} | Total Active Personnel: {len(all_recs)} | {pii_note}):\n"
            f"- By Region: {json.dumps(dict(sorted(region_dist.items(), key=lambda x: x[1], reverse=True)))}\n"
            f"- Gender Split: {json.dumps(sex_dist)}\n"
            f"- Personnel Status: {json.dumps(status_dist)}\n"
            f"- Complete Rank Breakdown: {json.dumps(dict(sorted(rank_dist.items(), key=lambda x: x[1], reverse=True)))}\n"
            f"- Top Stations: {json.dumps(dict(sorted(station_dist.items(), key=lambda x: x[1], reverse=True)[:30]))}"
        )

        if overdue_only:
            summary += (
                "\n\nOVERDUE FOR ROTATION (5+ YEARS AT CURRENT STATION — TOP 30):\n" + "\n".join(overdue_matches)
                if overdue_matches
                else "\n\nOVERDUE FOR ROTATION: None found with 5+ years at current station in this scope."
            )

        if oc_duty_lookup and leadership_matches:
            summary += "\n\nOC STATIONS / DUTY OFFICERS (NOMINAL ROLL):\n" + "\n".join(leadership_matches)

        return summary
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"Nominal Roll: {str(e)}")
        return f"Nominal Roll query error: {str(e)}"


def _prefetch_uploaded_docs(db: Session, prompt: str, tracker: Dict[str, Any]) -> str:
    tracker["tools_used"].append("Uploaded Command Documents")
    try:
        prompt_vector = get_embedding_vector(prompt)
        rows = db.execute(
            text(
                "SELECT title, content, region, station "
                "FROM operational_document_embeddings "
                "ORDER BY embedding <=> CAST(:vector AS vector) LIMIT 3"
            ),
            {"vector": str(prompt_vector)},
        ).fetchall()
        if not rows:
            return ""
        tracker["records_scanned"] += len(rows)
        return "UPLOADED COMMAND DOCUMENTS:\n" + "\n".join(
            f"--- [{r.title} | {r.region}/{r.station}] ---\n{str(r.content)[:800]}"
            for r in rows
        )
    except Exception as e:
        db.rollback()
        tracker["errors"].append(f"Vector Search: {str(e)}")
        return ""


def _prefetch_operational_context(
    db: Session,
    current_user: models.Users,
    prompt: str,
    current_page: Optional[str],
    db_allowed: bool,
    can_view_confidential_hr: bool,
    tracker: Dict[str, Any],
) -> tuple[str, str, List[str]]:
    """
    AliExpress-style deterministic pre-fetch:
      1. Inspects prompt intent in Python.
      2. Runs exact RBAC-scoped SQL queries and Manual RAG before touching Gemini.
      3. Scrubs restricted PII in Python prior to LLM handoff.
    Returns (manual_context, sanitized_db_context, recommended_open_tags).
    """
    p_low = (prompt or "").lower()
    manual_context = _fetch_manual_context(db, prompt, current_page, tracker) if _needs_manual_rag(prompt) else ""

    if not db_allowed or _is_pure_manual_question(prompt):
        return manual_context, "", []

    ops_scope = _get_ai_ops_scope(current_user)
    region_hint = _extract_region_hint(prompt)
    station_hint = _extract_station_hint(prompt)

    db_sections: List[str] = []
    open_tags: List[str] = []

    want_eru = any(k in p_low for k in ("999", "eru", "dispatch", "response time", "false alarm"))
    want_co = any(k in p_low for k in ("charge office", "desk", "handover", "station diary", "duty officer", "oc station", "shift"))
    want_lockup = any(k in p_low for k in ("lockup", "lock-up", "suspect", "overstay", "detainee", "cell census", ">3 days", "custody"))
    want_hr = any(
        k in p_low
        for k in (
            "nominal roll", "census", "rank", "manpower", "personnel", "officer", "overdue",
            "rotation", "workforce", "strength", "staff", "hr", "ipps", "force number", "fnum",
            "deployment", "deployed", "gender", "female", "male", "constable", "corporal",
            "sergeant", "inspector", "aip", "asp", "sp ", "ssp", "oc station", "duty officer",
        )
    ) or bool(_extract_officer_search_term(prompt))

    ops_domains: List[str] = []
    if any(k in p_low for k in ("crime", "case", "sd ref", "crb", "offence", "offense", "robbery", "murder", "theft", "assault", "defilement")):
        ops_domains.append("CRIME")
    if any(k in p_low for k in ("disruptive", "ops", "arrest", "remand", "convict", "operation")):
        ops_domains.append("OPS")
    if any(k in p_low for k in ("exhibit", "impound", "vehicle", "motorcycle", "disposal")):
        ops_domains.append("EXHIBITS")
    if any(k in p_low for k in ("accident", "traffic", "fatal", "casualt")):
        ops_domains.append("ACCIDENTS")
    if any(k in p_low for k in ("agric", "livestock", "cattle", "crop", "produce")):
        ops_domains.append("AGRIC")

    want_docs = any(k in p_low for k in ("document", "uploaded", "memo", "circular", "directive"))

    if want_eru:
        db_sections.append(_prefetch_eru_999(db, current_user, prompt, region_hint, station_hint, tracker))
        open_tags.append("[OPEN:eru_999]")

    if want_co:
        db_sections.append(_prefetch_charge_office(db, current_user, ops_scope, region_hint, station_hint, tracker))
        open_tags.append("[OPEN:charge_office_handover]")

    if want_lockup:
        db_sections.append(_prefetch_lockup_matrix(db, current_user, ops_scope, region_hint, station_hint, tracker))
        open_tags.append("[OPEN:lockup-matrix]")

    if want_hr:
        db_sections.append(
            _prefetch_nominal_roll(
                db, current_user, prompt, region_hint, station_hint, can_view_confidential_hr, tracker
            )
        )
        open_tags.append("[OPEN:nominal-roll]")

    if ops_domains:
        db_sections.append(_prefetch_crime_and_ops(db, current_user, ops_scope, ops_domains, region_hint, station_hint, tracker))
        if "CRIME" in ops_domains:
            open_tags.append("[OPEN:reports]")
        if "EXHIBITS" in ops_domains:
            open_tags.append("[OPEN:exhibits]")

    if want_docs:
        doc_blob = _prefetch_uploaded_docs(db, prompt, tracker)
        if doc_blob:
            db_sections.append(doc_blob)
            open_tags.append("[OPEN:documents]")

    raw_db_context = "\n\n".join(s for s in db_sections if s)
    allow_pii = bool(can_view_confidential_hr and _allow_pii_to_llm())
    sanitized_db_context = _sanitize_context_for_llm(raw_db_context, allow_pii=allow_pii)
    return manual_context, sanitized_db_context, list(dict.fromkeys(open_tags))


def _build_system_rules(
    current_user: models.Users,
    hr_scope: Optional[str],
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
        "CONFIDENTIAL HR ACCESS GRANTED: Cite only verified fields present in LIVE KMP DATABASE READOUT. Never invent data."
        if (can_view_confidential_hr and _allow_pii_to_llm())
        else "OPSEC PII RULE: Never disclose or fabricate Contact/Phone, NIN, TIN, Bank Account Number, or Exact DOB."
    )

    return (
        "You are the Kampala Metropolitan Police (KMP) Tactical AI Assistant—sharp, precise, and direct.\n"
        f"{greeting_rule}\n"
        f"- Active Screen: `{current_page or 'Home Dashboard'}` | HR Scope: `{hr_scope or 'NONE'}`.\n"
        "- STRICT GROUNDING RULE: Answer using ONLY the provided `LIVE KMP DATABASE READOUT` and/or `OFFICIAL KMP MASTER MANUAL EXCERPTS`. "
        "Never fabricate counts, officer records, or case references. If a section reports 0 records or ACCESS DENIED, state that clearly.\n"
        "- When `OFFICIAL KMP MASTER MANUAL EXCERPTS` are provided, give concise numbered steps matching the exact UI labels.\n"
        "- You may include inline route buttons like [OPEN:eru_999], [OPEN:charge_office_handover], [OPEN:lockup-matrix], "
        "[OPEN:reports], [OPEN:nominal-roll], [OPEN:Admin_Communication], [OPEN:exhibits], [OPEN:consolidated], or [OPEN:hr_establishments].\n"
        "- End with a single line `FOLLOWUPS: chip1 | chip2 | chip3`.\n"
        f"{pii_rule}"
    )


def _compose_enriched_prompt(prompt: str, manual_context: str, db_context: str) -> str:
    blocks = []
    if manual_context:
        blocks.append(manual_context)
    if db_context:
        blocks.append(f"LIVE KMP DATABASE READOUT (SERVER-SCOPED & SANITIZED):\n{db_context}")
    if not blocks:
        return prompt
    return "\n\n".join(blocks) + f"\n\nUSER QUESTION: {prompt}"


def _build_direct_fallback_reply(manual_context: str, db_context: str, open_tags: List[str]) -> Optional[str]:
    parts = []
    if db_context:
        parts.append(
            "AI model servers are temporarily busy; displaying your live server-scoped database readout:\n\n"
            f"{db_context}"
        )
    if manual_context:
        parts.append(
            "Matching KMP Master Manual excerpts:\n\n"
            f"{manual_context}"
        )
    if not parts:
        return None
    footer = (" " + " ".join(open_tags)) if open_tags else ""
    return "\n\n".join(parts) + footer


# ====================================================================
# 5. STATUS, KILL-SWITCH & DIAGNOSTICS ENDPOINTS
# ====================================================================
@router.get("/db-query-status")
def get_ai_db_query_status(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    ConfigModel = getattr(models, "SystemConfig", None)
    raw_global_enabled = True
    if ConfigModel:
        cfg = db.query(ConfigModel).filter(ConfigModel.config_key == "ai_database_query_enabled").first()
        if cfg and str(cfg.config_value).lower() == "false":
            raw_global_enabled = False

    user_enabled = is_db_query_globally_enabled(current_user, db)
    has_clearance = check_ai_db_query_clearance(current_user)
    is_hc = _is_high_command_admin(current_user)
    hr_scope = _get_ai_hr_scope(current_user)
    eru_scope = "GLOBAL" if _is_global_eru_999_ai_user(current_user) else (
        "REGIONAL" if check_ai_eru_999_clearance(current_user) else "NONE"
    )
    return {
        "status": "online",
        "ai_database_query_enabled": raw_global_enabled,
        "global_db_query_enabled": raw_global_enabled,
        "universal_kill_active": not raw_global_enabled,
        "can_run_db_query": bool(user_enabled and has_clearance),
        "effective_db_query_enabled": bool(user_enabled and has_clearance),
        "can_toggle_global": bool(is_hc),
        "can_toggle_personal": False,
        "hr_scope": hr_scope or "NONE",
        "eru_999_scope": eru_scope,
        "pii_to_llm_enabled": _allow_pii_to_llm(),
        "user": current_user.fnum,
    }


@router.post("/admin/toggle-db-query")
def toggle_ai_database_queries(
    payload: Optional[ToggleDbQueryPayload] = Body(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_high_command_admin(current_user):
        perms = _parse_user_perms(current_user)
        has_delegated_power = (
            perms.get("can_approve") is True
            or perms.get("system_admin") is True
            or perms.get("ai_hr_access") is True
        )
        if not has_delegated_power:
            raise HTTPException(
                status_code=403,
                detail="Clearance Denied: Super Admin, High Command, or delegated authorization required to toggle the global AI kill switch.",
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
        "global_db_query_enabled": new_bool_state,
        "universal_kill_active": not new_bool_state,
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
# 6. PUBLIC ASSISTANT (CONVERSATIONAL + DOCS ONLY)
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

        try:
            response, used_model = _generate_content_with_fallback(
                client=client,
                contents=contents,
                system_instruction=system_rules,
            )
            raw_text = response.text if hasattr(response, "text") else str(response)
            clean_reply, followups = _extract_suggested_followups(raw_text)
        except Exception as ai_err:
            if not retrieved_docs:
                raise ai_err
            clean_reply = f"Support AI is temporarily busy; here are the matching system guide excerpts:\n\n{retrieved_docs}"
            followups = []
            used_model = "direct-manual-fallback"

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
# 7. AUTHENTICATED TACTICAL AI (UNARY ENDPOINT)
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
        db_allowed = bool(is_db_query_globally_enabled(current_user, db) and check_ai_db_query_clearance(current_user))
        hr_scope = _get_ai_hr_scope(current_user)
        user_perms = _parse_user_perms(current_user)
        can_view_confidential_hr = _is_high_command_admin(current_user) or user_perms.get("ai_hr_confidential") is True
        user_tier_scope = f"HR:{hr_scope or 'NONE'} | Station:{current_user.station} | Region:{current_user.region}"

        parsed_history = _parse_history(history)
        system_rules = _build_system_rules(
            current_user=current_user,
            hr_scope=hr_scope,
            can_view_confidential_hr=can_view_confidential_hr,
            is_first_turn=(len(parsed_history) == 0),
            current_page=current_page,
        )

        tracker = {"records_scanned": 0, "tools_used": [], "sources": [], "errors": []}
        manual_context, db_context, open_tags = _prefetch_operational_context(
            db=db,
            current_user=current_user,
            prompt=prompt,
            current_page=current_page,
            db_allowed=db_allowed,
            can_view_confidential_hr=can_view_confidential_hr,
            tracker=tracker,
        )

        enriched_prompt = _compose_enriched_prompt(prompt, manual_context, db_context)
        file_bytes = file.file.read() if file else None
        file_mime = file.content_type if file else None
        contents = _build_conversation_contents(parsed_history, enriched_prompt, file_bytes, file_mime)

        try:
            response, used_model = _generate_content_with_fallback(
                client=client,
                contents=contents,
                system_instruction=system_rules,
            )
            raw_text = response.text if hasattr(response, "text") else str(response)
            clean_reply, followups = _extract_suggested_followups(raw_text)
        except Exception as ai_err:
            direct_reply = _build_direct_fallback_reply(manual_context, db_context, open_tags)
            if not direct_reply:
                raise ai_err
            clean_reply = direct_reply
            followups = []
            used_model = "direct-prefetched-fallback"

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
            changes_summary=f"{current_user.fnum} queried Tactical AI (Sources: {', '.join(tracker['tools_used']) or 'Chat'}): \"{prompt[:120]}\"",
        )

        return {
            "response": clean_reply,
            "suggested_followups": followups,
            "sources": tracker["sources"],
            "metadata": {
                "database_query_status": (
                    f"Pre-Fetched ({', '.join(tracker['tools_used'])})"
                    if tracker["tools_used"]
                    else "Fast Conversational Mode"
                ),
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
# 8. STREAMING SSE ENDPOINT (SERVER PRE-FETCH + PURE FAST STREAMING)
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

    db_allowed = bool(is_db_query_globally_enabled(current_user, db) and check_ai_db_query_clearance(current_user))
    hr_scope = _get_ai_hr_scope(current_user)
    user_perms = _parse_user_perms(current_user)
    can_view_confidential_hr = _is_high_command_admin(current_user) or user_perms.get("ai_hr_confidential") is True

    system_rules = _build_system_rules(
        current_user=current_user,
        hr_scope=hr_scope,
        can_view_confidential_hr=can_view_confidential_hr,
        is_first_turn=(len(parsed_history) == 0),
        current_page=current_page,
    )
    tracker = {"records_scanned": 0, "tools_used": [], "sources": [], "errors": []}

    def event_generator():
        client = _make_genai_client(api_key)
        full_reply: List[str] = []
        used_model = None
        last_err = None

        yield f"data: {json.dumps({'type': 'status', 'text': 'Querying scoped KMP ledgers & manual...'})}\n\n"

        manual_context, db_context, open_tags = _prefetch_operational_context(
            db=db,
            current_user=current_user,
            prompt=prompt,
            current_page=current_page,
            db_allowed=db_allowed,
            can_view_confidential_hr=can_view_confidential_hr,
            tracker=tracker,
        )

        if tracker["sources"]:
            yield f"data: {json.dumps({'type': 'sources', 'sources': tracker['sources']})}\n\n"

        if db_context:
            scanned = tracker["records_scanned"]
            yield f"data: {json.dumps({'type': 'status', 'text': f'Synthesizing {scanned} scoped records...'})}\n\n"
        else:
            yield f"data: {json.dumps({'type': 'status', 'text': 'Generating response...'})}\n\n"

        enriched_prompt = _compose_enriched_prompt(prompt, manual_context, db_context)
        contents = _build_conversation_contents(parsed_history, enriched_prompt, file_bytes, file_mime)

        candidates = _get_candidate_models()
        for m_idx, m in enumerate(candidates):
            gen_config = _make_gen_config(system_rules, model_name=m)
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

        if not full_reply:
            direct_reply = _build_direct_fallback_reply(manual_context, db_context, open_tags)
            if direct_reply:
                full_reply.append(direct_reply)
                used_model = "direct-prefetched-fallback"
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
            changes_summary=f"{current_user.fnum} streamed Tactical AI query (Sources: {', '.join(tracker['tools_used']) or 'Chat'}): \"{prompt[:120]}\"",
        )

        yield f"data: {json.dumps({'type': 'done', 'response': clean_reply, 'suggested_followups': followups, 'sources': tracker['sources'], 'tools_used': tracker['tools_used'], 'records_scanned': tracker['records_scanned'], 'ai_model_used': used_model})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache, no-transform"},
    )


# ====================================================================
# 9. CRASH TELEMETRY & BACKGROUND PROCESSING
# ====================================================================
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
                    from app.core.security import decode_access_token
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
