import base64
import hashlib
import io
import json
import os
import re
import secrets
import threading
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pytz
import pyzipper
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import database, models

CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS = 5
CHARGE_OFFICE_SHIFT_HOURS = 12
DESK_OTP_EXPIRY_MINUTES = 15
CHARGE_OFFICE_IDLE_RELEASE_MINUTES = 35


_CHARGE_OFFICE_LOCK = threading.RLock()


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
    if digits.startswith("2560") and len(digits) == 13:
        return f"+256{digits[4:]}"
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

    # 1. Africa's Talking SMS Gateway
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

    # 3. Fallback when SMS gateway env keys are not yet configured (OOB-safe: never return code in API payload)
    print(f"📲 [DESK OTP FALLBACK] {station} {desk_label} -> {e164_phone} | CODE: {otp_code}")
    debug_allowed = os.getenv("SMS_DEBUG_SHOW_CODE", "false").lower() == "true"
    return {
        "sent": True,
        "mode": "GATEWAY_PENDING_FALLBACK",
        "masked_phone": mask_phone(e164_phone),
        "debug_logged": debug_allowed,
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


DICTIONARY_MAJOR_STATIONS = {
    "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA",
    "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA",
    "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI",
    "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE",
    "NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE",
}


POST_OR_SUB_STATION_MARKERS = (
    "POST",
    "OUTPOST",
    "POLICE POST",
    "SUB-STATION",
    "SUB STATION",
)


def is_major_station(station: Optional[str]) -> bool:
    stn = str(station or "").strip().upper()
    if not stn:
        return False
    if any(marker in stn for marker in POST_OR_SUB_STATION_MARKERS):
        return False
    if stn in DICTIONARY_MAJOR_STATIONS:
        return True
    return any(stn == m or stn.startswith(f"{m} ") for m in DICTIONARY_MAJOR_STATIONS)


def get_required_sd_constables_count(station: Optional[str]) -> int:
    return 2 if is_major_station(station) else 1


def validate_station_sd_constables(
    db: Session,
    station: Optional[str],
    sd_constable: Optional[Dict[str, Any]],
    additional_personnel: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    required = get_required_sd_constables_count(station)
    collected: List[Dict[str, Any]] = []
    seen = set()

    def _add(entry: Optional[Dict[str, Any]]):
        if not isinstance(entry, dict):
            return
        fnum_val = normalize_co_fnum(entry.get("fnum"))
        name_val = " ".join(str(entry.get("name") or "").strip().upper().split())
        if not fnum_val and not name_val:
            return
        key = f"{fnum_val}|{name_val}"
        if key not in seen:
            seen.add(key)
            collected.append(entry)

    _add(sd_constable)
    for person in additional_personnel or []:
        resp = str(person.get("responsibility") or person.get("role") or "").strip().upper()
        if any(k in resp for k in ("SD", "CONSTABLE", "DIARY", "DESK")):
            _add(person)

    if len(collected) < required:
        tier_label = "major station" if required >= 2 else "station / police post"
        return {
            "allowed": False,
            "required_sd_constables": required,
            "assigned_sd_constables": len(collected),
            "detail": (
                f"{station} ({tier_label}) requires at least {required} SD Constable(s) "
                f"on desk sign-in (found {len(collected)})."
            ),
        }

    return {
        "allowed": True,
        "required_sd_constables": required,
        "sd_constables": collected,
    }


def resolve_station_oc_from_nominal_roll(
    db: Session, station: Optional[str], region: Optional[str] = None
) -> Dict[str, Any]:
    clean_stn = str(station or "HQ").strip().upper()
    clean_reg = str(region or "KMP HEADQUARTERS").strip().upper()
    fallback = {
        "fnum": "",
        "rank": "",
        "name": "UNASSIGNED OC STATION",
        "position": "OC",
        "station": clean_stn,
        "region": clean_reg,
        "phone": "",
        "email": "",
        "locked": True,
    }
    NominalModel = _get_nominal_roll_model()
    if not NominalModel or not clean_stn:
        return fallback

    base_stn = (
        re.sub(
            r"\b(POLICE\s+STATION|STATION|POLICE\s+POST|POST|DIVISION|DIV|HEADQUARTERS|HQ)\b",
            "",
            clean_stn,
        ).strip()
        or clean_stn
    )

    excluded_keywords = (
        "CI",
        "CID",
        "OPERATIONS",
        "OPS",
        "TRAFFIC",
        "DEPUTY",
        "D/OC",
        "DEP OC",
    )

    def _score_station_oc(rec: Any) -> int:
        pos_raw = str(getattr(rec, "position", "") or "").strip().upper()
        if not pos_raw:
            return 0

        tokens = set(re.split(r"[^A-Z0-9]+", pos_raw))
        tokens.discard("")

        if any(ex in tokens or ex in pos_raw for ex in excluded_keywords):
            return 0

        pos_compact = re.sub(r"\s+", " ", pos_raw).strip()
        is_oc_position = (
            "OC STATION" in pos_compact
            or "OC/STATION" in pos_compact
            or "O/C STATION" in pos_compact
            or "O/C/STATION" in pos_compact
            or "OC STN" in pos_compact
            or "OC/STN" in pos_compact
            or "OC POST" in pos_compact
            or "OC/POST" in pos_compact
            or "O/C POST" in pos_compact
            or "O/C/POST" in pos_compact
            or "OC" in tokens
        )
        if not is_oc_position:
            return 0

        rec_stn = str(getattr(rec, "station", "") or "").strip().upper()
        rec_status = str(getattr(rec, "status", "") or "").strip().upper()

        score = 10
        if pos_compact in (
            "OC STATION",
            "OC/STATION",
            "O/C STATION",
            "O/C/STATION",
            "OC POST",
            "OC/POST",
            "O/C POST",
            "O/C/POST",
            "OC",
        ):
            score += 30
        elif any(
            k in pos_compact
            for k in ("OC STATION", "OC/STATION", "OC POST", "OC/POST")
        ):
            score += 20

        if rec_stn == clean_stn:
            score += 20
        elif rec_stn == base_stn:
            score += 15

        if rec_status in ("", "ACTIVE", "ON DUTY", "PRESENT"):
            score += 5

        return score

    try:
        stn_conds = [
            func.upper(NominalModel.station) == clean_stn,
            func.upper(NominalModel.station) == base_stn,
            func.upper(NominalModel.station) == f"{base_stn} POLICE STATION",
            func.upper(NominalModel.station) == f"{base_stn} STATION",
            func.upper(NominalModel.station) == f"{base_stn} POLICE POST",
            func.upper(NominalModel.station) == f"{base_stn} POST",
        ]
        if base_stn and base_stn != clean_stn:
            stn_conds.append(func.upper(NominalModel.station).ilike(f"%{base_stn}%"))

        candidates = db.query(NominalModel).filter(or_(*stn_conds)).all()

        best_rec = None
        best_score = 0
        for rec in candidates:
            s = _score_station_oc(rec)
            if s > best_score:
                best_score = s
                best_rec = rec

        if best_rec:
            rec_fnum = str(
                getattr(best_rec, "f_num", getattr(best_rec, "fnum", "")) or ""
            ).strip().upper()
            phone_val = str(
                getattr(
                    best_rec,
                    "phone",
                    getattr(best_rec, "contact", getattr(best_rec, "tel", "")),
                )
                or ""
            ).strip()
            email_val = str(getattr(best_rec, "email", "") or "").strip()

            if (not phone_val or not email_val) and rec_fnum and hasattr(models, "Users"):
                user_row = (
                    db.query(models.Users)
                    .filter(func.upper(models.Users.fnum) == rec_fnum)
                    .first()
                )
                if user_row:
                    if not phone_val:
                        phone_val = str(
                            getattr(user_row, "phone", getattr(user_row, "contact", "")) or ""
                        ).strip()
                    if not email_val:
                        email_val = str(getattr(user_row, "email", "") or "").strip()

            return {
                "fnum": rec_fnum,
                "rank": str(getattr(best_rec, "rank", "") or "").strip().upper(),
                "name": str(getattr(best_rec, "name", "") or "").strip().upper(),
                "position": str(getattr(best_rec, "position", "") or "").strip().upper(),
                "station": str(getattr(best_rec, "station", clean_stn) or clean_stn).strip().upper(),
                "region": str(getattr(best_rec, "region", clean_reg) or clean_reg).strip().upper(),
                "phone": phone_val,
                "email": email_val,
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

    base_stn = (
        re.sub(
            r"\b(POLICE\s+STATION|STATION|POLICE\s+POST|POST|DIVISION|DIV|HEADQUARTERS|HQ)\b",
            "",
            clean_stn,
        ).strip()
        or clean_stn
    )
    try:
        stn_conds = [
            func.upper(NominalModel.station) == clean_stn,
            func.upper(NominalModel.station) == base_stn,
            func.upper(NominalModel.station) == f"{base_stn} POLICE STATION",
            func.upper(NominalModel.station) == f"{base_stn} STATION",
            func.upper(NominalModel.station) == f"{base_stn} POLICE POST",
            func.upper(NominalModel.station) == f"{base_stn} POST",
        ]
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
            email_val = str(getattr(r, "email", "") or "").strip()
            candidates.append(
                {
                    "fnum": fnum_val,
                    "rank": str(getattr(r, "rank", "") or "").strip().upper(),
                    "name": name_val,
                    "phone": phone_val,
                    "email": email_val,
                    "position": str(getattr(r, "position", "") or "").strip().upper(),
                }
            )
        return candidates
    except Exception as exc:
        print(f"⚠️ Nominal Roll candidate lookup warning for [{clean_stn}]: {exc}")
        return []


KNOWN_UPF_RANKS = {
    "IGP", "DIGP", "AIGP", "SCP", "CP", "ACP", "SSP", "SP", "SASP", "ASP",
    "IP", "AIP", "HCM", "HC", "S/SGT", "SSGT", "SGT", "CPL", "L/CPL", "LCPL",
    "PC", "PPC", "SPC",
    "D/ASP", "D/IP", "D/AIP", "D/SGT", "D/CPL", "D/PC",
}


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
    clean_name = " ".join(str(name or "").strip().upper().split())
    clean_phone = str(phone or "").strip()

    if clean_name:
        parts = clean_name.split(" ", 1)
        if parts[0] in KNOWN_UPF_RANKS and len(parts) > 1:
            if not clean_rank:
                clean_rank = parts[0]
            clean_name = parts[1].strip()

    for cand in get_station_nominal_candidates(db, station):
        if clean_fnum and cand["fnum"] == clean_fnum:
            return {
                "fnum": cand["fnum"],
                "rank": clean_rank or cand["rank"] or "",
                "name": clean_name or cand["name"],
                "phone": clean_phone or cand.get("phone", ""),
                "email": cand.get("email", ""),
                "position": cand["position"],
                "from_nominal_roll": True,
            }

    return {
        "fnum": clean_fnum,
        "rank": clean_rank,
        "name": clean_name,
        "phone": clean_phone,
        "email": "",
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
        if (
            not row.is_verified
            and not row.otp_expires_at
            and row.last_seen_at
            and now_dt >= (row.last_seen_at + timedelta(minutes=CHARGE_OFFICE_IDLE_RELEASE_MINUTES))
        ):
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "DESK_GATE_TIMEOUT"
            dirty = True
            continue
        if (
            row.is_verified
            and row.last_seen_at
            and now_dt >= (row.last_seen_at + timedelta(minutes=CHARGE_OFFICE_IDLE_RELEASE_MINUTES))
        ):
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "SESSION_INACTIVITY_TIMEOUT"
            dirty = True
            continue
        active.append(row)

    if dirty:
        db.commit()
    return active


RECLAIMABLE_TIMEOUT_REASONS = ("SESSION_INACTIVITY_TIMEOUT",)


def _find_reclaimable_locked_desks(
    db: Session, station: str, now_dt: datetime
) -> Dict[int, models.ChargeOfficeDeskSession]:
    clean_stn = str(station or "HQ").strip().upper()
    active_rows = _prune_expired_db_sessions(db, clean_stn, now_dt)
    locked_by_desk: Dict[int, models.ChargeOfficeDeskSession] = {}

    for row in active_rows:
        if row.is_verified and (not row.shift_expires_at or now_dt < row.shift_expires_at):
            locked_by_desk[int(row.desk_number)] = row

    timed_out_rows = (
        db.query(models.ChargeOfficeDeskSession)
        .filter(
            func.upper(models.ChargeOfficeDeskSession.station) == clean_stn,
            models.ChargeOfficeDeskSession.active == False,
            models.ChargeOfficeDeskSession.is_verified == True,
            models.ChargeOfficeDeskSession.ended_reason.in_(RECLAIMABLE_TIMEOUT_REASONS),
            models.ChargeOfficeDeskSession.shift_expires_at > now_dt,
        )
        .order_by(models.ChargeOfficeDeskSession.id.desc())
        .all()
    )
    for row in timed_out_rows:
        d_num = int(row.desk_number)
        if d_num not in locked_by_desk:
            locked_by_desk[d_num] = row

    return locked_by_desk


def _serialize_desk_session(row: models.ChargeOfficeDeskSession) -> Dict[str, Any]:

    desk_officer = {
        "fnum": row.desk_officer_fnum or "",
        "rank": row.desk_officer_rank or "",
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

    now_dt = get_eat_now_naive()
    otp_remaining_sec = 0
    if not row.is_verified and row.otp_expires_at:
        otp_remaining_sec = max(0, int((row.otp_expires_at - now_dt).total_seconds()))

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
        "otp_expires_at": row.otp_expires_at.isoformat() if row.otp_expires_at else None,
        "otp_expires_in_seconds": otp_remaining_sec,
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
    locked_by_desk = _find_reclaimable_locked_desks(db, station, now_dt)

    by_desk: Dict[int, models.ChargeOfficeDeskSession] = dict(locked_by_desk)
    for r in active_rows:

        d_num = int(r.desk_number)
        existing = by_desk.get(d_num)
        if existing is None:
            by_desk[d_num] = r
        elif not existing.is_verified and (r.is_verified or (current_jti and r.jti == current_jti)):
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
        locked_by_desk = _find_reclaimable_locked_desks(db, station, now_dt)
        verified_rows = list(locked_by_desk.values())
        incoming_fnum = normalize_co_fnum(body.get("desk_officer_fnum"))

        occupied_verified_desks = set(locked_by_desk.keys())
        requested_desk_raw = body.get("desk_number")
        if requested_desk_raw is not None and str(requested_desk_raw).strip().isdigit():
            desk_number = int(str(requested_desk_raw).strip())
        else:
            own_row = next(
                (r for r in verified_rows if incoming_fnum and normalize_co_fnum(r.desk_officer_fnum) == incoming_fnum),
                None,
            )
            if own_row:
                desk_number = int(own_row.desk_number)
            else:
                free = [
                    i for i in range(1, CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS + 1)
                    if i not in occupied_verified_desks
                ]
                desk_number = free[0] if free else 1

        if desk_number < 1 or desk_number > CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS:
            return {
                "allowed": False,
                "detail": f"Invalid Desk Number. Select Desk 1 to Desk {CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS}.",
            }

        reclaim_holder = None
        if desk_number in occupied_verified_desks:
            holder = locked_by_desk[desk_number]
            holder_fnum = normalize_co_fnum(holder.desk_officer_fnum)
            if incoming_fnum and incoming_fnum != holder_fnum:
                return {
                    "allowed": False,
                    "detail": (
                        f"{station} DESK {desk_number} is already toggled and locked by "
                        f"{holder.desk_officer_rank} {holder.desk_officer_name} ({holder.desk_officer_fnum}) "
                        f"until {holder.shift_expires_at.strftime('%H:%M')} EAT. It cannot be toggled again until shift expiry or handover."
                    ),
                }
            reclaim_holder = holder

        if not reclaim_holder and len(verified_rows) >= CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS:
            return {
                "allowed": False,
                "detail": (
                    f"All {CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS} Charge Office desks at {station} "
                    f"are currently locked by active officers. Hand over or sign out a desk first."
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

        if reclaim_holder:
            holder_duty = _json_load_dict(reclaim_holder.duty_officer_json)
            holder_sdc = _json_load_dict(reclaim_holder.sd_constable_json)
            holder_add = _json_load_list(reclaim_holder.additional_personnel_json)
            if holder_duty:
                last_duty = holder_duty
            if holder_sdc:
                last_constable = holder_sdc
            if holder_add:
                last_additional = holder_add
            if reclaim_holder.desk_officer_fnum or reclaim_holder.desk_officer_name:
                last_this_desk = {
                    "fnum": reclaim_holder.desk_officer_fnum or "",
                    "rank": reclaim_holder.desk_officer_rank or "",
                    "name": reclaim_holder.desk_officer_name or "",
                    "phone": reclaim_holder.desk_officer_phone or "",
                    "email": last_this_desk.get("email", ""),
                }

        # 1. Resolve Duty Officer (Supervisor — Primary OTP Recipient)


        # 1. Resolve Duty Officer (Supervisor — Primary OTP Recipient)
        use_last_do = _to_optional_bool(body.get("use_last_duty_officer"))
        has_explicit_do = bool(
            str(body.get("duty_officer_fnum") or "").strip()
            or str(body.get("duty_officer_name") or "").strip()
        )
        if use_last_do is True or (use_last_do is None and not has_explicit_do and last_duty.get("fnum")):
            duty_officer = {
                **last_duty,
                "phone": str(body.get("duty_officer_phone") or last_duty.get("phone") or "").strip(),
                "email": str(body.get("duty_officer_email") or last_duty.get("email") or "").strip(),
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
                "email": str(body.get("duty_officer_email") or resolved_do.get("email") or "").strip(),
                "cadence": str(body.get("duty_cadence") or last_duty.get("cadence") or "DAILY").upper(),
                "is_last_signed": bool(last_duty.get("fnum") and resolved_do.get("fnum") == last_duty.get("fnum")),
            }

        # 2. Resolve Independent Desk Officer (Orderly Sergeant / Digital Signature Owner)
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
            if body.get("desk_officer_email"):
                desk_officer["email"] = str(body.get("desk_officer_email")).strip()
        elif last_this_desk.get("fnum") or last_this_desk.get("name"):
            desk_officer = {
                **last_this_desk,
                "phone": str(body.get("desk_officer_phone") or last_this_desk.get("phone") or "").strip(),
                "email": str(body.get("desk_officer_email") or last_this_desk.get("email") or "").strip(),
            }
        else:
            return {
                "allowed": False,
                "detail": f"Desk Officer F/No, Name, and Personal Phone Number are required to sign in to DESK {desk_number}.",
            }

        has_any_otp_contact = any(
            str(val or "").strip()
            for val in (
                duty_officer.get("email"),
                duty_officer.get("phone"),
                desk_officer.get("email"),
                desk_officer.get("phone"),
            )
        )
        if not has_any_otp_contact:
            return {
                "allowed": False,
                "detail": (
                    "Duty Officer Email/Phone (or Orderly Sergeant Email/Phone) "
                    "is required to receive the Gateway 2 verification code."
                ),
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

        # 4. Resolve Additional Shift Personnel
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

        sd_constable_check = validate_station_sd_constables(
            db=db,
            station=station,
            sd_constable=sd_constable,
            additional_personnel=additional_personnel,
        )
        if not sd_constable_check.get("allowed") and not reclaim_holder:
            return sd_constable_check


        sd_constables_list = sd_constable_check.get("sd_constables", [])
        required_sd_constables = sd_constable_check.get("required_sd_constables", 1)

        # 5. Open pending desk session (OTP is generated only when the officer toggles a desk)
        session_jti = str(uuid.uuid4())
        shift_expires_at = now_dt + timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS)
        desk_label = f"DESK {desk_number}"

        primary_otp_phone = str(duty_officer.get("phone") or desk_officer.get("phone") or "").strip()
        sms_result = {
            "sent": False,
            "mode": "AWAITING_DESK_SELECTION",
            "masked_phone": mask_phone(primary_otp_phone),
        }

        sd2 = sd_constables_list[1] if len(sd_constables_list) > 1 else {}

        db_session = models.ChargeOfficeDeskSession(
            jti=session_jti,
            account_fnum=normalize_co_fnum(user.fnum),
            station=station,
            region=region,
            desk_number=desk_number,
            desk_label=desk_label,
            desk_officer_fnum=desk_officer.get("fnum", ""),
            desk_officer_rank=desk_officer.get("rank", ""),
            desk_officer_name=desk_officer.get("name", ""),
            desk_officer_phone=normalize_ug_phone(desk_officer.get("phone", "")),
            oc_fnum=oc_info.get("fnum", ""),
            oc_rank=oc_info.get("rank", ""),
            oc_name=oc_info.get("name", ""),
            duty_officer_fnum=duty_officer.get("fnum", ""),
            duty_officer_rank=duty_officer.get("rank", ""),
            duty_officer_name=duty_officer.get("name", ""),
            duty_cadence=duty_officer.get("cadence", ""),
            sd_constable_1_fnum=sd_constable.get("fnum", ""),
            sd_constable_1_rank=sd_constable.get("rank", ""),
            sd_constable_1_name=sd_constable.get("name", ""),
            sd_constable_2_fnum=sd2.get("fnum", ""),
            sd_constable_2_rank=sd2.get("rank", ""),
            sd_constable_2_name=sd2.get("name", ""),
            oc_station_json=json.dumps(oc_info),
            duty_officer_json=json.dumps(duty_officer),
            sd_constable_json=json.dumps(sd_constable),
            additional_personnel_json=json.dumps(additional_personnel),
            otp_code=None,
            otp_expires_at=None,
            is_verified=False,
            active=True,
            shift_started_at=now_dt,
            shift_expires_at=shift_expires_at,
            last_seen_at=now_dt,
        )
        db.add(db_session)

        last_desks_map[str(desk_number)] = desk_officer
        shift_state.oc_fnum = oc_info.get("fnum", "")
        shift_state.oc_rank = oc_info.get("rank", "")
        shift_state.oc_name = oc_info.get("name", "")
        shift_state.duty_officer_fnum = duty_officer.get("fnum", "")
        shift_state.duty_officer_rank = duty_officer.get("rank", "")
        shift_state.duty_officer_name = duty_officer.get("name", "")
        shift_state.duty_cadence = duty_officer.get("cadence", "")
        shift_state.orderly_sgt_fnum = desk_officer.get("fnum", "")
        shift_state.orderly_sgt_rank = desk_officer.get("rank", "")
        shift_state.orderly_sgt_name = desk_officer.get("name", "")
        shift_state.sd_constable_1_fnum = sd_constable.get("fnum", "")
        shift_state.sd_constable_1_rank = sd_constable.get("rank", "")
        shift_state.sd_constable_1_name = sd_constable.get("name", "")
        shift_state.sd_constable_2_fnum = sd2.get("fnum", "")
        shift_state.sd_constable_2_rank = sd2.get("rank", "")
        shift_state.sd_constable_2_name = sd2.get("name", "")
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
            "oc_contact": oc_info.get("phone") or "",
            "oc_email": oc_info.get("email") or "",
            "required_sd_constables": required_sd_constables,
            "sd_constables": sd_constables_list,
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
        try:
            db_gen.close()
        except Exception:
            pass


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

    last_constable = _json_load_dict(shift_state.sd_constable_json)
    active_constable = (current_sess or {}).get("sd_constable") or last_constable
    sd_constable_check = validate_station_sd_constables(
        db=db,
        station=station,
        sd_constable=active_constable,
        additional_personnel=active_additional,
    )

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
        "oc_contact": oc_info.get("phone") or "",
        "oc_email": oc_info.get("email") or "",
        "required_sd_constables": get_required_sd_constables_count(station),
        "sd_constables": sd_constable_check.get("sd_constables", []),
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
        next_duty = {
            **last_duty,
            "email": str(payload.get("duty_officer_email") or last_duty.get("email") or "").strip(),
            "cadence": cadence,
        }
    elif payload.get("duty_officer_fnum") or payload.get("duty_officer_name"):
        resolved_next_do = lookup_nominal_officer(
            db,
            station,
            payload.get("duty_officer_fnum"),
            payload.get("duty_officer_rank"),
            payload.get("duty_officer_name"),
            payload.get("duty_officer_phone"),
        )
        next_duty = {
            **resolved_next_do,
            "email": str(payload.get("duty_officer_email") or resolved_next_do.get("email") or "").strip(),
            "cadence": cadence,
        }
    else:
        next_duty = {
            **last_duty,
            "email": str(payload.get("duty_officer_email") or last_duty.get("email") or "").strip(),
            "cadence": cadence,
        }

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

    sd_constable_check = validate_station_sd_constables(
        db=db,
        station=station,
        sd_constable=next_constable,
        additional_personnel=next_additional,
    )
    if not sd_constable_check.get("allowed"):
        return sd_constable_check

    next_sd_constables = sd_constable_check.get("sd_constables", [])
    required_sd_constables = sd_constable_check.get("required_sd_constables", 1)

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

    next_sd2 = next_sd_constables[1] if len(next_sd_constables) > 1 else {}
    shift_state.oc_fnum = oc_info.get("fnum", "")
    shift_state.oc_rank = oc_info.get("rank", "")
    shift_state.oc_name = oc_info.get("name", "")
    shift_state.duty_officer_fnum = next_duty.get("fnum", "")
    shift_state.duty_officer_rank = next_duty.get("rank", "")
    shift_state.duty_officer_name = next_duty.get("name", "")
    shift_state.duty_cadence = next_duty.get("cadence", "")
    shift_state.sd_constable_1_fnum = next_constable.get("fnum", "")
    shift_state.sd_constable_1_rank = next_constable.get("rank", "")
    shift_state.sd_constable_1_name = next_constable.get("name", "")
    shift_state.sd_constable_2_fnum = next_sd2.get("fnum", "")
    shift_state.sd_constable_2_rank = next_sd2.get("rank", "")
    shift_state.sd_constable_2_name = next_sd2.get("name", "")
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
        "oc_contact": oc_info.get("phone") or "",
        "oc_email": oc_info.get("email") or "",
        "duty_officer": next_duty,
        "sd_constable": next_constable,
        "sd_constables": next_sd_constables,
        "required_sd_constables": required_sd_constables,
        "additional_personnel": next_additional,
        "assigned_constable_tags": next_tags,
    }


def _can_see_global_desks(user: Any) -> bool:
    if not user:
        return True
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or "KMP COMMANDER" in pos
        or "DEPUTY KMP COMMANDER" in pos
        or "KMP ADMIN" in pos
    )


def _can_see_regional_desks(user: Any) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in ["RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN"]
        or "RPC" in pos
        or "REGIONAL COMMANDER" in pos
    )


def get_all_active_charge_office_stations(
    db: Session, current_user: Any = None
) -> List[Dict[str, Any]]:
    now_dt = get_eat_now_naive()
    query = db.query(models.ChargeOfficeDeskSession).filter(
        models.ChargeOfficeDeskSession.active == True,
        models.ChargeOfficeDeskSession.is_verified == True,
    )

    if current_user and not _can_see_global_desks(current_user):
        user_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        user_stn = str(getattr(current_user, "station", "") or "").strip().upper()
        if _can_see_regional_desks(current_user):
            query = query.filter(func.upper(models.ChargeOfficeDeskSession.region) == user_reg)
        else:
            # Station desks, DPCs, Division Admins, Station Admins, and OCs see their station/division desks
            stn_variants = _station_variants(user_stn)
            query = query.filter(func.upper(models.ChargeOfficeDeskSession.station).in_(stn_variants))

    all_active = query.all()

    grouped: Dict[str, List[models.ChargeOfficeDeskSession]] = {}
    dirty = False
    for row in all_active:
        if row.shift_expires_at and now_dt >= row.shift_expires_at:
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "12_HOUR_SHIFT_COMPLETED"
            dirty = True
            continue
        if (
            row.last_seen_at
            and now_dt >= (row.last_seen_at + timedelta(minutes=CHARGE_OFFICE_IDLE_RELEASE_MINUTES))
        ):
            row.active = False
            row.ended_at = now_dt
            row.ended_reason = "SESSION_INACTIVITY_TIMEOUT"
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
                "oc_contact": oc_info.get("phone") or "",
                "oc_email": oc_info.get("email") or "",
                "required_sd_constables": get_required_sd_constables_count(stn),
                "duty_officer": _json_load_dict(latest.duty_officer_json),
                "sd_constable": _json_load_dict(latest.sd_constable_json),
                "additional_personnel": _json_load_list(latest.additional_personnel_json),
                "desks": [_serialize_desk_session(r) for r in sorted_desks],
                "shift_started_at": latest.shift_started_at.isoformat() if latest.shift_started_at else "",
            }
        )

    return sorted(summaries, key=lambda item: (item["region"], item["station"]))

# ====================================================================
# CHARGE OFFICE SECURE ENCRYPTED EXPORT (STANDALONE + MASTER ZIP)
# ====================================================================
EXPORT_PERIOD_DAYS = {
    "DAY": 0,
    "TODAY": 0,
    "WEEK": 7,
    "7_DAYS": 7,
    "30_DAYS": 30,
    "60_DAYS": 60,
    "90_DAYS": 90,
    "120_DAYS": 120,
    "360_DAYS": 360,
    "1_YEAR": 365,
}


def _get_charge_office_handover_model():
    for name in (
        "ChargeOfficeShiftHandover",
        "ChargeOfficeHandovers",
        "ChargeOfficeHandover",
        "ChargeOfficeEntry",
        "ChargeOfficeSDEntry",
    ):
        mdl = getattr(models, name, None)
        if mdl is not None:
            return mdl
    raise RuntimeError("ChargeOfficeShiftHandover model not found in app/models.py")


def _can_see_division_or_oc_desks(user: Any) -> bool:
    if not user:
        return False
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


def _parse_any_date(val: Any) -> Optional[date]:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    raw = str(val or "").strip()
    if not raw:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            continue
    return None


def _resolve_export_date_bounds(
    period: str, start_date: Optional[str] = None, end_date: Optional[str] = None
) -> Tuple[Optional[date], Optional[date], str]:
    today = get_eat_now_naive().date()
    key = str(period or "30_DAYS").strip().upper()

    if key == "CUSTOM":
        s_dt = _parse_any_date(start_date)
        e_dt = _parse_any_date(end_date) or today
        if s_dt and e_dt and s_dt > e_dt:
            s_dt, e_dt = e_dt, s_dt
        label = f"CUSTOM ({s_dt.strftime('%d/%m/%Y') if s_dt else 'START'} to {e_dt.strftime('%d/%m/%Y')})"
        return s_dt, e_dt, label

    if key == "ALL":
        return None, None, "ALL RECORDS"

    days = EXPORT_PERIOD_DAYS.get(key, 30)
    if days == 0:
        return today, today, f"DAY ({today.strftime('%d/%m/%Y')})"

    start_bound = today - timedelta(days=days)
    return start_bound, today, f"{key} ({start_bound.strftime('%d/%m/%Y')} to {today.strftime('%d/%m/%Y')})"


def _build_export_user_metadata(
    current_user: Any,
    period_label: str,
    region_scope: str,
    station_scope: str,
    record_count: int,
) -> Dict[str, Any]:
    return {
        "system": "KMP Centralised Security Data Management System (UPF)",
        "module": "CHARGE_OFFICE_STATION_DIARY",
        "exported_at_eat": get_eat_time_str(),
        "exported_by_fnum": normalize_co_fnum(getattr(current_user, "fnum", "")),
        "exported_by_rank": str(getattr(current_user, "rank", "") or "").strip().upper(),
        "exported_by_name": str(getattr(current_user, "name", "") or "").strip().upper(),
        "exported_by_role": str(getattr(current_user, "role", "") or "").strip().upper(),
        "exported_by_position": str(getattr(current_user, "position", "") or "").strip().upper(),
        "exported_by_station": str(getattr(current_user, "station", "") or "").strip().upper(),
        "exported_by_region": str(getattr(current_user, "region", "") or "").strip().upper(),
        "filter_period": period_label,
        "filter_region": region_scope,
        "filter_station": station_scope,
        "total_records": record_count,
        "encryption": "AES-256 ZIP (Password: Exporting Officer Force Number)",
    }


def query_charge_office_handovers_for_export(
    db: Session,
    current_user: Any,
    period: str = "30_DAYS",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    region: str = "ALL REGIONS",
    station: str = "ALL STATIONS",
    search: str = "",
) -> Tuple[List[Any], Dict[str, Any]]:
    HandoverModel = _get_charge_office_handover_model()
    query = db.query(HandoverModel)

    is_global = _can_see_global_desks(current_user)
    is_regional = _can_see_regional_desks(current_user)

    clean_region = str(region or "ALL REGIONS").strip().upper()
    clean_station = str(station or "ALL STATIONS").strip().upper()

    if is_global:
        if clean_region and clean_region != "ALL REGIONS":
            query = query.filter(func.upper(HandoverModel.region) == clean_region)
        if clean_station and clean_station != "ALL STATIONS":
            query = query.filter(func.upper(HandoverModel.station).in_(_station_variants(clean_station)))
    elif is_regional:
        user_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        clean_region = user_reg or clean_region
        if user_reg:
            query = query.filter(func.upper(HandoverModel.region) == user_reg)
        if clean_station and clean_station != "ALL STATIONS":
            query = query.filter(func.upper(HandoverModel.station).in_(_station_variants(clean_station)))
    elif _can_see_division_or_oc_desks(current_user):
        user_stn = str(getattr(current_user, "station", "") or "").strip().upper()
        user_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        user_div = str(getattr(current_user, "division", "") or user_stn).strip().upper()
        clean_station = user_stn or clean_station
        clean_region = user_reg or clean_region
        query = query.filter(
            or_(
                func.upper(HandoverModel.station).in_(_station_variants(user_stn)),
                func.upper(HandoverModel.division) == user_div,
                func.upper(HandoverModel.division) == user_stn,
            )
        )
    else:
        user_stn = str(getattr(current_user, "station", "") or "").strip().upper()
        user_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        clean_station = user_stn or clean_station
        clean_region = user_reg or clean_region
        if user_stn:
            query = query.filter(func.upper(HandoverModel.station).in_(_station_variants(user_stn)))


    rows = query.order_by(HandoverModel.id.desc()).all()

    start_bound, end_bound, period_label = _resolve_export_date_bounds(period, start_date, end_date)
    if start_bound or end_bound:
        filtered_by_date = []
        for r in rows:
            rec_date = _parse_any_date(getattr(r, "date_recorded", None)) or _parse_any_date(
                getattr(r, "created_at", None)
            )
            if not rec_date:
                continue
            if start_bound and rec_date < start_bound:
                continue
            if end_bound and rec_date > end_bound:
                continue
            filtered_by_date.append(r)
        rows = filtered_by_date

    q = str(search or "").strip().upper()
    if q:
        rows = [
            r for r in rows
            if q in (
                f"{getattr(r, 'sd_ref', '')} {getattr(r, 'station', '')} {getattr(r, 'region', '')} "
                f"{getattr(r, 'shift_label', '')} {getattr(r, 'handover_narrative', '')} "
                f"{getattr(r, 'created_by_account', '')}"
            ).upper()
        ]

    meta = _build_export_user_metadata(
        current_user=current_user,
        period_label=period_label,
        region_scope=clean_region,
        station_scope=clean_station,
        record_count=len(rows),
    )
    return rows, meta


def build_charge_office_ledger_bytes(
    db: Session,
    current_user: Any,
    period: str = "30_DAYS",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    region: str = "ALL REGIONS",
    station: str = "ALL STATIONS",
    search: str = "",
) -> Tuple[bytes, str, Dict[str, Any]]:
    """
    Generates the Charge Office ledger strictly as an Excel (.xlsx) workbook
    with embedded user metadata. Directly reusable by standalone ZIP and Master Export.
    """
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError(
            "openpyxl is required to generate Charge Office .xlsx exports. "
            "Ensure 'openpyxl' is installed in requirements.txt."
        ) from exc

    rows, meta = query_charge_office_handovers_for_export(
        db=db,
        current_user=current_user,
        period=period,
        start_date=start_date,
        end_date=end_date,
        region=region,
        station=station,
        search=search,
    )

    headers = [
        "SN",
        "DATE",
        "TIME",
        "SD REF",
        "ACTION/NATURE OF REPORT",
        "ENTERED BY (DESK NUMBER & FULL PARTICULARS OF SD CONSTABLE)",
        "DETAILED FACTS / SD REMARKS",
    ]

    stn_slug = re.sub(r"[^A-Z0-9_-]+", "_", meta["filter_station"]).strip("_") or "ALL_STATIONS"
    date_slug = get_eat_now_naive().strftime("%Y%m%d_%H%M")

    wb = openpyxl.Workbook()
    wb.properties.creator = f"{meta['exported_by_fnum']} {meta['exported_by_rank']} {meta['exported_by_name']}".strip()
    wb.properties.title = f"Charge Office Station Diary Ledger - {meta['filter_station']}"
    wb.properties.description = json.dumps(meta)

    ws = wb.active
    ws.title = "Charge Office Ledger"

    # Embedded User Metadata Banner
    ws.append(["UGANDA POLICE FORCE — KMP CHARGE OFFICE STATION DIARY EXPORT"])
    ws.append([
        f"Exported By: {meta['exported_by_fnum']} | {meta['exported_by_rank']} {meta['exported_by_name']} "
        f"({meta['exported_by_role']} - {meta['exported_by_station']}, {meta['exported_by_region']})"
    ])
    ws.append([
        f"Exported At (EAT): {meta['exported_at_eat']} | Scope: {meta['filter_station']} ({meta['filter_region']}) "
        f"| Period: {meta['filter_period']} | Total Entries: {meta['total_records']}"
    ])
    ws.append([])

    ws["A1"].font = Font(bold=True, size=13, color="0F172A")
    ws["A2"].font = Font(bold=True, size=10, color="1E3A8A")
    ws["A3"].font = Font(italic=True, size=9, color="475569")

    ws.append(headers)
    header_row = ws.max_row
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row, column=col_idx)
        cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for idx, item in enumerate(rows, start=1):
        action_lbl = str(getattr(item, "shift_label", "DUTY HANDOVER") or "DUTY HANDOVER").strip().upper()
        is_red = ("DUTY HANDOVER" in action_lbl) or ("EXHIBIT" in action_lbl)
        narrative = str(getattr(item, "handover_narrative", "") or "")
        if "DUTY HANDOVER" in action_lbl:
            narrative = narrative.upper()

        ws.append([
            idx,
            getattr(item, "date_recorded", "") or "",
            getattr(item, "time_recorded", "") or "",
            getattr(item, "sd_ref", "") or "",
            action_lbl,
            _format_entered_by_particulars(item),
            narrative,
        ])

        curr_row = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=curr_row, column=col_idx)
            c.alignment = Alignment(vertical="top", wrap_text=True)
            if is_red and col_idx in (5, 7):
                c.font = Font(color="DC2626", bold=("DUTY HANDOVER" in action_lbl))

    col_widths = {1: 7, 2: 14, 3: 12, 4: 18, 5: 26, 6: 46, 7: 65}
    for c_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(c_idx)].width = width

    # Dedicated Metadata Sheet inside the workbook
    meta_ws = wb.create_sheet(title="Export Metadata")
    meta_ws.append(["FIELD", "VALUE"])
    for k, v in meta.items():
        meta_ws.append([str(k).upper(), str(v)])

    buf = io.BytesIO()
    wb.save(buf)
    file_bytes = buf.getvalue()
    filename = f"CHARGE_OFFICE_LEDGER_{stn_slug}_{date_slug}.xlsx"
    return file_bytes, filename, meta

