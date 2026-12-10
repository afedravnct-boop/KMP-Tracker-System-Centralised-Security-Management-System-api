# routers/charge_office_handover.py
import json
import re
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pytz
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import database, models
from app.database import get_logs_db

router = APIRouter(prefix="/api/v1/charge-office", tags=["Charge Office Handover"])

CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS = 5
CHARGE_OFFICE_SHIFT_HOURS = 12

_CHARGE_OFFICE_LOCK = threading.RLock()
_ACTIVE_CO_SESSIONS: Dict[str, List[Dict[str, Any]]] = {}
_LAST_CO_SHIFT_STATE: Dict[str, Dict[str, Any]] = {}
_CO_ASSIGNED_TAGS: Dict[str, List[Dict[str, str]]] = {}


def _current_user_dep(
    request: Request,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
):
    import auth as auth_module

    return auth_module.get_current_user(request=request, token=None, db=db, logs_db=logs_db)


def get_eat_now_naive() -> datetime:
    eat_tz = pytz.timezone("Africa/Nairobi")
    return datetime.now(eat_tz).replace(tzinfo=None)


def get_eat_time_str() -> str:
    return get_eat_now_naive().strftime("%Y-%m-%d %H:%M:%S")


def _log_activity(logs_db: Session, fnum: str, action: str, module: str, details: str) -> None:
    try:
        new_activity = models.Activity_Logs(
            fnum=str(fnum or "SYSTEM").strip().upper(),
            action=str(action or "ACTION").strip().upper(),
            module=str(module or "GENERAL").strip().upper(),
            details=details,
            created_at=get_eat_time_str(),
        )
        logs_db.add(new_activity)
        logs_db.commit()
    except Exception as exc:
        logs_db.rollback()
        print(f"⚠️ Charge Office Activity Log Failure [{action}]: {exc}")


def normalize_co_fnum(fnum_str: Optional[str]) -> str:
    if not fnum_str:
        return ""
    return str(fnum_str).strip().upper()


def is_charge_office_user(user: Any) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return (
        role in ["CHARGE_OFFICE", "STATION_CHARGE_OFFICE", "CO_DESK"]
        or "CHARGE OFFICE" in pos
        or bool(re.match(r"^CO[\s_\-]", fnum))
    )


def get_charge_office_station_key(user: Any) -> str:
    reg = str(getattr(user, "region", "") or "KMP HEADQUARTERS").strip().upper()
    stn = str(getattr(user, "station", "") or "HQ").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return f"{fnum}::{reg}::{stn}"


def _get_nominal_roll_model():
    return getattr(
        models,
        "NominalRoll",
        getattr(models, "Nominal_Roll", getattr(models, "nominal_roll", None)),
    )


def _station_variants(station: Optional[str]) -> List[str]:
    clean_stn = str(station or "HQ").strip().upper()
    base_stn = re.sub(r"(\s+HEADQUARTERS|\s+HQ)$", "", clean_stn).strip()
    variants = {clean_stn}
    if base_stn:
        variants.add(base_stn)
        variants.add(f"{base_stn} HEADQUARTERS")
    return [v for v in variants if v]


def resolve_station_oc_from_nominal_roll(
    db: Session, station: Optional[str], region: Optional[str] = None
) -> Dict[str, Any]:
    clean_stn = str(station or "HQ").strip().upper()
    clean_reg = str(region or "KMP HEADQUARTERS").strip().upper()
    fallback = {
        "fnum": "",
        "rank": "",
        "name": "UNASSIGNED OC STATION",
        "position": "OC STATION",
        "station": clean_stn,
        "region": clean_reg,
        "locked": True,
    }
    NominalModel = _get_nominal_roll_model()
    if not NominalModel or not clean_stn:
        return fallback

    base_stn = clean_stn.replace(" POLICE STATION", "").replace(" DIVISION", "").strip()
    try:
        stn_conds = [func.upper(NominalModel.station) == clean_stn]
        if base_stn and base_stn != clean_stn:
            stn_conds.append(func.upper(NominalModel.station).ilike(f"%{base_stn}%"))

        candidates = db.query(NominalModel).filter(or_(*stn_conds)).all()
        for rec in candidates:
            pos_val = str(getattr(rec, "position", "") or "").strip().upper()
            if (
                "OC STATION" in pos_val
                or "OC DIV" in pos_val
                or re.search(r"\bOC\b", pos_val)
            ) and ("OC CID" not in pos_val and "OC CI" not in pos_val and "OC POST" not in pos_val):
                rec_fnum = str(getattr(rec, "f_num", getattr(rec, "fnum", "")) or "").strip().upper()
                return {
                    "fnum": rec_fnum,
                    "rank": str(getattr(rec, "rank", "") or "").strip().upper(),
                    "name": str(getattr(rec, "name", "") or "").strip().upper(),
                    "position": pos_val,
                    "station": str(getattr(rec, "station", clean_stn) or clean_stn).strip().upper(),
                    "region": str(getattr(rec, "region", clean_reg) or clean_reg).strip().upper(),
                    "locked": True,
                }
    except Exception as exc:
        print(f"⚠️ Nominal Roll OC resolution warning for [{clean_stn}]: {exc}")

    return fallback


