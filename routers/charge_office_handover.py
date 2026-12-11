# routers/charge_office_handover.py
import base64
import json
import os
import re
import secrets
import threading
import urllib.parse
import urllib.request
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
DESK_OTP_EXPIRY_MINUTES = 10

_CHARGE_OFFICE_LOCK = threading.RLock()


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


def normalize_ug_phone(phone_str: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(phone_str or ""))
    if not digits:
        return ""
    if digits.startswith("256") and len(digits) == 12:
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 10:
        return f"+256{digits[1:]}"
    if len(digits) == 9 and digits.startswith("7"):
        return f"+256{digits}"
    raw = str(phone_str or "").strip()
    return raw if raw.startswith("+") else f"+{digits}"


def mask_phone(phone_str: Optional[str]) -> str:
    clean = str(phone_str or "").strip()
    if len(clean) < 6:
        return clean or "UNSPECIFIED"
    return f"{clean[:6]}****{clean[-3:]}"


def generate_desk_otp() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


def dispatch_desk_otp_sms(
    phone: str, station: str, desk_label: str, officer_name: str, otp_code: str
) -> Dict[str, Any]:
    e164_phone = normalize_ug_phone(phone)
    if not e164_phone:
        return {"sent": False, "mode": "NO_PHONE", "masked_phone": ""}

    sms_text = (
        f"UPF KMP {station} {desk_label}: Officer {officer_name}, your Charge Office "
        f"desk verification code is {otp_code}. Valid for {DESK_OTP_EXPIRY_MINUTES} mins."
    )

    # 1. Africa's Talking SMS Gateway (Uganda standard)
    at_key = os.getenv("AT_API_KEY", "").strip()
    at_user = os.getenv("AT_USERNAME", "").strip()
    if at_key and at_user:
        try:
            url = (
                "https://api.sandbox.africastalking.com/version1/messaging"
                if at_user.lower() == "sandbox"
                else "https://api.africastalking.com/version1/messaging"
            )
            form_payload = {
                "username": at_user,
                "to": e164_phone,
                "message": sms_text,
            }
            sender_id = os.getenv("AT_SENDER_ID", "").strip()
            if sender_id:
                form_payload["from"] = sender_id
            data = urllib.parse.urlencode(form_payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "apiKey": at_key,
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            return {"sent": True, "mode": "AFRICASTALKING_SMS", "masked_phone": mask_phone(e164_phone)}
        except Exception as exc:
            print(f"⚠️ Africa's Talking SMS dispatch error: {exc}")

    # 2. Twilio SMS Gateway fallback
    tw_sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    tw_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    tw_from = os.getenv("TWILIO_FROM_NUMBER", "").strip()
    if tw_sid and tw_token and tw_from:
        try:
            url = f"https://api.twilio.com/2010-04-01/Accounts/{tw_sid}/Messages.json"
            data = urllib.parse.urlencode(
                {"To": e164_phone, "From": tw_from, "Body": sms_text}
            ).encode("utf-8")
            auth_b64 = base64.b64encode(f"{tw_sid}:{tw_token}".encode("utf-8")).decode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Authorization": f"Basic {auth_b64}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            return {"sent": True, "mode": "TWILIO_SMS", "masked_phone": mask_phone(e164_phone)}
        except Exception as exc:
            print(f"⚠️ Twilio SMS dispatch error: {exc}")

    # 3. Safe fallback when SMS gateway env keys are not yet configured
    print(f"📲 [DESK OTP FALLBACK] {station} {desk_label} -> {e164_phone} | CODE: {otp_code}")
    return {
        "sent": True,
        "mode": "GATEWAY_PENDING_FALLBACK",
        "masked_phone": mask_phone(e164_phone),
        "fallback_code": otp_code if os.getenv("SMS_DEBUG_SHOW_CODE", "true").lower() == "true" else None,
    }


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


def _json_load_dict(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _json_load_list(raw: Optional[str]) -> List[Any]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else []
    except Exception:
        return []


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
            phone_val = str(
                getattr(r, "phone", getattr(r, "contact", getattr(r, "tel", ""))) or ""
            ).strip()
            candidates.append(
                {
                    "fnum": fnum_val,
                    "rank": str(getattr(r, "rank", "") or "").strip().upper(),
                    "name": name_val,
                    "phone": phone_val,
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
    phone: Optional[str] = None,
) -> Dict[str, Any]:
    clean_fnum = normalize_co_fnum(fnum)
    clean_rank = str(rank or "").strip().upper()
    clean_name = str(name or "").strip().upper()
    clean_phone = str(phone or "").strip()

    for cand in get_station_nominal_candidates(db, station):
        if clean_fnum and cand["fnum"] == clean_fnum:
            return {
                "fnum": cand["fnum"],
                "rank": clean_rank or cand["rank"] or "PC",
                "name": clean_name or cand["name"],
                "phone": clean_phone or cand.get("phone", ""),
                "position": cand["position"],
                "from_nominal_roll": True,
            }

    return {
        "fnum": clean_fnum,
        "rank": clean_rank or "PC",
        "name": clean_name,
        "phone": clean_phone,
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
        phone = str(item.get("phone") or "").strip()
        if not responsibility or (not fnum and not name):
            continue

        resolved = lookup_nominal_officer(db, station, fnum, rank, name, phone)
        normalized.append(
            {
                "responsibility": responsibility,
                "fnum": resolved.get("fnum") or fnum,
                "rank": resolved.get("rank") or rank,
                "name": resolved.get("name") or name,
                "phone": resolved.get("phone") or phone,
            }
        )

    return normalized


# ====================================================================
# NEONDB DESK SESSION & SHIFT STATE HELPERS
# ====================================================================
def _prune_expired_db_sessions(
    db: Session, station: str, now_dt: datetime
) -> List[models.ChargeOfficeDeskSession]:
    clean_stn = str(station or "HQ").strip().upper()
    rows = (
        db.query(models.ChargeOfficeDeskSession)
        .filter(
            func.upper(models.ChargeOfficeDeskSession.station) == clean_stn,
            models.ChargeOfficeDeskSession.active == True,
        )
        .all()
    )
    active: List[models.ChargeOfficeDeskSession] = []
    dirty = False
    for row in rows:
        if row.shift_expires_at and now_dt >= row.shift_expires_at:
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "12_HOUR_SHIFT_COMPLETED"
            dirty = True
            continue
        if (
            not row.is_verified
            and row.otp_expires_at
            and now_dt > (row.otp_expires_at + timedelta(minutes=10))
        ):
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "DESK_GATE_TIMEOUT"
            dirty = True
            continue
        active.append(row)

    if dirty:
        db.commit()
    return active


def _serialize_desk_session(row: models.ChargeOfficeDeskSession) -> Dict[str, Any]:
    desk_officer = {
        "fnum": row.desk_officer_fnum or "",
        "rank": row.desk_officer_rank or "PC",
        "name": row.desk_officer_name or "",
        "phone": row.desk_officer_phone or "",
        "masked_phone": mask_phone(row.desk_officer_phone),
    }
    sig_parts = [p for p in [desk_officer["rank"], desk_officer["fnum"], desk_officer["name"]] if p]
    signature = (
        f"{row.account_fnum} • {row.desk_label} [{' '.join(sig_parts)}]"
        if sig_parts
        else f"{row.account_fnum} • {row.desk_label}"
    )

    return {
        "jti": row.jti,
        "slot": row.desk_number,
        "desk_number": row.desk_number,
        "desk_label": row.desk_label,
        "account_fnum": row.account_fnum,
        "station": row.station,
        "region": row.region,
        "desk_officer": desk_officer,
        "officer_signature": signature,
        "oc_station": _json_load_dict(row.oc_station_json),
        "duty_officer": _json_load_dict(row.duty_officer_json),
        "sd_constable": _json_load_dict(row.sd_constable_json),
        "additional_personnel": _json_load_list(row.additional_personnel_json),
        "is_desk_verified": bool(row.is_verified),
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
        "shift_started_at": row.shift_started_at.isoformat() if row.shift_started_at else "",
        "shift_expires_at": row.shift_expires_at.isoformat() if row.shift_expires_at else "",
    }


def _get_or_init_shift_state(db: Session, user: Any) -> models.ChargeOfficeShiftState:
    s_key = get_charge_office_station_key(user)
    state = (
        db.query(models.ChargeOfficeShiftState)
        .filter(models.ChargeOfficeShiftState.station_key == s_key)
        .first()
    )
    if not state:
        state = models.ChargeOfficeShiftState(
            station_key=s_key,
            station=str(user.station or "HQ").strip().upper(),
            region=str(user.region or "KMP HEADQUARTERS").strip().upper(),
            duty_officer_json="{}",
            sd_constable_json="{}",
            additional_personnel_json="[]",
            desk_officers_json="{}",
            updated_at=get_eat_now_naive(),
        )
        db.add(state)
        db.commit()
        db.refresh(state)
    return state


def build_station_desks_board(
    db: Session, station: str, current_jti: Optional[str] = None
) -> List[Dict[str, Any]]:
    now_dt = get_eat_now_naive()
    active_rows = _prune_expired_db_sessions(db, station, now_dt)

    # Prefer verified rows when mapping each desk slot
    by_desk: Dict[int, models.ChargeOfficeDeskSession] = {}
    for r in active_rows:
        d_num = int(r.desk_number)
        if d_num not in by_desk or r.is_verified or (current_jti and r.jti == current_jti):
            by_desk[d_num] = r

    board: List[Dict[str, Any]] = []
    for d_num in range(1, CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS + 1):
        row = by_desk.get(d_num)
        if row and row.is_verified:
            board.append(
                {
                    "desk_number": d_num,
                    "desk_label": f"DESK {d_num}",
                    "status": "LOCKED",
                    "is_locked": True,
                    "is_mine": bool(current_jti and row.jti == current_jti),
                    "can_toggle": False,
                    "desk_officer": {
                        "fnum": row.desk_officer_fnum or "",
                        "rank": row.desk_officer_rank or "",
                        "name": row.desk_officer_name or "",
                        "masked_phone": mask_phone(row.desk_officer_phone),
                    },
                    "shift_started_at": row.shift_started_at.isoformat(),
                    "shift_expires_at": row.shift_expires_at.isoformat(),
                }
            )
        elif row and not row.is_verified and current_jti and row.jti == current_jti:
            board.append(
                {
                    "desk_number": d_num,
                    "desk_label": f"DESK {d_num}",
                    "status": "PENDING_OTP",
                    "is_locked": False,
                    "is_mine": True,
                    "can_toggle": True,
                    "desk_officer": {
                        "fnum": row.desk_officer_fnum or "",
                        "rank": row.desk_officer_rank or "",
                        "name": row.desk_officer_name or "",
                        "masked_phone": mask_phone(row.desk_officer_phone),
                    },
                }
            )
        else:
            board.append(
                {
                    "desk_number": d_num,
                    "desk_label": f"DESK {d_num}",
                    "status": "AVAILABLE",
                    "is_locked": False,
                    "is_mine": False,
                    "can_toggle": True,
                    "desk_officer": None,
                }
            )
    return board


def open_charge_office_session(db: Session, user: Any, body: Dict[str, Any]) -> Dict[str, Any]:
    now_dt = get_eat_now_naive()
    station = str(user.station or "HQ").strip().upper()
    region = str(user.region or "KMP HEADQUARTERS").strip().upper()

    with _CHARGE_OFFICE_LOCK:
        active_rows = _prune_expired_db_sessions(db, station, now_dt)
        verified_rows = [r for r in active_rows if r.is_verified]

        if len(verified_rows) >= CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS:
            return {
                "allowed": False,
                "detail": (
                    f"All {CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS} Charge Office desks at {station} "
                    f"are currently locked by active officers. Hand over or sign out a desk first."
                ),
            }

        occupied_verified_desks = {int(r.desk_number) for r in verified_rows}
        requested_desk_raw = body.get("desk_number")
        if requested_desk_raw is not None and str(requested_desk_raw).strip().isdigit():
            desk_number = int(str(requested_desk_raw).strip())
        else:
            free = [
                i for i in range(1, CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS + 1)
                if i not in occupied_verified_desks
            ]
            desk_number = free[0]

        if desk_number < 1 or desk_number > CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS:
            return {
                "allowed": False,
                "detail": f"Invalid Desk Number. Select Desk 1 to Desk {CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS}.",
            }

        if desk_number in occupied_verified_desks:
            holder = next(r for r in verified_rows if int(r.desk_number) == desk_number)
            return {
                "allowed": False,
                "detail": (
                    f"{station} DESK {desk_number} is already toggled and locked by "
                    f"{holder.desk_officer_rank} {holder.desk_officer_name} ({holder.desk_officer_fnum}) "
                    f"until {holder.shift_expires_at.strftime('%H:%M')} EAT. It cannot be toggled again until shift expiry or handover."
                ),
            }

        oc_info = resolve_station_oc_from_nominal_roll(db, station, region)
        candidates = get_station_nominal_candidates(db, station)
        shift_state = _get_or_init_shift_state(db, user)

        last_duty = _json_load_dict(shift_state.duty_officer_json)
        last_constable = _json_load_dict(shift_state.sd_constable_json)
        last_additional = _json_load_list(shift_state.additional_personnel_json)
        last_desks_map = _json_load_dict(shift_state.desk_officers_json)
        last_this_desk = last_desks_map.get(str(desk_number), {})

        # 1. Resolve Independent Desk Officer (Digital Signature Owner)
        has_explicit_desk_officer = bool(
            str(body.get("desk_officer_fnum") or "").strip()
            or str(body.get("desk_officer_name") or "").strip()
        )
        if has_explicit_desk_officer:
            desk_officer = lookup_nominal_officer(
                db,
                station,
                body.get("desk_officer_fnum"),
                body.get("desk_officer_rank"),
                body.get("desk_officer_name"),
                body.get("desk_officer_phone"),
            )
        elif last_this_desk.get("fnum") or last_this_desk.get("name"):
            desk_officer = {
                **last_this_desk,
                "phone": str(body.get("desk_officer_phone") or last_this_desk.get("phone") or "").strip(),
            }
        else:
            return {
                "allowed": False,
                "detail": f"Desk Officer F/No, Name, and Personal Phone Number are required to sign in to DESK {desk_number}.",
            }

        if not str(desk_officer.get("phone") or "").strip():
            return {
                "allowed": False,
                "detail": (
                    f"Personal Phone Number for {desk_officer.get('name') or f'DESK {desk_number} Officer'} "
                    f"is required to receive the Gateway 2 verification code."
                ),
            }

        # 2. Resolve Duty Officer
        use_last_do = _to_optional_bool(body.get("use_last_duty_officer"))
        has_explicit_do = bool(
            str(body.get("duty_officer_fnum") or "").strip()
            or str(body.get("duty_officer_name") or "").strip()
        )
        if use_last_do is True or (use_last_do is None and not has_explicit_do and last_duty.get("fnum")):
            duty_officer = {
                **last_duty,
                "phone": str(body.get("duty_officer_phone") or last_duty.get("phone") or "").strip(),
                "cadence": str(body.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper(),
                "is_last_signed": True,
            }
        else:
            resolved_do = lookup_nominal_officer(
                db,
                station,
                body.get("duty_officer_fnum"),
                body.get("duty_officer_rank"),
                body.get("duty_officer_name"),
                body.get("duty_officer_phone"),
            )
            duty_officer = {
                **resolved_do,
                "cadence": str(body.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper(),
                "is_last_signed": bool(last_duty.get("fnum") and resolved_do.get("fnum") == last_duty.get("fnum")),
            }

        # 3. Resolve SD Constable
        use_last_sdc = _to_optional_bool(body.get("use_last_sd_constable"))
        has_explicit_sdc = bool(
            str(body.get("sd_constable_fnum") or "").strip()
            or str(body.get("sd_constable_name") or "").strip()
        )
        if use_last_sdc is True or (use_last_sdc is None and not has_explicit_sdc and last_constable.get("fnum")):
            sd_constable = {
                **last_constable,
                "phone": str(body.get("sd_constable_phone") or last_constable.get("phone") or "").strip(),
                "is_last_signed": True,
            }
        else:
            resolved_sdc = lookup_nominal_officer(
                db,
                station,
                body.get("sd_constable_fnum"),
                body.get("sd_constable_rank"),
                body.get("sd_constable_name"),
                body.get("sd_constable_phone"),
            )
            sd_constable = {
                **resolved_sdc,
                "is_last_signed": bool(
                    last_constable.get("fnum") and resolved_sdc.get("fnum") == last_constable.get("fnum")
                ),
            }

        # 4. Resolve Additional Shift Personnel (Standby CID, Cells Guard, Station Guard, etc.)
        additional_personnel = normalize_additional_personnel(
            db,
            station,
            body.get("additional_personnel"),
            fallback_entries=last_additional,
        )

        assigned_tags = normalize_constable_tags(
            body.get("assigned_constable_tags"),
            fallback_constable=sd_constable,
        )

        # 5. Generate Gateway 2 SMS Verification Code immediately upon sign-in
        otp_code = generate_desk_otp()
        otp_expires_at = now_dt + timedelta(minutes=DESK_OTP_EXPIRY_MINUTES)
        session_jti = str(uuid.uuid4())
        shift_expires_at = now_dt + timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS)
        desk_label = f"DESK {desk_number}"

        sms_result = dispatch_desk_otp_sms(
            phone=desk_officer["phone"],
            station=station,
            desk_label=desk_label,
            officer_name=f"{desk_officer.get('rank', '')} {desk_officer.get('name', '')}".strip(),
            otp_code=otp_code,
        )

        db_session = models.ChargeOfficeDeskSession(
            jti=session_jti,
            account_fnum=normalize_co_fnum(user.fnum),
            station=station,
            region=region,
            desk_number=desk_number,
            desk_label=desk_label,
            desk_officer_fnum=desk_officer.get("fnum", ""),
            desk_officer_rank=desk_officer.get("rank", "PC"),
            desk_officer_name=desk_officer.get("name", ""),
            desk_officer_phone=normalize_ug_phone(desk_officer.get("phone", "")),
            oc_station_json=json.dumps(oc_info),
            duty_officer_json=json.dumps(duty_officer),
            sd_constable_json=json.dumps(sd_constable),
            additional_personnel_json=json.dumps(additional_personnel),
            otp_code=otp_code,
            otp_expires_at=otp_expires_at,
            is_verified=False,
            active=True,
            shift_started_at=now_dt,
            shift_expires_at=shift_expires_at,
            last_seen_at=now_dt,
        )
        db.add(db_session)

        # Persist shift defaults in NeonDB
        last_desks_map[str(desk_number)] = desk_officer
        shift_state.duty_officer_json = json.dumps(duty_officer)
        shift_state.sd_constable_json = json.dumps(sd_constable)
        shift_state.additional_personnel_json = json.dumps(additional_personnel)
        shift_state.desk_officers_json = json.dumps(last_desks_map)
        shift_state.updated_at = now_dt

        db.commit()
        db.refresh(db_session)

        serialized = _serialize_desk_session(db_session)
        return {
            **serialized,
            "allowed": True,
            "desk_verification_required": True,
            "is_desk_verified": False,
            "sms_dispatch": sms_result,
            "desks_board": build_station_desks_board(db, station, session_jti),
            "max_concurrent_sessions": CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
            "active_sessions_count": len(verified_rows) + 1,
            "shift_duration_hours": CHARGE_OFFICE_SHIFT_HOURS,
            "last_duty_officer": last_duty,
            "last_sd_constable": last_constable,
            "last_additional_personnel": last_additional,
            "assigned_constable_tags": assigned_tags,
            "nominal_roll_candidates": candidates,
        }


def validate_active_charge_office_session(
    db: Session, user: Any, co_jti: Optional[str]
) -> Optional[Dict[str, Any]]:
    if not co_jti:
        return None
    now_dt = get_eat_now_naive()
    _prune_expired_db_sessions(db, user.station, now_dt)

    row = (
        db.query(models.ChargeOfficeDeskSession)
        .filter(
            models.ChargeOfficeDeskSession.jti == co_jti,
            models.ChargeOfficeDeskSession.active == True,
        )
        .first()
    )
    if not row:
        return None

    row.last_seen_at = now_dt
    db.commit()
    return _serialize_desk_session(row)


def close_charge_office_session(user: Any, co_jti: Optional[str], reason: str = "LOGOUT") -> None:
    db_gen = database.get_db()
    db = next(db_gen)
    try:
        now_dt = get_eat_now_naive()
        query = db.query(models.ChargeOfficeDeskSession).filter(
            models.ChargeOfficeDeskSession.active == True,
            func.upper(models.ChargeOfficeDeskSession.station) == str(user.station or "").strip().upper(),
        )
        if co_jti:
            query = query.filter(models.ChargeOfficeDeskSession.jti == co_jti)
        for row in query.all():
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = reason
        db.commit()
    finally:
        db.close()


def get_charge_office_context_payload(
    db: Session, user: Any, current_sess: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    now_dt = get_eat_now_naive()
    station = str(user.station or "HQ").strip().upper()
    region = str(user.region or "KMP HEADQUARTERS").strip().upper()
    active_rows = _prune_expired_db_sessions(db, station, now_dt)
    oc_info = resolve_station_oc_from_nominal_roll(db, station, region)
    shift_state = _get_or_init_shift_state(db, user)

    started_raw = (current_sess or {}).get("shift_started_at")
    started_dt = now_dt
    if isinstance(started_raw, datetime):
        started_dt = started_raw
    elif isinstance(started_raw, str) and started_raw:
        try:
            started_dt = datetime.fromisoformat(started_raw)
        except Exception:
            started_dt = now_dt

    elapsed_hours = round((now_dt - started_dt).total_seconds() / 3600.0, 2)
    current_jti = (current_sess or {}).get("jti")
    last_additional = _json_load_list(shift_state.additional_personnel_json)
    active_additional = (current_sess or {}).get("additional_personnel") or last_additional

    return {
        "station": station,
        "region": region,
        "max_concurrent_sessions": CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
        "active_sessions_count": len([r for r in active_rows if r.is_verified]),
        "shift_duration_hours": CHARGE_OFFICE_SHIFT_HOURS,
        "elapsed_shift_hours": elapsed_hours,
        "shift_due_for_handover": elapsed_hours >= CHARGE_OFFICE_SHIFT_HOURS,
        "oc_station": oc_info,
        "active_session": current_sess,
        "desks_board": build_station_desks_board(db, station, current_jti),
        "additional_personnel": active_additional,
        "last_duty_officer": _json_load_dict(shift_state.duty_officer_json),
        "last_sd_constable": _json_load_dict(shift_state.sd_constable_json),
        "last_additional_personnel": last_additional,
        "nominal_roll_candidates": get_station_nominal_candidates(db, station),
    }


def apply_charge_office_handover(
    db: Session,
    user: Any,
    current_sess: Optional[Dict[str, Any]],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    now_dt = get_eat_now_naive()
    station = str(user.station or "HQ").strip().upper()
    region = str(user.region or "KMP HEADQUARTERS").strip().upper()
    oc_info = resolve_station_oc_from_nominal_roll(db, station, region)
    shift_state = _get_or_init_shift_state(db, user)

    last_duty = (current_sess or {}).get("duty_officer") or _json_load_dict(shift_state.duty_officer_json)
    last_constable = (current_sess or {}).get("sd_constable") or _json_load_dict(shift_state.sd_constable_json)
    last_additional = (
        (current_sess or {}).get("additional_personnel")
        or _json_load_list(shift_state.additional_personnel_json)
    )

    cadence = str(payload.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper()
    if payload.get("use_last_duty_officer") is True and last_duty.get("fnum"):
        next_duty = {**last_duty, "cadence": cadence}
    elif payload.get("duty_officer_fnum") or payload.get("duty_officer_name"):
        next_duty = {
            **lookup_nominal_officer(
                db,
                station,
                payload.get("duty_officer_fnum"),
                payload.get("duty_officer_rank"),
                payload.get("duty_officer_name"),
                payload.get("duty_officer_phone"),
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
            station,
            payload.get("sd_constable_fnum"),
            payload.get("sd_constable_rank"),
            payload.get("sd_constable_name"),
            payload.get("sd_constable_phone"),
        )
    else:
        next_constable = {**last_constable}

    next_additional = normalize_additional_personnel(
        db,
        station,
        payload.get("additional_personnel"),
        fallback_entries=last_additional,
    )

    next_tags = normalize_constable_tags(
        payload.get("assigned_constable_tags"),
        fallback_constable=next_constable,
    )

    # Release the current desk lock upon formal shift handover so incoming officer can toggle it
    current_jti = (current_sess or {}).get("jti")
    if current_jti:
        row = (
            db.query(models.ChargeOfficeDeskSession)
            .filter(models.ChargeOfficeDeskSession.jti == current_jti)
            .first()
        )
        if row:
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = str(payload.get("reason") or "SHIFT_HANDOVER")

    shift_state.duty_officer_json = json.dumps(next_duty)
    shift_state.sd_constable_json = json.dumps(next_constable)
    shift_state.additional_personnel_json = json.dumps(next_additional)
    shift_state.updated_at = now_dt
    db.commit()

    return {
        "desk_released": True,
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
    all_active = (
        db.query(models.ChargeOfficeDeskSession)
        .filter(
            models.ChargeOfficeDeskSession.active == True,
            models.ChargeOfficeDeskSession.is_verified == True,
        )
        .all()
    )

    grouped: Dict[str, List[models.ChargeOfficeDeskSession]] = {}
    dirty = False
    for row in all_active:
        if row.shift_expires_at and now_dt >= row.shift_expires_at:
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "12_HOUR_SHIFT_COMPLETED"
            dirty = True
            continue
        grouped.setdefault(row.station, []).append(row)

    if dirty:
        db.commit()

    summaries: List[Dict[str, Any]] = []
    for stn, rows in grouped.items():
        sorted_desks = sorted(rows, key=lambda r: int(r.desk_number))
        latest = sorted_desks[-1]
        oc_info = resolve_station_oc_from_nominal_roll(db, stn, latest.region)
        summaries.append(
            {
                "account_fnum": latest.account_fnum,
                "station": stn,
                "region": latest.region,
                "active_sessions_count": len(sorted_desks),
                "max_concurrent_sessions": CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
                "oc_station": oc_info,
                "duty_officer": _json_load_dict(latest.duty_officer_json),
                "sd_constable": _json_load_dict(latest.sd_constable_json),
                "additional_personnel": _json_load_list(latest.additional_personnel_json),
                "desks": [_serialize_desk_session(r) for r in sorted_desks],
                "shift_started_at": latest.shift_started_at.isoformat() if latest.shift_started_at else "",
            }
        )

    return sorted(summaries, key=lambda item: (item["region"], item["station"]))


# ====================================================================
# GATEWAY 1 & GATEWAY 2 ENDPOINTS (DESK TOGGLE + PERSONAL PHONE CODE)
# ====================================================================
class DeskToggleRequest(BaseModel):
    desk_number: int


class DeskVerifyCodeRequest(BaseModel):
    desk_number: int
    code: str


@router.get("/desks/status")
def get_station_desks_status(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Desk gate applies only to Charge Office accounts.")
    sess = getattr(current_user, "_charge_office_session", None)
    return {
        "station": current_user.station,
        "region": current_user.region,
        "active_session": sess,
        "desks_board": build_station_desks_board(db, current_user.station, (sess or {}).get("jti")),
    }


@router.post("/desks/select-and-send-code")
def select_desk_and_send_code(
    payload: DeskToggleRequest,
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Desk gate applies only to Charge Office accounts.")

    sess = getattr(current_user, "_charge_office_session", None)
    if not sess:
        raise HTTPException(status_code=401, detail="Charge Office session not found. Please sign in again.")

    if payload.desk_number < 1 or payload.desk_number > CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid Desk number. Choose Desk 1 to Desk {CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS}.",
        )

    now_dt = get_eat_now_naive()
    station = str(current_user.station or "HQ").strip().upper()
    active_rows = _prune_expired_db_sessions(db, station, now_dt)

    # Hard lock check: once toggled & verified, a desk cannot be toggled again until shift expiry/handover
    locked_row = next(
        (r for r in active_rows if int(r.desk_number) == int(payload.desk_number) and r.is_verified),
        None,
    )
    if locked_row and locked_row.jti != sess["jti"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{station} DESK {payload.desk_number} is already toggled and locked by "
                f"{locked_row.desk_officer_rank} {locked_row.desk_officer_name} ({locked_row.desk_officer_fnum}). "
                f"It cannot be toggled again until shift expiry or handover."
            ),
        )

    my_row = (
        db.query(models.ChargeOfficeDeskSession)
        .filter(models.ChargeOfficeDeskSession.jti == sess["jti"])
        .first()
    )
    if not my_row:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")

    if my_row.is_verified:
        return {
            "status": "already_verified",
            "active_session": _serialize_desk_session(my_row),
            "desks_board": build_station_desks_board(db, station, my_row.jti),
        }

    my_row.desk_number = int(payload.desk_number)
    my_row.desk_label = f"DESK {int(payload.desk_number)}"
    otp_code = generate_desk_otp()
    my_row.otp_code = otp_code
    my_row.otp_expires_at = now_dt + timedelta(minutes=DESK_OTP_EXPIRY_MINUTES)
    db.commit()
    db.refresh(my_row)

    sms_result = dispatch_desk_otp_sms(
        phone=my_row.desk_officer_phone or "",
        station=station,
        desk_label=my_row.desk_label,
        officer_name=f"{my_row.desk_officer_rank or ''} {my_row.desk_officer_name or ''}".strip(),
        otp_code=otp_code,
    )

    return {
        "status": "code_sent",
        "desk_number": my_row.desk_number,
        "desk_label": my_row.desk_label,
        "sms_dispatch": sms_result,
        "active_session": _serialize_desk_session(my_row),
        "desks_board": build_station_desks_board(db, station, my_row.jti),
    }


@router.post("/desks/verify-code")
def verify_desk_personal_code(
    payload: DeskVerifyCodeRequest,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Desk verification applies only to Charge Office accounts.")

    sess = getattr(current_user, "_charge_office_session", None)
    if not sess:
        raise HTTPException(status_code=401, detail="Charge Office session not found. Please sign in again.")

    now_dt = get_eat_now_naive()
    station = str(current_user.station or "HQ").strip().upper()

    with _CHARGE_OFFICE_LOCK:
        active_rows = _prune_expired_db_sessions(db, station, now_dt)

        other_locked = next(
            (
                r for r in active_rows
                if int(r.desk_number) == int(payload.desk_number)
                and r.is_verified
                and r.jti != sess["jti"]
            ),
            None,
        )
        if other_locked:
            raise HTTPException(
                status_code=409,
                detail=f"{station} DESK {payload.desk_number} was already locked by {other_locked.desk_officer_name}.",
            )

        my_row = (
            db.query(models.ChargeOfficeDeskSession)
            .filter(models.ChargeOfficeDeskSession.jti == sess["jti"])
            .first()
        )
        if not my_row:
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")

        if int(my_row.desk_number) != int(payload.desk_number):
            raise HTTPException(
                status_code=400, detail="Desk number mismatch. Please toggle your assigned desk first."
            )

        if not my_row.otp_expires_at or now_dt > my_row.otp_expires_at:
            raise HTTPException(
                status_code=400, detail="Verification code expired. Toggle your desk again to receive a fresh code."
            )

        if str(payload.code or "").strip() != str(my_row.otp_code or "").strip():
            raise HTTPException(
                status_code=401, detail="Invalid verification code. Check the SMS sent to your personal phone."
            )

        my_row.is_verified = True
        my_row.verified_at = now_dt
        my_row.otp_code = None  # One-time use
        db.commit()
        db.refresh(my_row)

    serialized = _serialize_desk_session(my_row)
    _log_activity(
        logs_db=logs_db,
        fnum=my_row.account_fnum,
        action="CHARGE_OFFICE_DESK_LOCKED",
        module="USER_AUTHENTICATION",
        details=(
            f"Verified & Locked {station} {my_row.desk_label} via personal phone ({mask_phone(my_row.desk_officer_phone)}) | "
            f"Digital Signature Active: {serialized['officer_signature']} | "
            f"Locked until {my_row.shift_expires_at.strftime('%Y-%m-%d %H:%M')} EAT."
        ),
    )

    return {
        "status": "verified",
        "message": f"{my_row.desk_label} verified and locked to {my_row.desk_officer_rank} {my_row.desk_officer_name}.",
        "active_session": serialized,
        "desks_board": build_station_desks_board(db, station, my_row.jti),
    }


# ====================================================================
# STATION DIARY HANDOVER LEDGER ENDPOINTS
# ====================================================================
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
    ChargeOfficeHandovers and Crime_Reports for the station (e.g. 01/11/12/2026).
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
    current_sess = getattr(current_user, "_charge_office_session", None)
    if current_sess and current_sess.get("officer_signature"):
        created_account = str(current_sess["officer_signature"]).strip()[:120]
    else:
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
            fnum=normalize_co_fnum(current_user.fnum or "CHARGE_OFFICE"),
            action="CHARGE_OFFICE_HANDOVER",
            module="CHARGE_OFFICE_HANDOVER",
            details=(
                f"[{final_station} / {final_region}] Recorded {entry_type} "
                f"(SD Ref: {clean_sd_ref}) | Signed by: {created_account}."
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

    stations = get_all_active_charge_office_stations(db)
    return {
        "total_active_stations": len(stations),
        "stations": stations,
    }