def _format_entered_by_particulars(item: Any) -> str:
    base = str(getattr(item, "created_by_account", "") or "").strip()
    desk = str(getattr(item, "desk_label", "") or "").strip().upper()
    rank = str(getattr(item, "officer_rank", "") or "").strip().upper()
    fnum = str(getattr(item, "officer_fnum", "") or "").strip().upper()
    name = str(getattr(item, "officer_name", "") or "").strip().upper()

    officer_full = " ".join(p for p in (rank, fnum, name) if p)

    if base:
        upper_base = base.upper()
        parts = [base]
        if desk and desk not in upper_base:
            parts.insert(0, desk)
        if officer_full and name and name not in upper_base:
            parts.append(f"[{officer_full}]")
        return " • ".join(parts)

    fallback_parts = [p for p in (desk, officer_full) if p]
    return " • ".join(fallback_parts) if fallback_parts else "CHARGE_OFFICE"


def build_charge_office_ledger_bytes(
    db: Session,
    current_user: Any,
    period: str = "30_DAYS",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    region: str = "ALL REGIONS",
    station: str = "ALL STATIONS",
    search: str = "",
) -> Tuple[bytes, str, Dict[str, Any]]:
    """
    Generates the Charge Office ledger strictly as an Excel (.xlsx) workbook
    with embedded user metadata. Directly reusable by standalone ZIP and Master Export.
    """
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError(
            "openpyxl is required to generate Charge Office .xlsx exports. "
            "Ensure 'openpyxl' is installed in requirements.txt."
        ) from exc

    rows, meta = query_charge_office_handovers_for_export(
        db=db,
        current_user=current_user,
        period=period,
        start_date=start_date,
        end_date=end_date,
        region=region,
        station=station,
        search=search,
    )

    headers = [
        "SN",
        "DATE",
        "TIME",
        "SD REF",
        "ACTION/NATURE OF REPORT",
        "ENTERED BY (DESK NUMBER & FULL PARTICULARS OF SD CONSTABLE)",
        "DETAILED FACTS / SD REMARKS",
    ]

    stn_slug = re.sub(r"[^A-Z0-9_-]+", "_", meta["filter_station"]).strip("_") or "ALL_STATIONS"
    date_slug = get_eat_now_naive().strftime("%Y%m%d_%H%M")

    wb = openpyxl.Workbook()
    wb.properties.creator = f"{meta['exported_by_fnum']} {meta['exported_by_rank']} {meta['exported_by_name']}".strip()
    wb.properties.title = f"Charge Office Station Diary Ledger - {meta['filter_station']}"
    wb.properties.description = json.dumps(meta)

    ws = wb.active
    ws.title = "Charge Office Ledger"

    ws.append(["UGANDA POLICE FORCE — KMP CHARGE OFFICE STATION DIARY EXPORT"])
    ws.append([
        f"Exported By: {meta['exported_by_fnum']} | {meta['exported_by_rank']} {meta['exported_by_name']} "
        f"({meta['exported_by_role']} - {meta['exported_by_station']}, {meta['exported_by_region']})"
    ])
    ws.append([
        f"Exported At (EAT): {meta['exported_at_eat']} | Scope: {meta['filter_station']} ({meta['filter_region']}) "
        f"| Period: {meta['filter_period']} | Total Entries: {meta['total_records']}"
    ])
    ws.append([])

    ws["A1"].font = Font(bold=True, size=13, color="0F172A")
    ws["A2"].font = Font(bold=True, size=10, color="1E3A8A")
    ws["A3"].font = Font(italic=True, size=9, color="475569")

    ws.append(headers)
    header_row = ws.max_row
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=header_row, column=col_idx)
        cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for idx, item in enumerate(rows, start=1):
        action_lbl = str(getattr(item, "shift_label", "DUTY HANDOVER") or "DUTY HANDOVER").strip().upper()
        is_red = ("DUTY HANDOVER" in action_lbl) or ("EXHIBIT" in action_lbl)
        narrative = str(getattr(item, "handover_narrative", "") or "")
        if "DUTY HANDOVER" in action_lbl:
            narrative = narrative.upper()

        ws.append([
            idx,
            getattr(item, "date_recorded", "") or "",
            getattr(item, "time_recorded", "") or "",
            getattr(item, "sd_ref", "") or "",
            action_lbl,
            _format_entered_by_particulars(item),
            narrative,
        ])

        curr_row = ws.max_row
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=curr_row, column=col_idx)
            c.alignment = Alignment(vertical="top", wrap_text=True)
            if is_red and col_idx in (5, 7):
                c.font = Font(color="DC2626", bold=("DUTY HANDOVER" in action_lbl))

    col_widths = {1: 7, 2: 14, 3: 12, 4: 18, 5: 26, 6: 46, 7: 65}
    for c_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(c_idx)].width = width

    meta_ws = wb.create_sheet(title="Export Metadata")
    meta_ws.append(["FIELD", "VALUE"])
    for k, v in meta.items():
        meta_ws.append([str(k).upper(), str(v)])

    buf = io.BytesIO()
    wb.save(buf)
    file_bytes = buf.getvalue()
    filename = f"CHARGE_OFFICE_LEDGER_{stn_slug}_{date_slug}.xlsx"
    return file_bytes, filename, meta