def get_station_nominal_candidates(db: Session, station: Optional[str]) -> List[Dict[str, str]]:
    NominalModel = _get_nominal_roll_model()
    clean_stn = str(station or "").strip().upper()
    if not NominalModel or not clean_stn:
        return []

    base_stn = clean_stn.replace(" POLICE STATION", "").replace(" DIVISION", "").strip()
    try:
        stn_conds = [func.upper(NominalModel.station) == clean_stn]
        if base_stn and base_stn != clean_stn:
            stn_conds.append(func.upper(NominalModel.station).ilike(f"%{base_stn}%"))

        rows = db.query(NominalModel).filter(or_(*stn_conds)).all()
        candidates: List[Dict[str, str]] = []
        for r in rows:
            fnum_val = str(getattr(r, "f_num", getattr(r, "fnum", "")) or "").strip().upper()
            name_val = str(getattr(r, "name", "") or "").strip().upper()
            if not fnum_val and not name_val:
                continue
            candidates.append(
                {
                    "fnum": fnum_val,
                    "rank": str(getattr(r, "rank", "") or "").strip().upper(),
                    "name": name_val,
                    "position": str(getattr(r, "position", "") or "").strip().upper(),
                }
            )
        return candidates
    except Exception as exc:
        print(f"⚠️ Nominal Roll candidate lookup warning for [{clean_stn}]: {exc}")
        return []


def lookup_nominal_officer(
    db: Session,
    station: Optional[str],
    fnum: Optional[str],
    rank: Optional[str],
    name: Optional[str],
) -> Dict[str, Any]:
    clean_fnum = normalize_co_fnum(fnum)
    clean_rank = str(rank or "").strip().upper()
    clean_name = str(name or "").strip().upper()

    for cand in get_station_nominal_candidates(db, station):
        if clean_fnum and cand["fnum"] == clean_fnum:
            return {
                "fnum": cand["fnum"],
                "rank": clean_rank or cand["rank"] or "PC",
                "name": clean_name or cand["name"],
                "position": cand["position"],
                "from_nominal_roll": True,
            }

    return {
        "fnum": clean_fnum,
        "rank": clean_rank or "PC",
        "name": clean_name,
        "position": "DUTY / SD DESK",
        "from_nominal_roll": False,
    }


def normalize_constable_tags(
    raw_tags: Optional[Any], fallback_constable: Optional[Dict[str, Any]] = None
) -> List[Dict[str, str]]:
    tags: List[Dict[str, str]] = []
    seen = set()

    if isinstance(raw_tags, str) and raw_tags.strip():
        try:
            parsed = json.loads(raw_tags)
            if isinstance(parsed, list):
                raw_tags = parsed
        except Exception:
            raw_tags = [part.strip() for part in raw_tags.split(",") if part.strip()]

    if isinstance(raw_tags, list):
        for item in raw_tags:
            if isinstance(item, dict):
                t_fnum = normalize_co_fnum(item.get("fnum") or item.get("f_num"))
                t_rank = str(item.get("rank") or "").strip().upper()
                t_name = str(item.get("name") or "").strip().upper()
            else:
                text_val = str(item or "").strip().upper()
                if not text_val:
                    continue
                t_fnum = text_val
                t_rank = ""
                t_name = text_val
            key = f"{t_fnum}|{t_name}"
            if (t_fnum or t_name) and key not in seen:
                seen.add(key)
                tags.append({"fnum": t_fnum, "rank": t_rank, "name": t_name})

    if fallback_constable:
        c_fnum = normalize_co_fnum(fallback_constable.get("fnum"))
        c_rank = str(fallback_constable.get("rank") or "").strip().upper()
        c_name = str(fallback_constable.get("name") or "").strip().upper()
        key = f"{c_fnum}|{c_name}"
        if (c_fnum or c_name) and key not in seen:
            seen.add(key)
            tags.append({"fnum": c_fnum, "rank": c_rank, "name": c_name})

    return tags


def prune_and_get_active_sessions(s_key: str, now_dt: Optional[datetime] = None) -> List[Dict[str, Any]]:
    current_dt = now_dt or get_eat_now_naive()
    with _CHARGE_OFFICE_LOCK:
        sessions = _ACTIVE_CO_SESSIONS.get(s_key, [])
        active: List[Dict[str, Any]] = []
        for sess in sessions:
            if not sess.get("active", True):
                continue
            started_at: datetime = sess.get("shift_started_at", current_dt)
            if (current_dt - started_at) >= timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS):
                sess["active"] = False
                sess["ended_reason"] = "12_HOUR_SHIFT_COMPLETED"
                continue
            active.append(sess)
        _ACTIVE_CO_SESSIONS[s_key] = active
        return active


def _to_optional_bool(val: Any) -> Optional[bool]:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"true", "1", "yes"}:
            return True
        if low in {"false", "0", "no"}:
            return False
    return None


def normalize_additional_personnel(
    db: Session,
    station: str,
    raw_entries: Any,
    fallback_entries: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    if raw_entries is None:
        return list(fallback_entries or [])

    if isinstance(raw_entries, str):
        try:
            raw_entries = json.loads(raw_entries)
        except Exception:
            raw_entries = []

    if not isinstance(raw_entries, list) or len(raw_entries) == 0:
        return list(fallback_entries or [])

    normalized: List[Dict[str, Any]] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        responsibility = str(item.get("responsibility") or item.get("role") or "").strip().upper()
        fnum = str(item.get("fnum") or "").strip().upper()
        name = str(item.get("name") or "").strip().upper()
        rank = str(item.get("rank") or "").strip().upper()
        if not responsibility or (not fnum and not name):
            continue

        resolved = lookup_nominal_officer(db, station, fnum, rank, name)
        normalized.append({
            "responsibility": responsibility,
            "fnum": resolved.get("fnum") or fnum,
            "rank": resolved.get("rank") or rank,
            "name": resolved.get("name") or name,
        })

    return normalized


def open_charge_office_session(db: Session, user: Any, body: Dict[str, Any]) -> Dict[str, Any]:
    now_dt = get_eat_now_naive()
    s_key = get_charge_office_station_key(user)
    active_sessions = prune_and_get_active_sessions(s_key, now_dt)

    if len(active_sessions) >= CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS:
        return {
            "allowed": False,
            "detail": (
                f"Maximum {CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS} concurrent Charge Office sessions "
                f"are already active for {user.station}. Hand over or close an active session first."
            ),
        }

    oc_info = resolve_station_oc_from_nominal_roll(db, user.station, user.region)
    candidates = get_station_nominal_candidates(db, user.station)

    with _CHARGE_OFFICE_LOCK:
        last_state = _LAST_CO_SHIFT_STATE.get(s_key, {})
        last_duty = last_state.get("duty_officer") or {}
        last_constable = last_state.get("sd_constable") or {}
        last_additional = last_state.get("additional_personnel") or []
        stored_tags = _CO_ASSIGNED_TAGS.get(s_key, [])

    use_last_do = _to_optional_bool(body.get("use_last_duty_officer"))
    has_explicit_do = bool(
        str(body.get("duty_officer_fnum") or "").strip()
        or str(body.get("duty_officer_name") or "").strip()
    )

    if use_last_do is True or (use_last_do is None and not has_explicit_do and last_duty.get("fnum")):
        duty_officer = {
            "fnum": last_duty.get("fnum", ""),
            "rank": last_duty.get("rank", ""),
            "name": last_duty.get("name", ""),
            "position": last_duty.get("position", "DUTY OFFICER"),
            "cadence": str(body.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper(),
            "is_last_signed": True,
        }
    else:
        resolved_do = lookup_nominal_officer(
            db,
            user.station,
            body.get("duty_officer_fnum"),
            body.get("duty_officer_rank"),
            body.get("duty_officer_name"),
        )
        duty_officer = {
            **resolved_do,
            "cadence": str(body.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper(),
            "is_last_signed": bool(last_duty.get("fnum") and resolved_do.get("fnum") == last_duty.get("fnum")),
        }

    use_last_sdc = _to_optional_bool(body.get("use_last_sd_constable"))
    has_explicit_sdc = bool(
        str(body.get("sd_constable_fnum") or "").strip()
        or str(body.get("sd_constable_name") or "").strip()
    )

    if use_last_sdc is True or (use_last_sdc is None and not has_explicit_sdc and last_constable.get("fnum")):
        sd_constable = {
            "fnum": last_constable.get("fnum", ""),
            "rank": last_constable.get("rank", ""),
            "name": last_constable.get("name", ""),
            "position": last_constable.get("position", "SD CONSTABLE"),
            "is_last_signed": True,
        }
    else:
        resolved_sdc = lookup_nominal_officer(
            db,
            user.station,
            body.get("sd_constable_fnum"),
            body.get("sd_constable_rank"),
            body.get("sd_constable_name"),
        )
        sd_constable = {
            **resolved_sdc,
            "is_last_signed": bool(
                last_constable.get("fnum") and resolved_sdc.get("fnum") == last_constable.get("fnum")
            ),
        }

    additional_personnel = normalize_additional_personnel(
        db,
        user.station,
        body.get("additional_personnel"),
        fallback_entries=last_additional,
    )

    assigned_tags = normalize_constable_tags(
        body.get("assigned_constable_tags") if "assigned_constable_tags" in body else stored_tags,
        fallback_constable=sd_constable,
    )

    session_jti = str(uuid.uuid4())
    shift_expires_at = now_dt + timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS)

    with _CHARGE_OFFICE_LOCK:
        slot_number = len(_ACTIVE_CO_SESSIONS.get(s_key, [])) + 1
        session_record = {
            "jti": session_jti,
            "slot": slot_number,
            "station": str(user.station or "HQ").strip().upper(),
            "region": str(user.region or "KMP HEADQUARTERS").strip().upper(),
            "oc_station": oc_info,
            "duty_officer": duty_officer,
            "sd_constable": sd_constable,
            "additional_personnel": additional_personnel,
            "assigned_constable_tags": assigned_tags,
            "shift_started_at": now_dt,
            "shift_expires_at": shift_expires_at,
            "last_seen_at": now_dt,
            "active": True,
        }
        _ACTIVE_CO_SESSIONS.setdefault(s_key, []).append(session_record)
        _LAST_CO_SHIFT_STATE[s_key] = {
            "duty_officer": duty_officer,
            "sd_constable": sd_constable,
            "additional_personnel": additional_personnel,
            "updated_at": now_dt.isoformat(),
        }
        _CO_ASSIGNED_TAGS[s_key] = assigned_tags

    return {
        "allowed": True,
        "jti": session_jti,
        "slot": slot_number,
        "max_concurrent_sessions": CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
        "active_sessions_count": slot_number,
        "shift_duration_hours": CHARGE_OFFICE_SHIFT_HOURS,
        "shift_started_at": now_dt.isoformat(),
        "shift_expires_at": shift_expires_at.isoformat(),
        "oc_station": oc_info,
        "duty_officer": duty_officer,
        "sd_constable": sd_constable,
        "additional_personnel": additional_personnel,
        "last_duty_officer": last_duty,
        "last_sd_constable": last_constable,
        "last_additional_personnel": last_additional,
        "assigned_constable_tags": assigned_tags,
        "nominal_roll_candidates": candidates,
        "handover_prompts": {
            "ask_last_duty_officer": bool(last_duty.get("fnum")),
            "ask_last_sd_constable": bool(last_constable.get("fnum")),
        },
    }


def validate_active_charge_office_session(db: Session, user: Any, co_jti: Optional[str]) -> Optional[Dict[str, Any]]:
    now_dt = get_eat_now_naive()
    s_key = get_charge_office_station_key(user)
    active_list = prune_and_get_active_sessions(s_key, now_dt)
    if not co_jti:
        return None
    matched = next((s for s in active_list if s.get("jti") == co_jti), None)
    if not matched:
        return None
    matched["last_seen_at"] = now_dt
    matched["oc_station"] = resolve_station_oc_from_nominal_roll(db, user.station, user.region)
    return matched


def close_charge_office_session(user: Any, co_jti: Optional[str], reason: str = "LOGOUT") -> None:
    s_key = get_charge_office_station_key(user)
    with _CHARGE_OFFICE_LOCK:
        for sess in _ACTIVE_CO_SESSIONS.get(s_key, []):
            if not co_jti or sess.get("jti") == co_jti:
                sess["active"] = False
                sess["ended_reason"] = reason


def get_charge_office_context_payload(db: Session, user: Any, current_sess: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    now_dt = get_eat_now_naive()
    s_key = get_charge_office_station_key(user)
    active_sessions = prune_and_get_active_sessions(s_key, now_dt)
    oc_info = resolve_station_oc_from_nominal_roll(db, user.station, user.region)
    started_at = current_sess.get("shift_started_at", now_dt) if current_sess else now_dt
    elapsed_hours = round((now_dt - started_at).total_seconds() / 3600.0, 2)

    with _CHARGE_OFFICE_LOCK:
        last_state = _LAST_CO_SHIFT_STATE.get(s_key, {})
        assigned_tags = _CO_ASSIGNED_TAGS.get(s_key, [])

    last_additional = last_state.get("additional_personnel") or []
    active_additional = (current_sess or {}).get("additional_personnel") or last_additional

    return {
        "station": str(user.station or "HQ").strip().upper(),
        "region": str(user.region or "KMP HEADQUARTERS").strip().upper(),
        "max_concurrent_sessions": CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
        "active_sessions_count": len(active_sessions),
        "shift_duration_hours": CHARGE_OFFICE_SHIFT_HOURS,
        "elapsed_shift_hours": elapsed_hours,
        "shift_due_for_handover": elapsed_hours >= CHARGE_OFFICE_SHIFT_HOURS,
        "oc_station": oc_info,
        "active_session": current_sess,
        "additional_personnel": active_additional,
        "last_duty_officer": last_state.get("duty_officer") or {},
        "last_sd_constable": last_state.get("sd_constable") or {},
        "last_additional_personnel": last_additional,
        "assigned_constable_tags": assigned_tags,
        "nominal_roll_candidates": get_station_nominal_candidates(db, user.station),
    }


def apply_charge_office_handover(
    db: Session,
    user: Any,
    current_sess: Optional[Dict[str, Any]],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    now_dt = get_eat_now_naive()
    s_key = get_charge_office_station_key(user)
    oc_info = resolve_station_oc_from_nominal_roll(db, user.station, user.region)

    with _CHARGE_OFFICE_LOCK:
        last_state = _LAST_CO_SHIFT_STATE.get(s_key, {})
        last_duty = (current_sess or {}).get("duty_officer") or last_state.get("duty_officer") or {}
        last_constable = (current_sess or {}).get("sd_constable") or last_state.get("sd_constable") or {}
        last_additional = (current_sess or {}).get("additional_personnel") or last_state.get("additional_personnel") or []
        stored_tags = _CO_ASSIGNED_TAGS.get(s_key, [])

    cadence = str(payload.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper()
    if payload.get("use_last_duty_officer") is True and last_duty.get("fnum"):
        next_duty = {**last_duty, "cadence": cadence}
    elif payload.get("duty_officer_fnum") or payload.get("duty_officer_name"):
        next_duty = {
            **lookup_nominal_officer(
                db,
                user.station,
                payload.get("duty_officer_fnum"),
                payload.get("duty_officer_rank"),
                payload.get("duty_officer_name"),
            ),
            "cadence": cadence,
        }
    else:
        next_duty = {**last_duty, "cadence": cadence}

    if payload.get("use_last_sd_constable") is True and last_constable.get("fnum"):
        next_constable = {**last_constable}
    elif payload.get("sd_constable_fnum") or payload.get("sd_constable_name"):
        next_constable = lookup_nominal_officer(
            db,
            user.station,
            payload.get("sd_constable_fnum"),
            payload.get("sd_constable_rank"),
            payload.get("sd_constable_name"),
        )
    else:
        next_constable = {**last_constable}

    next_additional = normalize_additional_personnel(
        db,
        user.station,
        payload.get("additional_personnel"),
        fallback_entries=last_additional,
    )

    next_tags = normalize_constable_tags(
        payload.get("assigned_constable_tags") if "assigned_constable_tags" in payload else stored_tags,
        fallback_constable=next_constable,
    )

    with _CHARGE_OFFICE_LOCK:
        if current_sess:
            current_sess["duty_officer"] = next_duty
            current_sess["sd_constable"] = next_constable
            current_sess["additional_personnel"] = next_additional
            current_sess["oc_station"] = oc_info
            current_sess["assigned_constable_tags"] = next_tags
            current_sess["shift_started_at"] = now_dt
            current_sess["shift_expires_at"] = now_dt + timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS)
            current_sess["last_seen_at"] = now_dt

        _LAST_CO_SHIFT_STATE[s_key] = {
            "duty_officer": next_duty,
            "sd_constable": next_constable,
            "additional_personnel": next_additional,
            "updated_at": now_dt.isoformat(),
        }
        _CO_ASSIGNED_TAGS[s_key] = next_tags

    return {
        "shift_started_at": now_dt.isoformat(),
        "shift_expires_at": (now_dt + timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS)).isoformat(),
        "oc_station": oc_info,
        "duty_officer": next_duty,
        "sd_constable": next_constable,
        "additional_personnel": next_additional,
        "assigned_constable_tags": next_tags,
    }


def get_all_active_charge_office_stations(db: Session) -> List[Dict[str, Any]]:
    now_dt = get_eat_now_naive()
    with _CHARGE_OFFICE_LOCK:
        station_keys = list(_ACTIVE_CO_SESSIONS.keys())

    summaries: List[Dict[str, Any]] = []
    for s_key in station_keys:
        active_list = prune_and_get_active_sessions(s_key, now_dt)
        if not active_list:
            continue
        latest = active_list[-1]
        parts = s_key.split("::")
        account_fnum = parts[0] if len(parts) > 0 else ""
        region = latest.get("region") or (parts[1] if len(parts) > 1 else "KMP HEADQUARTERS")
        station = latest.get("station") or (parts[2] if len(parts) > 2 else "HQ")
        oc_info = resolve_station_oc_from_nominal_roll(db, station, region)

        summaries.append(
            {
                "account_fnum": account_fnum,
                "station": station,
                "region": region,
                "active_sessions_count": len(active_list),
                "max_concurrent_sessions": CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
                "oc_station": oc_info,
                "duty_officer": latest.get("duty_officer") or {},
                "sd_constable": latest.get("sd_constable") or {},
                "additional_personnel": latest.get("additional_personnel") or [],
                "assigned_constable_tags": latest.get("assigned_constable_tags") or [],
                "shift_started_at": (
                    latest["shift_started_at"].isoformat()
                    if isinstance(latest.get("shift_started_at"), datetime)
                    else str(latest.get("shift_started_at") or "")
                ),
            }
        )

    return sorted(summaries, key=lambda item: (item["region"], item["station"]))


class ChargeOfficeHandoverCreate(BaseModel):
    sd_ref: Optional[str] = None
    station: Optional[str] = None
    region: Optional[str] = None
    division: Optional[str] = None
    date_recorded: str
    time_recorded: str
    shift_label: Optional[str] = "DUTY HANDOVER"
    handover_narrative: str
    created_by_account: Optional[str] = None


def _is_god_mode_user(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    return role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]


def _is_regional_command_user(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in ["RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "SYSTEM_MANAGER"]
        or "RPC" in pos
        or "REGIONAL COMMANDER" in pos
    )


def _is_division_or_oc_user(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in ["STATION_ADMIN", "DIVISION_ADMIN", "DPC"]
        or "OC STATION" in pos
        or "OC STN" in pos
        or "OC DIV" in pos
        or "DIVISION COMMANDER" in pos
        or "DIV COMDR" in pos
        or "DPC" in pos
    )


def _require_handover_access(user: models.Users) -> None:
    if (
        _is_god_mode_user(user)
        or _is_regional_command_user(user)
        or _is_division_or_oc_user(user)
        or is_charge_office_user(user)
    ):
        return

    role = str(getattr(user, "role", "") or "").strip().upper()
    station = str(getattr(user, "station", "") or "").strip().upper()
    hq_units = {
        "",
        "HQ",
        "KMP CID",
        "KMP TRAFFIC",
        "KMP ICT",
        "KMP FLYING SQUAD",
        "KMP CRIME INTELLIGENCE",
        "NAGURU",
    }
    if role == "USER" and station not in hq_units and "HEADQUARTERS" not in station:
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Clearance Denied: Charge Office Handover is restricted to station personnel, OCs, Division/Regional Commanders, and Super Admins.",
    )


def _get_handover_model():
    model = getattr(
        models,
        "ChargeOfficeShiftHandover",
        getattr(models, "ChargeOfficeHandovers", None),
    )
    if not model:
        raise HTTPException(
            status_code=500,
            detail="ChargeOfficeHandovers model not configured in app/models.py.",
        )
    return model


def _get_crime_model():
    for name in ("Crime_Reports", "CrimeReports", "crime_reports", "Reports", "reports"):
        if hasattr(models, name):
            return getattr(models, name)
    return None


def derive_next_sd_ref(db: Session, HandoverModel, station: str, date_recorded: str) -> str:
    """
    Derives sequential SD Reference from serial number + entry date across both
    ChargeOfficeHandovers and Crime_Reports for the station (e.g. 01/09/12/2026).
    """
    clean_date = (date_recorded or "").strip()
    if not re.match(r"^\d{2}/\d{2}/\d{4}$", clean_date):
        clean_date = get_eat_now_naive().strftime("%d/%m/%Y")

    variants = _station_variants(station)
    max_serial = 0
    pad_width = 2

    if HandoverModel and variants:
        co_rows = (
            db.query(HandoverModel.sd_ref)
            .filter(
                func.upper(HandoverModel.station).in_(variants),
                HandoverModel.date_recorded == clean_date,
            )
            .all()
        )
        for (ref_val,) in co_rows:
            txt = re.sub(r"^SD\s*REF\s*:\s*", "", str(ref_val or "").strip().upper())
            m = re.match(rf"^(\d{{1,4}})/{re.escape(clean_date)}$", txt)
            if m:
                max_serial = max(max_serial, int(m.group(1)))
                pad_width = max(pad_width, len(m.group(1)))

    CrimeModel = _get_crime_model()
    if CrimeModel and hasattr(CrimeModel, "sd_ref") and variants:
        cr_rows = (
            db.query(CrimeModel.sd_ref)
            .filter(
                func.upper(CrimeModel.station).in_(variants),
                func.upper(CrimeModel.sd_ref).like(f"%/{clean_date}"),
            )
            .all()
        )
        for (ref_val,) in cr_rows:
            txt = re.sub(r"^SD\s*REF\s*:\s*", "", str(ref_val or "").strip().upper())
            m = re.match(rf"^(\d{{1,4}})/{re.escape(clean_date)}$", txt)
            if m:
                max_serial = max(max_serial, int(m.group(1)))
                pad_width = max(pad_width, len(m.group(1)))

    next_serial = str(max_serial + 1).zfill(pad_width)
    return f"{next_serial}/{clean_date}"


@router.get("/next-sd-ref")
def get_next_charge_office_sd_ref(
    date_recorded: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_handover_access(current_user)
    HandoverModel = _get_handover_model()
    target_stn = (
        str(station or current_user.station or "HQ").strip().upper()
        if _is_god_mode_user(current_user)
        else str(current_user.station or "HQ").strip().upper()
    )
    target_date = (date_recorded or get_eat_now_naive().strftime("%d/%m/%Y")).strip()
    next_ref = derive_next_sd_ref(db, HandoverModel, target_stn, target_date)
    return {"sd_ref": next_ref, "station": target_stn, "date_recorded": target_date}


@router.get("/handovers")
def list_charge_office_handovers(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_handover_access(current_user)
    HandoverModel = _get_handover_model()

    query = db.query(HandoverModel)
    user_region = str(current_user.region or "").strip().upper()
    user_station = str(current_user.station or "").strip().upper()
    user_division = str(current_user.division or user_station).strip().upper()

    if _is_god_mode_user(current_user):
        if region and region.strip().upper() not in ["ALL", "ALL REGIONS"]:
            query = query.filter(func.upper(HandoverModel.region) == region.strip().upper())
        if station and station.strip().upper() not in ["ALL", "ALL STATIONS"]:
            query = query.filter(func.upper(HandoverModel.station).in_(_station_variants(station)))
    elif _is_regional_command_user(current_user):
        query = query.filter(func.upper(HandoverModel.region) == user_region)
    elif _is_division_or_oc_user(current_user):
        query = query.filter(
            or_(
                func.upper(HandoverModel.station).in_(_station_variants(user_station)),
                func.upper(HandoverModel.division) == user_division,
                func.upper(HandoverModel.division) == user_station,
            )
        )
    else:
        query = query.filter(func.upper(HandoverModel.station).in_(_station_variants(user_station)))

    rows = query.order_by(HandoverModel.id.desc()).limit(500).all()
    return [
        {
            "id": r.id,
            "sd_ref": r.sd_ref,
            "station": r.station,
            "region": r.region,
            "division": r.division,
            "date_recorded": r.date_recorded,
            "time_recorded": r.time_recorded,
            "shift_label": r.shift_label,
            "handover_narrative": r.handover_narrative,
            "created_by_account": r.created_by_account,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.post("/handovers", status_code=status.HTTP_201_CREATED)
def create_charge_office_handover(
    payload: ChargeOfficeHandoverCreate,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_handover_access(current_user)
    HandoverModel = _get_handover_model()

    clean_narrative = str(payload.handover_narrative or "").strip()
    if not clean_narrative:
        raise HTTPException(status_code=400, detail="Handover narrative is mandatory.")

    if _is_god_mode_user(current_user):
        final_station = str(payload.station or current_user.station or "HQ").strip().upper()
        final_region = str(payload.region or current_user.region or "KMP HEADQUARTERS").strip().upper()
        final_division = str(payload.division or current_user.division or final_station).strip().upper()
    else:
        final_station = str(current_user.station or "HQ").strip().upper()
        final_region = str(current_user.region or "KMP HEADQUARTERS").strip().upper()
        final_division = str(current_user.division or final_station).strip().upper()

    clean_date = str(payload.date_recorded or get_eat_now_naive().strftime("%d/%m/%Y")).strip()
    clean_sd_ref = (
        str(payload.sd_ref or "").strip().upper()
        or derive_next_sd_ref(db, HandoverModel, final_station, clean_date)
    )

    duplicate = (
        db.query(HandoverModel)
        .filter(
            func.upper(HandoverModel.station).in_(_station_variants(final_station)),
            HandoverModel.date_recorded == clean_date,
            func.upper(HandoverModel.sd_ref) == clean_sd_ref,
        )
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=400,
            detail=f"Duplicate Rejection: SD Ref '{clean_sd_ref}' already exists for {final_station} on {clean_date}.",
        )

    entry_type = str(payload.shift_label or "DUTY HANDOVER").strip().upper()
    created_account = normalize_co_fnum(current_user.fnum or payload.created_by_account or "CHARGE_OFFICE")

    new_entry = HandoverModel(
        sd_ref=clean_sd_ref,
        station=final_station,
        region=final_region,
        division=final_division,
        date_recorded=clean_date,
        time_recorded=str(payload.time_recorded or "").strip(),
        shift_label=entry_type,
        handover_narrative=clean_narrative,
        created_by_account=created_account,
    )

    try:
        db.add(new_entry)
        db.commit()
        db.refresh(new_entry)

        _log_activity(
            logs_db=logs_db,
            fnum=created_account,
            action="CHARGE_OFFICE_HANDOVER",
            module="CHARGE_OFFICE_HANDOVER",
            details=(
                f"[{final_station} / {final_region}] Recorded {entry_type} "
                f"(SD Ref: {clean_sd_ref})."
            ),
        )

        return {
            "status": "success",
            "message": f"Charge Office entry ({entry_type}) recorded under SD Ref {clean_sd_ref}.",
            "id": new_entry.id,
            "sd_ref": new_entry.sd_ref,
            "station": new_entry.station,
            "region": new_entry.region,
            "division": new_entry.division,
            "date_recorded": new_entry.date_recorded,
            "time_recorded": new_entry.time_recorded,
            "shift_label": new_entry.shift_label,
            "handover_narrative": new_entry.handover_narrative,
            "created_by_account": new_entry.created_by_account,
        }
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save Charge Office handover record: {str(exc)}",
        )


@router.get("/active-stations")
def get_active_charge_office_stations_god_mode(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    if not _is_god_mode_user(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Clearance Denied: Global active Charge Office monitor requires Super Admin clearance.",
        )

    stations: List[Dict[str, Any]] = []
    try:
        from services import charge_office_handover as co_service

        if hasattr(co_service, "get_all_active_charge_office_stations"):
            stations = co_service.get_all_active_charge_office_stations(db)
    except Exception:
        pass

    if not stations:
        stations = get_all_active_charge_office_stations(db)

    return {
        "total_active_stations": len(stations),
        "stations": stations,
    }