def build_encrypted_charge_office_zip(
    db: Session,
    current_user: Any,
    period: str = "30_DAYS",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    region: str = "ALL REGIONS",
    station: str = "ALL STATIONS",
    search: str = "",
    logs_db: Optional[Session] = None,
) -> Tuple[bytes, str]:
    """
    Wraps the Charge Office Ledger (.xlsx) + EXPORT_METADATA.json into an AES-256
    encrypted ZIP protected with the exporting user's Force Number as password.
    """
    ledger_bytes, ledger_filename, meta = build_charge_office_ledger_bytes(
        db=db,
        current_user=current_user,
        period=period,
        start_date=start_date,
        end_date=end_date,
        region=region,
        station=station,
        search=search,
    )

    meta["ledger_filename"] = ledger_filename
    meta["ledger_sha256"] = hashlib.sha256(ledger_bytes).hexdigest()

    password_str = str(getattr(current_user, "fnum", "") or "").strip() or "UPF"
    password_bytes = password_str.encode("utf-8")

    zip_buf = io.BytesIO()
    with pyzipper.AESZipFile(
        zip_buf,
        "w",
        compression=pyzipper.ZIP_DEFLATED,
        encryption=pyzipper.WZ_AES,
    ) as zf:
        zf.setpassword(password_bytes)
        zf.setencryption(pyzipper.WZ_AES, nbits=256)
        zf.comment = json.dumps(meta, ensure_ascii=False).encode("utf-8")
        zf.writestr(ledger_filename, ledger_bytes)
        zf.writestr("EXPORT_METADATA.json", json.dumps(meta, indent=2).encode("utf-8"))

    stn_slug = re.sub(r"[^A-Z0-9_-]+", "_", meta["filter_station"]).strip("_") or "ALL_STATIONS"
    date_slug = get_eat_now_naive().strftime("%Y%m%d_%H%M")
    zip_filename = f"SECURE_CHARGE_OFFICE_LEDGER_{stn_slug}_{date_slug}.zip"

    if logs_db is not None:
        _log_activity(
            logs_db,
            password_str.upper(),
            "EXPORT_CHARGE_OFFICE_ZIP",
            "CHARGE_OFFICE",
            f"Exported AES-encrypted Charge Office ledger ({meta['total_records']} entries, "
            f"period={meta['filter_period']}, station={meta['filter_station']}).",
        )

    return zip_buf.getvalue(), zip_filename
