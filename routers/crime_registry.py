# routers/crime_registry.py
import os
import uuid
import re
import html
import boto3
import io
import json
import requests
import pyzipper
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, List, Union
from datetime import datetime, date
from decimal import Decimal
from pydantic import BaseModel
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, File, UploadFile, Form, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, or_, text
from botocore.exceptions import ClientError
import openpyxl
import pytz
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from sqlalchemy.exc import IntegrityError

import asyncio
from app import models
from app.database import SessionLocal, get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity
from services.case_logging_notifier import (
    send_case_logging_notification,
    send_case_status_notification,
    format_notification_message,
    normalize_international_phone,
    EAT_TZ,
)

router = APIRouter(prefix="/api/v1", tags=["Crime Registry"])

s3_client = boto3.client(
    "s3",
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    region_name=os.getenv("AWS_REGION")
)
BUCKET_NAME = os.getenv("AWS_BUCKET_NAME")

REGIONAL_HIERARCHY = {
    "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KMP NORTH", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
    "KMP EAST": ["KMP EAST HEADQUARTERS", "KMP EAST", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
    "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "KMP SOUTH", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
    "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
    "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
}

KMP_ALL_REGIONS = ["KMP NORTH", "KMP EAST", "KMP SOUTH", "KMP HEADQUARTERS"]
KMP_HQ_STATIONS = {s.upper() for s in REGIONAL_HIERARCHY["KMP HEADQUARTERS"]} | {
    "KMP", "KMP HQ", "KMP CI", "KMP OPS", "KMP OPERATIONS", "KMP 999", "KMP ERU", "KMP SOCO"
}
ALL_KMP_STATIONS = {
    s.upper()
    for reg in KMP_ALL_REGIONS
    for s in REGIONAL_HIERARCHY.get(reg, [])
} | {
    s.upper().replace(" HEADQUARTERS", "").replace(" HQ", "")
    for reg in KMP_ALL_REGIONS
    for s in REGIONAL_HIERARCHY.get(reg, [])
}

ALLOWED_STATEMENT_CATEGORIES = {
    "COMPLAINANT",
    "WITNESS",
    "ACCUSED",
    "SUSPECT",
    "CHARGE AND CAUTION",
    "REFERENCE_UPGRADE"
}

# ====================================================================
# SCHEMAS
# ====================================================================
class StatementPayload(BaseModel):
    statement_category: str
    person_name: str
    date_recorded: str
    time_recorded: str
    place_recorded: str
    sd_ref: str
    offence: Optional[str] = None
    content: str
    client_phone: Optional[str] = None
    client_email: Optional[str] = None
    send_client_receipt: bool = True
    next_step: Optional[str] = "AWAITING FURTHER POLICE INVESTIGATION"

class ReferenceUpgradePayload(BaseModel):
    new_reference: str
    reason: str
    date_recorded: str
    time_recorded: str

class PrisonerPropertyAPPPayload(BaseModel):
    suspect_id: Optional[int] = None
    suspect_name: str
    sd_ref: Optional[str] = None
    sex: Optional[str] = None
    age: Optional[Union[int, str]] = None
    residence: Optional[str] = None
    nationality: Optional[str] = None
    property_tags: Optional[List[str]] = []
    property_details: str
    suspect_sign: Optional[str] = None
    officer_sign: Optional[str] = None
    release_sign: Optional[str] = None
    release_status: Optional[str] = "IN CUSTODY"

def _resolve_active_officer_sig(user) -> str:
    co_sess = getattr(user, "_charge_office_session", None)
    if isinstance(co_sess, dict) and co_sess.get("officer_signature"):
        return str(co_sess["officer_signature"]).strip().upper()
    return get_officer_signature(user)

def _save_suspect_app_if_present(db: Session, AppModel, report_obj, suspect_obj, s_dict: dict, officer_sig: str):
    app_data = s_dict.get("app") or s_dict.get("prisoner_property")
    if not AppModel or not isinstance(app_data, dict):
        return
    prop_details = str(app_data.get("property_details") or "").strip()
    prop_tags = app_data.get("property_tags") or []
    if not prop_details and not prop_tags:
        return

    raw_age = app_data.get("age", s_dict.get("age"))
    parsed_age = None
    if raw_age is not None and str(raw_age).strip() != "":
        digits_only = re.sub(r"\D", "", str(raw_age))
        parsed_age = int(digits_only) if digits_only else None

    tags_json = json.dumps(prop_tags) if isinstance(prop_tags, list) else str(prop_tags)
    existing_id = app_data.get("id")

    if existing_id:
        existing_app = db.query(AppModel).filter(AppModel.id == int(existing_id)).first()
        if existing_app:
            existing_app.suspect_id = getattr(suspect_obj, "id", existing_app.suspect_id)
            existing_app.sd_ref = getattr(report_obj, "sd_ref", existing_app.sd_ref)
            existing_app.suspect_name = str(app_data.get("suspect_name") or s_dict.get("name") or "").strip().upper()
            existing_app.sex = str(app_data.get("sex") or s_dict.get("sex") or "").strip().upper() or None
            existing_app.age = parsed_age
            existing_app.residence = str(app_data.get("residence") or s_dict.get("residence") or "").strip().upper() or None
            existing_app.nationality = str(app_data.get("nationality") or s_dict.get("nationality") or "").strip().upper() or None
            existing_app.property_tags = tags_json
            existing_app.property_details = prop_details
            existing_app.suspect_sign = str(app_data.get("suspect_sign") or existing_app.suspect_sign or "").strip().upper() or None
            existing_app.officer_sign = str(app_data.get("officer_sign") or existing_app.officer_sign or officer_sig).strip().upper()
            existing_app.release_sign = str(app_data.get("release_sign") or existing_app.release_sign or "").strip().upper() or None
            existing_app.release_status = str(app_data.get("release_status") or existing_app.release_status or "IN CUSTODY").strip().upper()
            return

    new_app = AppModel(
        report_id=getattr(report_obj, "id", None),
        suspect_id=getattr(suspect_obj, "id", None),
        sd_ref=str(app_data.get("sd_ref") or getattr(report_obj, "sd_ref", "") or "").strip().upper(),
        region=str(getattr(report_obj, "region", "") or "").strip().upper(),
        station=str(getattr(report_obj, "station", "") or "").strip().upper(),
        suspect_name=str(app_data.get("suspect_name") or s_dict.get("name") or "UNKNOWN SUSPECT").strip().upper(),
        sex=str(app_data.get("sex") or s_dict.get("sex") or "").strip().upper() or None,
        age=parsed_age,
        residence=str(app_data.get("residence") or s_dict.get("residence") or "").strip().upper() or None,
        nationality=str(app_data.get("nationality") or s_dict.get("nationality") or "").strip().upper() or None,
        property_tags=tags_json,
        property_details=prop_details,
        suspect_sign=str(app_data.get("suspect_sign") or "").strip().upper() or None,
        officer_sign=str(app_data.get("officer_sign") or officer_sig).strip().upper(),
        release_sign=str(app_data.get("release_sign") or "").strip().upper() or None,
        release_status=str(app_data.get("release_status") or "IN CUSTODY").strip().upper(),
        entered_by=officer_sig,
        created_at=datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT"),
    )
    db.add(new_app)


# ====================================================================
# HELPERS
# ====================================================================
# Add near the top of routers/crime_registry.py alongside your existing helpers
def _is_charge_office_desk_user(user) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return (
        role in ["CHARGE_OFFICE", "STATION_CHARGE_OFFICE", "CO_DESK"]
        or "CHARGE OFFICE" in pos
        or fnum.startswith("CO-")
    )


def _ref_match_variants(ref_val: Optional[str]) -> List[str]:
    """Normalizes any reference prefix (SD, CRB, GEF, DEF, TAR, CRR, CID, etc.) for station-scoped duplicate checks."""
    raw = re.sub(r"\s+", " ", str(ref_val or "").strip().upper())
    if not raw:
        return []
    compact_slash = re.sub(r"\s*/\s*", "/", raw)
    variants = {raw, compact_slash}

    m_sd = re.match(r"^(?:SD(?:\s*REF)?\s*[:/\-]?\s*)(\d{1,4}/\d{2}/\d{2}/\d{4})$", compact_slash)
    if m_sd:
        core = m_sd.group(1)
        variants.update({
            core,
            f"SD {core}",
            f"SD/{core}",
            f"SD REF: {core}",
            f"SD REF:{core}",
            f"SD REF {core}",
        })
        return list(variants)

    m_pfx = re.match(r"^([A-Z]{2,10})\s*[:/\-\s]\s*(.+)$", compact_slash)
    if m_pfx:
        pfx, body = m_pfx.group(1), m_pfx.group(2).strip()
        variants.update({
            f"{pfx}: {body}",
            f"{pfx}:{body}",
            f"{pfx} {body}",
            f"{pfx}/{body}",
        })
    return list(variants)


def _extract_date_from_sd_ref(ref_val: Optional[str]) -> Optional[str]:
    """Fallback extractor: pulls YYYY-MM-DD from an older manual SD ref like 'SD Ref: 14/05/11/2026'."""
    txt = re.sub(r"\s+", "", str(ref_val or "").strip().upper())
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})$", txt)
    if not m:
        return None
    dd, mm, yyyy = m.group(1), m.group(2), m.group(3)
    try:
        date(int(yyyy), int(mm), int(dd))
        return f"{yyyy}-{mm}-{dd}"
    except ValueError:
        return None


def compute_next_station_reference(
    db: Session,
    station: str,
    ref_type: str,
    date_iso: Optional[str] = None,
) -> str:
    """
    Computes the next sequential reference for a station strictly for the target date (SD Ref:)
    or target year (CRB, GEF, DEF, TAR, CRR, CID, etc.).
    Backdated manual entries on older dates or different prefixes never affect today's AUTO flow.
    """
    CrimeModel = get_model_safe("Crime_Reports", "CrimeReports", "crime_reports", "Reports", "reports")
    HandoverModel = get_model_safe("ChargeOfficeHandover", "ChargeOfficeHandovers")

    clean_stn = (station or "").strip().upper()
    stn_variants = _station_match_variants(clean_stn) or [clean_stn]

    clean_prefix = (ref_type or "SD Ref:").strip()
    prefix_upper = clean_prefix.upper()
    prefix_word = re.sub(r"[:/\-\s]+$", "", prefix_upper).strip()

    now_eat = datetime.now(EAT_TZ)
    day_str, month_str, year_str = now_eat.strftime("%d"), now_eat.strftime("%m"), now_eat.strftime("%Y")
    if date_iso:
        raw_d = str(date_iso).strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_d):
            year_str, month_str, day_str = raw_d.split("-")
        elif re.match(r"^\d{2}/\d{2}/\d{4}$", raw_d):
            day_str, month_str, year_str = raw_d.split("/")

    dd_mm_yyyy = f"{day_str}/{month_str}/{year_str}"
    max_serial = 0
    pad_width = 2

    if prefix_word in {"SD", "SD REF"}:
        sd_pattern = re.compile(rf"^(?:SD(?:\s*REF)?\s*[:/\-]?\s*)?(\d{{1,4}})/{re.escape(dd_mm_yyyy)}$")

        # 1. Inspect Charge Office Handover ledger strictly for (station, dd_mm_yyyy)
        if HandoverModel:
            co_rows = (
                db.query(HandoverModel.sd_ref)
                .filter(
                    func.upper(HandoverModel.station).in_(stn_variants),
                    HandoverModel.date_recorded == dd_mm_yyyy,
                )
                .all()
            )
            for (ref_val,) in co_rows:
                txt = re.sub(r"\s*/\s*", "/", str(ref_val or "").strip().upper())
                m = sd_pattern.match(txt)
                if m:
                    num = int(m.group(1))
                    if num > max_serial:
                        max_serial = num
                    pad_width = max(pad_width, len(m.group(1)))

        # 2. Inspect Crime Registry strictly for (station, dd_mm_yyyy) — ignores CRB/GEF/DEF/TAR & older dates
        if CrimeModel and hasattr(CrimeModel, "sd_ref"):
            cr_rows = (
                db.query(CrimeModel.sd_ref)
                .filter(
                    func.upper(CrimeModel.station).in_(stn_variants),
                    func.upper(CrimeModel.sd_ref).like(f"%/{dd_mm_yyyy}"),
                )
                .all()
            )
            for (ref_val,) in cr_rows:
                txt = re.sub(r"\s*/\s*", "/", str(ref_val or "").strip().upper())
                m = sd_pattern.match(txt)
                if m:
                    num = int(m.group(1))
                    if num > max_serial:
                        max_serial = num
                    pad_width = max(pad_width, len(m.group(1)))

        next_num = str(max_serial + 1).zfill(pad_width)
        return f"SD Ref: {next_num}/{dd_mm_yyyy}"

    # Any other yearly register prefix (CRB, CRR, DEF, GEF, TAR, CID, etc.)
    pfx_pattern = re.compile(rf"^{re.escape(prefix_word)}\s*[:/\-\s]\s*(\d{{1,4}})/{re.escape(year_str)}$")
    if CrimeModel and hasattr(CrimeModel, "sd_ref"):
        cr_rows = (
            db.query(CrimeModel.sd_ref)
            .filter(
                func.upper(CrimeModel.station).in_(stn_variants),
                func.upper(CrimeModel.sd_ref).like(f"{prefix_word}%/{year_str}"),
            )
            .all()
        )
        for (ref_val,) in cr_rows:
            txt = re.sub(r"\s*/\s*", "/", str(ref_val or "").strip().upper())
            m = pfx_pattern.match(txt)
            if m:
                num = int(m.group(1))
                if num > max_serial:
                    max_serial = num
                pad_width = max(pad_width, len(m.group(1)))

    next_num = str(max_serial + 1).zfill(pad_width)
    return f"{clean_prefix} {next_num}/{year_str}"

def strip_html_tags(text_str: str) -> str:
    if not text_str:
        return ""
    unescaped = html.unescape(str(text_str))
    return re.sub(r'<[^<]+?>', '', unescaped).strip()

def parse_crime_incident_backend(offence_str: str, narrative_str: str):
    combined_text = f"{offence_str or ''} {narrative_str or ''}"
    plain_text = strip_html_tags(combined_text)
    lower_text = plain_text.lower()
    
    suspects_count = 0
    suspect_matches = [
        re.search(r'(\d+)\s*(?:suspects|suspect|person|persons|culprits|thieves|gang|arrested)', lower_text),
        re.search(r'(?:arrest(?:ed|ing)?|apprehend(?:ed)?)\s*(?:of)?\s*(\d+)', lower_text)
    ]
    for m in suspect_matches:
        if m and m.group(1):
            suspects_count = int(m.group(1))
            break

    recoveries_list = []
    recovery_matches = re.findall(r'(\d+)\s*([a-z\s]+(?:cows|cow|cattle|phones|phone|money|cash|shillings|computers|computer|chairs|chair|tables|table|shoes|shoe|motorcycles|motorcycle|vehicles|vehicle|birds|chicken|produce|maize|beans|items))', lower_text, re.IGNORECASE)
    for count_val, item_val in recovery_matches:
        recoveries_list.append(f"{count_val} {item_val.strip()}")

    if not recoveries_list and ('recovery' in lower_text or 'recovered' in lower_text or 'recover' in lower_text):
        recoveries_list.append('Recovered property / exhibit')

    return {
        "parsedSuspects": suspects_count,
        "parsedRecoveries": ", ".join(recoveries_list) if recoveries_list else "None recorded"
    }

def _sd_ref_variants(ref_val: Optional[str]) -> List[str]:
    raw = str(ref_val or "").strip().upper()
    if not raw:
        return []
    stripped = re.sub(r"^SD\s*REF\s*:\s*", "", raw).strip()
    variants = {raw}
    if stripped:
        variants.add(stripped)
        variants.add(f"SD REF: {stripped}")
        variants.add(f"SD REF:{stripped}")
    return list(variants)


def _station_match_variants(station_val: Optional[str]) -> List[str]:
    clean = str(station_val or "").strip().upper()
    if not clean:
        return []
    base = re.sub(r"(\s+HEADQUARTERS|\s+HQ)$", "", clean).strip()
    variants = {clean}
    if base:
        variants.update({base, f"{base} HEADQUARTERS", f"{base} HQ"})
    return list(variants)


def is_station_equivalent(stat_a: Optional[str], stat_b: Optional[str]) -> bool:
    a = (stat_a or "").strip().upper()
    b = (stat_b or "").strip().upper()
    if not a or not b:
        return False
    if a == b:
        return True
    clean_a = re.sub(r'(\s+HEADQUARTERS|\s+HQ)$', '', a)
    clean_b = re.sub(r'(\s+HEADQUARTERS|\s+HQ)$', '', b)
    return clean_a == clean_b and len(clean_a) > 0

def get_officer_signature(user):
    if not user:
        return "UNKNOWN COMMANDER"
    fnum = (user.fnum or "").strip()
    rank = (user.rank or "").strip()
    name = (user.name or "").strip()
    return f"{fnum} {rank} {name}".strip().upper()

def get_model_safe(*names):
    for name in names:
        if hasattr(models, name):
            return getattr(models, name)
    return None

def clean_model_dict(obj):
    if not obj:
        return {}
    d = obj.__dict__.copy()
    d.pop('_sa_instance_state', None)
    
    clean = {}
    for k, v in d.items():
        if isinstance(v, (datetime, date)):
            clean[k] = v.isoformat()
        elif isinstance(v, Decimal):
            clean[k] = float(v)
        else:
            clean[k] = v
            
    ref_val = clean.get('sd_ref') or clean.get('sdRef') or ''
    clean['sd_ref'] = ref_val
    clean['sdRef'] = ref_val

    if 'date' not in clean or not clean['date']:
        clean['date'] = clean.get('created_at') or clean.get('timestamp') or ''

    return clean

def _is_read_only_observer(current_user) -> bool:
    user_role = str(getattr(current_user, "role", "") or "").strip().upper()
    if user_role == "SUPER_ADMIN":
        return False
    perms = getattr(current_user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms.get("global_observer") is True and perms.get("global_open") is not True


def _has_global_mutation_clearance(current_user) -> bool:
    if _is_read_only_observer(current_user):
        return False

    user_role = str(current_user.role or "").strip().upper()
    user_pos = str(current_user.position or "").strip().upper()
    user_reg = str(current_user.region or "").strip().upper()
    user_stn = str(current_user.station or "").strip().upper()

    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}

    return (
        user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or "KMP COMMANDER" in user_pos
        or "DEPUTY KMP COMMANDER" in user_pos
        or "KMP CID" in user_pos
        or user_reg in ["POLICE HEADQUARTERS", "KMP HEADQUARTERS"]
        or user_stn in KMP_HQ_STATIONS
        or perms.get("view_global_roster") is True
        or perms.get("global_open") is True
    )


# 🟢 CENTRALIZED OPSEC MUTATION GUARD (STRICT)
def verify_record_mutation_clearance(current_user, target_station, target_region) -> bool:
    if _is_read_only_observer(current_user):
        return False

    if _has_global_mutation_clearance(current_user):
        return True

    user_role = str(current_user.role or "").strip().upper()
    user_pos = str(current_user.position or "").strip().upper()
    user_reg = str(current_user.region or "").strip().upper()
    user_stn = str(current_user.station or "").strip().upper()

    t_stn = str(target_station or "").strip().upper()
    t_reg = str(target_region or "").strip().upper()

    is_regional_commander = (
        user_role in ["RPC", "DEPUTY_RPC", "DEPUTY COMMANDER"]
        or "RPC" in user_pos
        or "DEPUTY COMMANDER" in user_pos
    )
    stations_in_region = [s.upper() for s in REGIONAL_HIERARCHY.get(user_reg, [])]

    if is_regional_commander and (
        (t_reg and t_reg == user_reg)
        or t_stn in stations_in_region
        or any(is_station_equivalent(t_stn, s) for s in stations_in_region)
    ):
        return True

    if is_station_equivalent(user_stn, t_stn):
        return True

    return False

def apply_opsec_scope(current_user, query, ModelClass):
    if not ModelClass:
        return query

    user_role = str(current_user.role).strip().upper() if current_user.role else ""
    user_pos = str(current_user.position).strip().upper() if current_user.position else ""
    user_region = str(current_user.region).strip().upper() if current_user.region else ""
    user_stn = str(current_user.station).strip().upper() if current_user.station else ""

    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}

    # 1. Absolute Global (PHQ, Super Admin, HQ Admins, Command, Global Roster/Observer)
    is_absolute_global = (
        user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "DEPUTY COMMANDER"]
        or user_region == "POLICE HEADQUARTERS"
        or "KMP COMMANDER" in user_pos
        or "DEPUTY KMP COMMANDER" in user_pos
        or "KMP ADMIN" in user_pos
        or "KMP CID" in user_pos
        or perms.get("view_global_roster") is True
        or perms.get("global_observer") is True
        or perms.get("global_open") is True
        or perms.get("view_all_reports", False) is True
    )

    if is_absolute_global:
        return query

    # 2. KMP HQ / KMP CID / KMP Departmental Units & their Data Assistants -> ENTIRE KMP
    is_kmp_hq_wide = (
        user_region == "KMP HEADQUARTERS"
        or user_stn in KMP_HQ_STATIONS
        or (user_role in ["SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER"] and "KMP" in user_pos)
    )
    if is_kmp_hq_wide:
        conds = []
        if hasattr(ModelClass, "region"):
            conds.append(func.upper(ModelClass.region).in_(KMP_ALL_REGIONS))
            conds.append(func.upper(ModelClass.region).like("%KMP%"))
        if hasattr(ModelClass, "station"):
            conds.append(func.upper(ModelClass.station).in_(list(ALL_KMP_STATIONS)))
        return query.filter(or_(*conds)) if conds else query

    # 3. Regional Scope (KMP NORTH / KMP EAST / KMP SOUTH)
    is_regional_command = user_role in [
        "RPC", "DEPUTY_RPC", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER",
        "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "DIVISION_ADMIN"
    ]
    if is_regional_command or user_region in REGIONAL_HIERARCHY:
        conds = []
        if hasattr(ModelClass, "region"):
            conds.append(func.upper(ModelClass.region) == user_region)

        if hasattr(ModelClass, "station") and user_region in REGIONAL_HIERARCHY:
            expanded_stns = set()
            for s in REGIONAL_HIERARCHY[user_region]:
                expanded_stns.add(s)
                expanded_stns.add(s.replace(" HEADQUARTERS", "").replace(" HQ", ""))
                expanded_stns.add(s + " HEADQUARTERS")
                expanded_stns.add(s + " HQ")
            conds.append(func.upper(ModelClass.station).in_(list(expanded_stns)))

        if conds:
            return query.filter(or_(*conds))
        return query.filter(text("1=0"))

    # 4. Station-level fallback
    if hasattr(ModelClass, "station"):
        clean_user_stn = user_stn.replace(" HEADQUARTERS", "").replace(" HQ", "")
        return query.filter(
            or_(
                func.upper(ModelClass.station) == user_stn,
                func.upper(ModelClass.station) == clean_user_stn,
                func.upper(ModelClass.station) == f"{clean_user_stn} HEADQUARTERS"
            )
        )

    return query.filter(text("1=0"))


# ====================================================================
# 1. RETRIEVE CRIME REPORTS (BATCH HYDRATED FOR LOW POOL OVERHEAD)
# ====================================================================
@router.get("/reports")
def get_reports(
    response: Response,
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    offence: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    agri_only: bool = Query(default=False),
    accidents_only: bool = Query(default=False),
    fires_only: bool = Query(default=False),
    fire_only: bool = Query(default=False),
    search: Optional[str] = Query(default=None),
    limit: Optional[int] = Query(default=None, ge=1, le=20000),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):

    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
    if not CrimeModel:
        return []

    query = db.query(CrimeModel)
    query = apply_opsec_scope(current_user, query, CrimeModel)

    if region and region.upper() not in ["ALL REGIONS", "ALL"]:
        if hasattr(CrimeModel, 'region'):
            query = query.filter(func.upper(CrimeModel.region) == region.upper())
            
    if station and station.upper() not in ["ALL STATIONS", "ALL"]:
        if hasattr(CrimeModel, 'station'):
            clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
            query = query.filter(
                or_(
                    func.upper(CrimeModel.station) == station.upper(),
                    func.upper(CrimeModel.station) == clean_stn,
                    func.upper(CrimeModel.station) == f"{clean_stn} HEADQUARTERS"
                )
            )
            
    if offence and offence.upper() not in ["ALL OFFENCES", "ALL", ""]:
        if hasattr(CrimeModel, 'offence'):
            query = query.filter(func.upper(CrimeModel.offence) == offence.upper())
            
    if agri_only and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'AGRIC_CRIME',
                func.upper(CrimeModel.category) == 'AGRICULTURAL CRIMES'
            )
        )

    if accidents_only and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'ACCIDENT',
                func.upper(CrimeModel.category) == 'ACCIDENTS',
                func.upper(CrimeModel.category) == 'ACCIDENT_REPORT'
            )
        )

    if (fires_only or fire_only) and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'FIRE_INCIDENT',
                func.upper(CrimeModel.category) == 'FIRE INCIDENTS',
                func.upper(CrimeModel.category) == 'FIRE'
            )
        )
        
    if start_date and hasattr(CrimeModel, 'date'):
        query = query.filter(CrimeModel.date >= start_date)
    
    if end_date and hasattr(CrimeModel, 'date'):
        query = query.filter(CrimeModel.date <= end_date)

    if search:
        search_term = f"%{search.strip()}%"
        search_conditions = []
        if hasattr(CrimeModel, 'sd_ref'): search_conditions.append(CrimeModel.sd_ref.ilike(search_term))
        if hasattr(CrimeModel, 'sdRef'): search_conditions.append(CrimeModel.sdRef.ilike(search_term))
        if hasattr(CrimeModel, 'offence'): search_conditions.append(CrimeModel.offence.ilike(search_term))
        if hasattr(CrimeModel, 'narrative'): search_conditions.append(CrimeModel.narrative.ilike(search_term))
        if hasattr(CrimeModel, 'station'): search_conditions.append(CrimeModel.station.ilike(search_term))
        
        if search_conditions:
            query = query.filter(or_(*search_conditions))

    total_in_scope = query.count()
    response.headers["X-Total-Count"] = str(total_in_scope)
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"

    pk_col = getattr(CrimeModel, "id", getattr(CrimeModel, "sn", None))
    ordered_q = query.order_by(pk_col.desc()) if pk_col is not None else query
    reports = ordered_q.limit(limit).all() if limit is not None else ordered_q.all()


    report_ids = [getattr(r, 'id') for r in reports if hasattr(r, 'id') and getattr(r, 'id') is not None]

    SuspectModel = get_model_safe('Suspect_Lockup', 'SuspectLockup', 'suspect_lockup')
    StatementModel = get_model_safe('Case_Statements', 'CaseStatements')
    AppModel = get_model_safe('PrisonerPropertyAPP', 'Prisoner_Property_APP')

    apps_by_report = {}
    apps_by_suspect = {}
    if AppModel and report_ids and hasattr(AppModel, 'report_id'):
        for a in db.query(AppModel).filter(AppModel.report_id.in_(report_ids)).order_by(AppModel.id.asc()).all():
            a_dict = clean_model_dict(a)
            try:
                a_dict['property_tags'] = json.loads(a_dict.get('property_tags') or '[]')
            except Exception:
                a_dict['property_tags'] = []
            a_dict['sn'] = a_dict.get('id')
            apps_by_report.setdefault(a.report_id, []).append(a_dict)
            if a.suspect_id:
                apps_by_suspect[a.suspect_id] = a_dict

    suspects_by_report = {}
    if SuspectModel and report_ids and hasattr(SuspectModel, 'report_id'):
        all_suspects = db.query(SuspectModel).filter(SuspectModel.report_id.in_(report_ids)).all()
        for s in all_suspects:
            s_dict = clean_model_dict(s)
            s_id = getattr(s, 'id', None)
            if s_id and s_id in apps_by_suspect:
                s_dict['app'] = apps_by_suspect[s_id]
            suspects_by_report.setdefault(s.report_id, []).append(s_dict)


    history_by_report = {}
    if StatementModel and report_ids and hasattr(StatementModel, 'report_id'):
        order_col = getattr(StatementModel, 'created_at', getattr(StatementModel, 'id', None))
        stmt_query = db.query(StatementModel).filter(StatementModel.report_id.in_(report_ids))
        if order_col is not None:
            stmt_query = stmt_query.order_by(order_col.asc())
        for h in stmt_query.all():
            history_by_report.setdefault(h.report_id, []).append(clean_model_dict(h))
    
    result = []
    for r in reports:
        c_dict = clean_model_dict(r)
        r_id = getattr(r, 'id', None)
        
        if SuspectModel and r_id is not None:
            c_dict['suspectDetails'] = suspects_by_report.get(r_id, [])
        else:
            c_dict['suspectDetails'] = getattr(r, 'suspect_details', getattr(r, 'suspectDetails', []))

        if StatementModel and r_id is not None:
            c_dict['caseHistory'] = history_by_report.get(r_id, [])
        else:
            c_dict['caseHistory'] = []
        c_dict['appRecords'] = apps_by_report.get(r_id, []) if r_id is not None else []
            
        c_dict['sn'] = getattr(r, 'sn', getattr(r, 'id', 1))
        c_dict['sdRef'] = getattr(r, 'sd_ref', getattr(r, 'sdRef', ''))
        c_dict['region'] = getattr(r, 'region', 'KMP HEADQUARTERS')
        c_dict['station'] = getattr(r, 'station', 'HQ')
        c_dict['date'] = str(getattr(r, 'date', ''))
        c_dict['time'] = str(getattr(r, 'time', ''))
        c_dict['offence'] = str(getattr(r, 'offence', 'GENERAL CRIME')).strip().upper()
        c_dict['category'] = str(getattr(r, 'category', 'GENERAL CRIMES')).strip().upper()
        c_dict['narrative'] = getattr(r, 'narrative', '')
        c_dict['status'] = getattr(r, 'status', 'PENDING')
        c_dict['suspects'] = getattr(r, 'suspects', 0)
        c_dict['lastUpdatedBy'] = getattr(r, 'last_updated_by', 'UNKNOWN COMMANDER')
        c_dict['daily_lock_up'] = getattr(r, 'daily_lock_up', 0)
        c_dict['complainant_name'] = getattr(r, 'complainant_name', None) or ''
        c_dict['client_phone'] = getattr(r, 'client_phone', None) or ''
        c_dict['client_email'] = getattr(r, 'client_email', None) or ''
        c_dict['initial_notification_text'] = getattr(r, 'initial_notification_text', None) or ''
        c_dict['court_hearing_date'] = getattr(r, 'court_hearing_date', None) or ''

        parsed_crime = parse_crime_incident_backend(c_dict['offence'], c_dict['narrative'])
        c_dict['parsedSuspects'] = parsed_crime['parsedSuspects'] or c_dict['suspects']
        c_dict['parsedRecoveries'] = parsed_crime['parsedRecoveries']
        
        result.append(c_dict)

    return result

# ====================================================================
# 1B. GET UNIQUE OFFENCES
# ====================================================================
@router.get("/reports/offences")
def get_unique_offences(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user)
):
    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
    if not CrimeModel or not hasattr(CrimeModel, 'offence'):
        return []

    query = db.query(CrimeModel.offence).distinct()
    query = apply_opsec_scope(current_user, query, CrimeModel)

    if region and region.upper() not in ["ALL REGIONS", "ALL"]:
        if hasattr(CrimeModel, 'region'):
            query = query.filter(func.upper(CrimeModel.region) == region.upper())
            
    if station and station.upper() not in ["ALL STATIONS", "ALL"]:
        if hasattr(CrimeModel, 'station'):
            clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
            query = query.filter(
                or_(
                    func.upper(CrimeModel.station) == station.upper(),
                    func.upper(CrimeModel.station) == clean_stn,
                    func.upper(CrimeModel.station) == f"{clean_stn} HEADQUARTERS"
                )
            )

    offences = [row[0].strip().upper() for row in query.all() if row[0] and "LOCK-UP TOTAL" not in row[0].upper()]
    return sorted(list(set(offences)))

# ====================================================================
# 1C. CRIME ANALYTICS
# ====================================================================
@router.get("/reports/analytics")
def get_crime_analytics(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    agri_only: bool = Query(default=False),
    fire_only: bool = Query(default=False),
    accidents_only: bool = Query(default=False),
    fires_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
    if not CrimeModel: return []

    query = db.query(
        func.coalesce(CrimeModel.offence, 'UNSPECIFIED').label('incident'),
        func.count(1).label('total')
    )
    
    query = apply_opsec_scope(current_user, query, CrimeModel)
    query = query.filter(~func.upper(CrimeModel.offence).like('%LOCK-UP TOTAL%'))

    if region and region.upper() not in ["ALL REGIONS", "ALL"]:
        if hasattr(CrimeModel, 'region'):
            query = query.filter(func.upper(CrimeModel.region) == region.upper())
            
    if station and station.upper() not in ["ALL STATIONS", "ALL"]:
        if hasattr(CrimeModel, 'station'):
            clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
            query = query.filter(
                or_(
                    func.upper(CrimeModel.station) == station.upper(),
                    func.upper(CrimeModel.station) == clean_stn,
                    func.upper(CrimeModel.station) == f"{clean_stn} HEADQUARTERS"
                )
            )

    if agri_only and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'AGRIC_CRIME',
                func.upper(CrimeModel.category) == 'AGRICULTURAL CRIMES'
            )
        )

    if (fire_only or fires_only) and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'FIRE_INCIDENT',
                func.upper(CrimeModel.category) == 'FIRE INCIDENTS',
                func.upper(CrimeModel.category) == 'FIRE'
            )
        )

    if accidents_only and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'ACCIDENT',
                func.upper(CrimeModel.category) == 'ACCIDENTS',
                func.upper(CrimeModel.category) == 'ACCIDENT_REPORT'
            )
        )

    if start_date and hasattr(CrimeModel, 'date'):
        query = query.filter(CrimeModel.date >= start_date)
    
    if end_date and hasattr(CrimeModel, 'date'):
        query = query.filter(CrimeModel.date <= end_date)

    results = query.group_by(func.coalesce(CrimeModel.offence, 'UNSPECIFIED')).order_by(text('total DESC')).all()
    summary_data = [{"sn": idx + 1, "incident": r.incident.upper(), "total": r.total} for idx, r in enumerate(results)]

    return summary_data

# ====================================================================
# 1D. EXPORT CRIME REPORTS TO SECURE AES-256 ZIP
# ====================================================================
@router.get("/reports/export")
def export_reports_excel(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    offence: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    agri_only: bool = Query(default=False),
    accidents_only: bool = Query(default=False),
    fires_only: bool = Query(default=False),
    fire_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
    if not CrimeModel:
        raise HTTPException(status_code=500, detail="Model not found")

    query = db.query(CrimeModel)
    query = apply_opsec_scope(current_user, query, CrimeModel)

    if region and region.upper() not in ["ALL REGIONS", "ALL"]:
        if hasattr(CrimeModel, 'region'):
            query = query.filter(func.upper(CrimeModel.region) == region.upper())
            
    if station and station.upper() not in ["ALL STATIONS", "ALL"]:
        if hasattr(CrimeModel, 'station'):
            clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
            query = query.filter(
                or_(
                    func.upper(CrimeModel.station) == station.upper(),
                    func.upper(CrimeModel.station) == clean_stn,
                    func.upper(CrimeModel.station) == f"{clean_stn} HEADQUARTERS"
                )
            )
            
    if offence and offence.upper() not in ["ALL OFFENCES", "ALL", ""]:
        if hasattr(CrimeModel, 'offence'):
            query = query.filter(func.upper(CrimeModel.offence) == offence.upper())
            
    if agri_only and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'AGRIC_CRIME',
                func.upper(CrimeModel.category) == 'AGRICULTURAL CRIMES'
            )
        )

    if accidents_only and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'ACCIDENT',
                func.upper(CrimeModel.category) == 'ACCIDENTS',
                func.upper(CrimeModel.category) == 'ACCIDENT_REPORT'
            )
        )

    if (fires_only or fire_only) and hasattr(CrimeModel, 'category'):
        query = query.filter(
            or_(
                func.upper(CrimeModel.category) == 'FIRE_INCIDENT',
                func.upper(CrimeModel.category) == 'FIRE INCIDENTS',
                func.upper(CrimeModel.category) == 'FIRE'
            )
        )
        
    if start_date and hasattr(CrimeModel, 'date'):
        query = query.filter(CrimeModel.date >= start_date)
    
    if end_date and hasattr(CrimeModel, 'date'):
        query = query.filter(CrimeModel.date <= end_date)

    if search:
        search_term = f"%{search.strip()}%"
        search_conditions = []
        if hasattr(CrimeModel, 'sd_ref'): search_conditions.append(CrimeModel.sd_ref.ilike(search_term))
        if hasattr(CrimeModel, 'sdRef'): search_conditions.append(CrimeModel.sdRef.ilike(search_term))
        if hasattr(CrimeModel, 'offence'): search_conditions.append(CrimeModel.offence.ilike(search_term))
        if hasattr(CrimeModel, 'narrative'): search_conditions.append(CrimeModel.narrative.ilike(search_term))
        if hasattr(CrimeModel, 'station'): search_conditions.append(CrimeModel.station.ilike(search_term))
        if search_conditions:
            query = query.filter(or_(*search_conditions))

    pk_col = getattr(CrimeModel, 'sn', getattr(CrimeModel, 'id', None))
    reports = query.order_by(pk_col.desc()).all() if pk_col else query.all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Crime Registry Ledger"
    ws.views.sheetView[0].showGridLines = True

    officer_name = (current_user.name or "UNKNOWN").strip().upper()
    officer_fnum = (current_user.fnum or "UNKNOWN").strip().upper()
    officer_rank = (current_user.rank or "").strip().upper()
    officer_station = (current_user.station or "HQ").strip().upper()
    timestamp_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")

    wb.properties.creator = f"{officer_fnum} {officer_rank} {officer_name}"
    wb.properties.lastModifiedBy = f"KMP-CSDMS SECURITY AUDIT ENGINE [{officer_station}]"
    wb.properties.title = "Official Law Enforcement Restricted Export"
    wb.properties.subject = f"Crime Registry Data Extract — Downloaded by {officer_fnum} ({officer_station}) at {timestamp_str}"
    wb.properties.description = f"SECURE OPSEC RECORD. Cryptographically keyed and audited to Force Number: {officer_fnum}."

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    
    cell_font = Font(name="Calibri", size=10)
    thin_border = Border(
        left=Side(style='thin', color='D1D5DB'), right=Side(style='thin', color='D1D5DB'),
        top=Side(style='thin', color='D1D5DB'), bottom=Side(style='thin', color='D1D5DB')
    )

    ws.merge_cells("A1:J1")
    banner_cell = ws.cell(row=1, column=1)
    banner_cell.value = f"RESTRICTED LAW ENFORCEMENT RECORD — FORENSICALLY STAMPED TO OFFICER: {officer_fnum} {officer_rank} {officer_name} ({officer_station}) — TIMESTAMP: {timestamp_str}"
    banner_cell.font = Font(name="Calibri", size=9, bold=True, color="991B1B")
    banner_cell.fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    banner_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22

    headers = ["SN", "Reference", "Date Recorded", "Time", "Region", "Station", "Offence / Category", "Suspects", "Status", "Incident Narrative"]
    ws.row_dimensions[3].height = 26
    for col_idx, header_text in enumerate(headers, 1):
        cell = ws.cell(row=3, column=col_idx, value=header_text)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align
        cell.border = thin_border

    SuspectModel = get_model_safe('Suspect_Lockup', 'SuspectLockup', 'suspect_lockup')
    total_records = len(reports)

    report_ids = [getattr(r, 'id') for r in reports if hasattr(r, 'id') and getattr(r, 'id') is not None]
    suspects_by_report = {}
    if SuspectModel and report_ids and hasattr(SuspectModel, 'report_id'):
        for s in db.query(SuspectModel).filter(SuspectModel.report_id.in_(report_ids)).all():
            suspects_by_report.setdefault(s.report_id, []).append(s)

    suspect_photos_to_bundle = []

    for idx, r in enumerate(reports):
        c_dict = clean_model_dict(r)
        narrative_clean = strip_html_tags(c_dict.get('narrative', ''))
        
        suspects_list = []
        suspect_count = c_dict.get('suspects', 0)
        if SuspectModel and hasattr(r, 'id'):
            suspects_list = suspects_by_report.get(r.id, [])
            suspect_count = len(suspects_list)

        row_data = [
            total_records - idx,
            c_dict.get('sdRef', c_dict.get('sd_ref', '')),
            c_dict.get('date', ''),
            c_dict.get('time', ''),
            c_dict.get('region', ''),
            c_dict.get('station', ''),
            c_dict.get('offence', ''),
            suspect_count,
            c_dict.get('status', ''),
            narrative_clean
        ]
        ws.append(row_data)
        current_row = idx + 4
        ws.row_dimensions[current_row].height = 55

        for col_idx in range(1, len(row_data) + 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = cell_font
            cell.border = thin_border
            
            if col_idx == 10:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            elif col_idx in [1, 3, 4, 8, 9]:
                cell.alignment = Alignment(horizontal="center", vertical="top")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="top")

        for s_idx, s in enumerate(suspects_list):
            photo_url = getattr(s, 'photo_url', None)
            if photo_url:
                suspect_name = strip_html_tags(getattr(s, 'name', f'Suspect_{s_idx + 1}')).replace('/', '_').replace(' ', '_')
                ref_str = str(c_dict.get('sdRef', c_dict.get('sd_ref', 'REF'))).replace('/', '_')
                suspect_photos_to_bundle.append({
                    "url": photo_url,
                    "filename": f"Ref_{ref_str}_Suspect_{s_idx + 1}_{suspect_name}.jpg"
                })

    column_widths = {'A': 8, 'B': 18, 'C': 15, 'D': 10, 'E': 16, 'F': 18, 'G': 22, 'H': 12, 'I': 18, 'J': 60}
    for col_letter, width in column_widths.items():
        ws.column_dimensions[col_letter].width = width

    excel_buffer = io.BytesIO()
    wb.save(excel_buffer)
    excel_buffer.seek(0)

    zip_buffer = io.BytesIO()
    with pyzipper.AESZipFile(zip_buffer, 'w', compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zf:
        zf.setpassword(officer_fnum.encode('utf-8'))
        file_label = offence.replace(" ", "_").upper() if offence and offence not in ["ALL OFFENCES", "ALL"] else "ALL_CRIMES"
        timestamp = datetime.now().strftime("%Y-%m-%d")
        excel_filename = f"KMP_REGISTRY_{file_label}_{timestamp}.xlsx"
        zf.writestr(excel_filename, excel_buffer.getvalue())

        def _fetch_photo(item):
            url = item["url"]
            target_filename = f"Suspect_Photos/{item['filename']}"
            try:
                if url.startswith('http://') or url.startswith('https://'):
                    img_resp = requests.get(url, timeout=4)
                    if img_resp.status_code == 200:
                        return target_filename, img_resp.content
                elif os.path.exists(url):
                    with open(url, 'rb') as f:
                        return target_filename, f.read()
            except Exception as ex:
                print(f"Failed to bundle suspect photo {url}: {str(ex)}")
            return None

        if suspect_photos_to_bundle:
            with ThreadPoolExecutor(max_workers=6) as executor:
                futures = [executor.submit(_fetch_photo, p) for p in suspect_photos_to_bundle]
                for fut in as_completed(futures):
                    res_item = fut.result()
                    if res_item:
                        zf.writestr(res_item[0], res_item[1])

    zip_buffer.seek(0)
    zip_filename = f"KMP_REGISTRY_SECURE_EXPORT_{timestamp}.zip"

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="EXPORT",
        module="CRIME_REGISTRY",
        target_id="AES_ZIP_EXPORT",
        changes_summary=f"Officer generated AES-256 encrypted archive containing {total_records} crime reports and {len(suspect_photos_to_bundle)} suspect photos (Keyed to FNum: {officer_fnum})."
    )

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={zip_filename}"}
    )

# ====================================================================
# 2. FILE UPLOADS
# ====================================================================
@router.post("/investigation/upload")
def upload_investigation_file(
    request: Request,
    file: UploadFile = File(...),
    current_user: models.Users = Depends(get_current_user)
):
    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="No file was provided.")
    if not BUCKET_NAME:
        raise HTTPException(status_code=500, detail="AWS_BUCKET_NAME is not configured.")

    file_extension = file.filename.rsplit('.', 1)[-1] if '.' in file.filename else 'bin'
    unique_id = uuid.uuid4().hex[:8]
    s3_key = f"investigations/{unique_id}.{file_extension}"
    full_s3_url = None

    try:
        s3_client.upload_fileobj(
            file.file, BUCKET_NAME, s3_key,
            ExtraArgs={"ContentType": file.content_type or "application/octet-stream", "ServerSideEncryption": "AES256"}
        )
        region_name = os.getenv("AWS_REGION", "eu-central-1")
        full_s3_url = f"https://{BUCKET_NAME}.s3.{region_name}.amazonaws.com/{s3_key}"
        request.state.audit_detail = file.filename
        
        return {
            "status": "success", 
            "message": "Investigation file uploaded successfully!", 
            "cloud_storage_path": s3_key,
            "full_s3_url": full_s3_url
        }
    except ClientError as e:
        print(f"❌ S3 Error: {e}")
        raise HTTPException(status_code=500, detail="Cloud upload failed.")
    finally:
        file.file.close()

# ====================================================================
# 3. CREATE CRIME REPORT
# ====================================================================
@router.get("/reports/next-reference")
def preview_next_reference(
    station: Optional[str] = Query(default=None),
    ref_type: str = Query(default="SD Ref:"),
    date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    target_station = (station or current_user.station or "HQ").strip().upper()
    next_full_ref = compute_next_station_reference(
        db=db,
        station=target_station,
        ref_type=ref_type,
        date_iso=date,
    )
    clean_prefix = (ref_type or "SD Ref:").strip()
    number_only = re.sub(rf"^{re.escape(clean_prefix)}\s*", "", next_full_ref, flags=re.IGNORECASE).strip()
    return {
        "full_ref": next_full_ref,
        "ref_type": clean_prefix,
        "ref_number": number_only,
        "station": target_station,
    }


@router.post("/reports")
def create_report(
    data: dict,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
    SuspectModel = get_model_safe('Suspect_Lockup', 'SuspectLockup', 'suspect_lockup')

    if not CrimeModel:
        raise HTTPException(status_code=500, detail="Crime Reports database model not configured.")

    if _is_read_only_observer(current_user):
        raise HTTPException(
            status_code=403,
            detail="Read-Only Observer clearance cannot register new crime reports.",
        )

    try:
        data.pop('sn', None)

        is_global_command = _has_global_mutation_clearance(current_user)
        target_station = (data.get("station") or "").strip().upper()
        target_region = (data.get("region") or "").strip().upper()

        can_override_station = bool(target_station) and verify_record_mutation_clearance(
            current_user, target_station, target_region
        )

        is_hq_general_total = data.pop('is_hq_general_total', False)

        if is_hq_general_total:
            if not is_global_command:
                raise HTTPException(status_code=403, detail="Clearance Denied.")
            data["region"] = "KMP HEADQUARTERS"
            data["station"] = "HEADQUARTERS GENERAL TOTAL"
            data["offence"] = data.get("offence", "HQ GENERAL SUSPECT LOCK-UP TOTAL")
        else:
            if not can_override_station:
                data["region"] = current_user.region
                data["station"] = current_user.station
            else:
                data["region"] = (target_region or current_user.region) if is_global_command else current_user.region
                data["station"] = target_station or current_user.station

        raw_incoming_ref = str(data.get("sd_ref") or "").strip()
        raw_mode = data.pop("ref_mode", None)
        req_ref_type = str(data.pop("ref_type", "") or "").strip()

        # Charge Office defaults to AUTO; other users support both AUTO and MANUAL (proxy station enabled)
        if raw_mode:
            ref_mode = str(raw_mode).strip().upper()
        else:
            ref_mode = "MANUAL" if (raw_incoming_ref and not _is_charge_office_desk_user(current_user)) else "AUTO"

        # Charge Office desk users stay on AUTO except when linking a manual SD with unlinked detainees in custody
        if _is_charge_office_desk_user(current_user):
            manual_variants = _ref_match_variants(raw_incoming_ref)
            co_stn_variants = _station_match_variants(data.get("station", current_user.station))
            has_unlinked_detainee = False
            if (
                ref_mode == "MANUAL"
                and manual_variants
                and SuspectModel
                and hasattr(SuspectModel, "sd_ref")
                and hasattr(SuspectModel, "report_id")
            ):
                chk_q = db.query(SuspectModel).filter(
                    SuspectModel.report_id.is_(None),
                    func.upper(func.trim(SuspectModel.sd_ref)).in_(manual_variants),
                )
                if co_stn_variants and hasattr(SuspectModel, "station"):
                    chk_q = chk_q.filter(func.upper(func.trim(SuspectModel.station)).in_(co_stn_variants))
                has_unlinked_detainee = chk_q.first() is not None
            if not has_unlinked_detainee:
                ref_mode = "AUTO"

        now_eat_dt = datetime.now(EAT_TZ)

        if ref_mode == "AUTO":
            # Infer any register prefix if ref_type wasn't explicitly passed (SD, CRB, CRR, DEF, GEF, TAR, CID, etc.)
            if not req_ref_type:
                m_pfx = re.match(r"^([A-Za-z][A-Za-z\s]{1,10}:)", raw_incoming_ref)
                if m_pfx:
                    req_ref_type = m_pfx.group(1).strip()
                else:
                    req_ref_type = "SD Ref:"
                    for pfx in ["SD Ref:", "CRB:", "CRR:", "DEF:", "GEF:", "TAR:", "CID:"]:
                        if raw_incoming_ref.upper().startswith(pfx.upper()):
                            req_ref_type = pfx
                            break

            # Fill live EAT date/time if absent; preserves explicitly chosen date/time for proxy entries
            if not str(data.get("date") or "").strip():
                data["date"] = now_eat_dt.strftime("%Y-%m-%d")
            if not str(data.get("time") or "").strip():
                data["time"] = now_eat_dt.strftime("%H:%M")

            data["sd_ref"] = compute_next_station_reference(
                db=db,
                station=data.get("station", current_user.station),
                ref_type=req_ref_type,
                date_iso=data.get("date"),
            )
        else:
            # MANUAL MODE: accepts ANY reference (SD, CRB, GEF, DEF, TAR, etc.) and preserves historical Date & Time
            if not raw_incoming_ref:
                raise HTTPException(status_code=400, detail="Reference number is required in MANUAL mode.")
            data["sd_ref"] = re.sub(r"\s+", " ", raw_incoming_ref).strip().upper()

            # Fall back to the historical date embedded in an older SD ref if Date was left empty
            if not str(data.get("date") or "").strip():
                inferred_date = _extract_date_from_sd_ref(data["sd_ref"])
                data["date"] = inferred_date or now_eat_dt.strftime("%Y-%m-%d")
            else:
                data["date"] = str(data.get("date")).strip()

            # Preserve the exact manual historical time entered (never overwrite with today's clock)
            data["time"] = str(data.get("time") or "").strip()

        if not data.get("category") or str(data.get("category")).strip() == "":
            raise HTTPException(status_code=400, detail="Category selection is mandatory.")

        incoming_sd_ref = (data.get("sd_ref") or "").strip()
        incoming_station = (data.get("station") or "").strip()
        if incoming_sd_ref and hasattr(CrimeModel, 'station') and hasattr(CrimeModel, 'sd_ref'):
            ref_vars = _ref_match_variants(incoming_sd_ref)
            stn_vars = _station_match_variants(incoming_station) or [incoming_station.upper()]
            existing_ref = db.query(CrimeModel).filter(
                func.upper(func.trim(CrimeModel.station)).in_(stn_vars),
                func.upper(func.trim(CrimeModel.sd_ref)).in_(ref_vars),
            ).first()
            if existing_ref:
                raise HTTPException(
                    status_code=400,
                    detail=f"Duplicate Rejection: Reference '{data.get('sd_ref')}' already exists for {incoming_station.upper()}.",
                )

        client_phone_raw = data.get("client_phone") or data.get("complainant_phone")
        normalized_client_phone = normalize_international_phone(client_phone_raw) or (
            str(client_phone_raw).strip() if client_phone_raw else None
        )
        client_email_clean = (data.get("client_email") or data.get("complainant_email") or "").strip() or None
        client_name_clean = (data.get("complainant_name") or data.get("client_name") or "").strip().upper() or None
        send_receipt = bool(data.get("send_client_receipt", True))
        recorded_at_eat = now_eat_dt.strftime("%Y-%m-%d %H:%M:%S EAT")

        initial_copy = None
        if send_receipt and (normalized_client_phone or client_email_clean):
            initial_copy = format_notification_message(
                case_ref=data.get("sd_ref", "N/A"),
                station=data.get("station", "HQ"),
                region=data.get("region", "KMP"),
                client_name=client_name_clean or "COMPLAINANT",
                client_phone=normalized_client_phone,
                client_email=client_email_clean,
                recorded_by=get_officer_signature(current_user),
                offence=data.get("offence"),
                stage="INITIAL_LOGGING",
                recorded_at=recorded_at_eat,
            )

        data["complainant_name"] = client_name_clean
        data["client_phone"] = normalized_client_phone
        data["client_email"] = client_email_clean
        data["initial_notification_text"] = initial_copy

        suspects_data = data.pop('suspectDetails', None) or []
        exhibits_data = data.pop('exhibitDetails', None) or []

        valid_cols = [c.key for c in CrimeModel.__table__.columns]
        safe_data = {k: v for k, v in data.items() if k in valid_cols}

        new_record = CrimeModel(**safe_data)
        if hasattr(new_record, 'last_updated_by'):
            new_record.last_updated_by = get_officer_signature(current_user)

        db.add(new_record)
        db.flush()

        if hasattr(new_record, 'sn') and hasattr(new_record, 'id'):
            new_record.sn = new_record.id

        # Save Suspects (+ auto-link detained suspects & APP records by station + reference)
        AppModel = get_model_safe('PrisonerPropertyAPP', 'Prisoner_Property_APP')
        active_sig = _resolve_active_officer_sig(current_user)
        linked_suspect_count = 0

        clean_report_ref = str(getattr(new_record, 'sd_ref', '') or '').strip().upper()
        clean_report_stn = str(getattr(new_record, 'station', '') or '').strip().upper()
        ref_variants = _ref_match_variants(clean_report_ref)
        stn_variants = _station_match_variants(clean_report_stn)

        linked_by_name = {}

        if (
            SuspectModel
            and hasattr(new_record, 'id')
            and ref_variants
            and hasattr(SuspectModel, 'sd_ref')
            and hasattr(SuspectModel, 'report_id')
        ):
            unlinked_q = db.query(SuspectModel).filter(
                SuspectModel.report_id.is_(None),
                func.upper(func.trim(SuspectModel.sd_ref)).in_(ref_variants),
            )
            if stn_variants and hasattr(SuspectModel, 'station'):
                unlinked_q = unlinked_q.filter(
                    func.upper(func.trim(SuspectModel.station)).in_(stn_variants)
                )
            for detained_s in unlinked_q.all():
                detained_s.report_id = new_record.id
                if hasattr(detained_s, 'sd_ref'):
                    detained_s.sd_ref = clean_report_ref
                linked_suspect_count += 1
                detained_name = str(getattr(detained_s, 'name', '') or '').strip().upper()
                if detained_name:
                    linked_by_name[detained_name] = detained_s

        if AppModel and hasattr(new_record, 'id') and ref_variants:
            unlinked_apps_q = db.query(AppModel).filter(
                AppModel.report_id.is_(None),
                func.upper(func.trim(AppModel.sd_ref)).in_(ref_variants),
            )
            if stn_variants and hasattr(AppModel, 'station'):
                unlinked_apps_q = unlinked_apps_q.filter(
                    func.upper(func.trim(AppModel.station)).in_(stn_variants)
                )
            for app_rec in unlinked_apps_q.all():
                app_rec.report_id = new_record.id
                app_rec.sd_ref = clean_report_ref

        newly_created_suspects = 0
        if SuspectModel and hasattr(new_record, 'id'):
            valid_s_cols = [c.key for c in SuspectModel.__table__.columns]
            for s in suspects_data:
                raw_age = s.get('age')
                parsed_age = None
                if raw_age is not None and str(raw_age).strip() != "":
                    digits_only = re.sub(r'\D', '', str(raw_age))
                    parsed_age = int(digits_only) if digits_only else None

                s_name_key = str(s.get('name') or '').strip().upper()
                s_payload = {
                    "report_id": new_record.id,
                    "sd_ref": clean_report_ref,
                    "station": clean_report_stn,
                    "name": s.get('name'),
                    "sex": s.get('sex'),
                    "age": parsed_age,
                    "tribe": s.get('tribe'),
                    "nationality": s.get('nationality'),
                    "residence": s.get('residence'),
                    "contact": s.get('contact'),
                    "mental_health_status": s.get('mental_health_status'),
                    "photo_url": s.get('photo_url'),
                }
                safe_s_payload = {k: v for k, v in s_payload.items() if k in valid_s_cols}

                if s_name_key and s_name_key in linked_by_name:
                    # Merge form fields into the already-linked lockup detainee instead of duplicating
                    suspect_obj = linked_by_name[s_name_key]
                    for k, v in safe_s_payload.items():
                        if v is not None and str(v).strip() != "":
                            setattr(suspect_obj, k, v)
                    db.flush()
                else:
                    suspect_obj = SuspectModel(**safe_s_payload)
                    db.add(suspect_obj)
                    db.flush()
                    newly_created_suspects += 1

                _save_suspect_app_if_present(
                    db,
                    AppModel,
                    new_record,
                    suspect_obj,
                    s,
                    active_sig,
                )

        if linked_suspect_count > 0 and hasattr(new_record, 'suspects'):
            total_now = linked_suspect_count + newly_created_suspects
            new_record.suspects = max(int(new_record.suspects or 0), total_now)

        ExhibitModel = get_model_safe('Impounded_Exhibits', 'Exhibits', 'impounded_exhibits')
        if ExhibitModel and hasattr(new_record, 'id'):
            for ex in exhibits_data:
                valid_ex_cols = [c.key for c in ExhibitModel.__table__.columns]
                ex_payload = {
                    "category": ex.get('category', 'GENERAL PROPERTY'),
                    "type_make": ex.get('type_make', 'UNKNOWN'),
                    "colour": ex.get('colour'),
                    "case_no": new_record.sd_ref,
                    "reason": ex.get('reason'),
                    "status": ex.get('status', 'UNDER INVESTIGATION'),
                    "assorted_items": ex.get('assorted_items', 'NIL'),
                    "photo_url": ex.get('photo_url'),
                    "reg_no": 'NIL',
                    "unit_responsible": 'CID',
                    "region": new_record.region,
                    "station": new_record.station,
                    "date_impounded": new_record.date,
                    "entered_by": new_record.last_updated_by,
                }
                safe_ex_payload = {k: v for k, v in ex_payload.items() if k in valid_ex_cols}
                db.add(ExhibitModel(**safe_ex_payload))

        # ====================================================================
        # CROSS-CASE SUSPECT EMBEDDING (LINKS NEW CASE INTO EARLIER CASE & REGISTER)
        # ====================================================================
        StatementModel = get_model_safe('Case_Statements', 'CaseStatements')
        SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
        cross_case_embeds = 0
        new_case_notes = []

        for s in suspects_data:
            link_meta = s.get("linked_custody_match")
            if not isinstance(link_meta, dict):
                continue

            matched_ref = str(link_meta.get("reference") or "").strip().upper()
            matched_stn = str(link_meta.get("station") or "").strip().upper()
            matched_status = str(link_meta.get("status") or "IN CUSTODY").strip().upper()
            matched_reg_id = link_meta.get("suspect_register_id")
            transfer_rec = str(link_meta.get("transfer_recommendation") or "").strip()
            s_display_name = str(s.get("name") or link_meta.get("name") or "SUSPECT").strip().upper()

            if not matched_ref:
                continue

            # 1. Embed update into the EARLIER Crime Report (Case A) without overwriting original narrative
            earlier_ref_vars = _ref_match_variants(matched_ref)
            earlier_stn_vars = _station_match_variants(matched_stn)
            earlier_q = db.query(CrimeModel).filter(
                func.upper(func.trim(CrimeModel.sd_ref)).in_(earlier_ref_vars)
            )
            if earlier_stn_vars and hasattr(CrimeModel, "station"):
                earlier_q = earlier_q.filter(
                    func.upper(func.trim(CrimeModel.station)).in_(earlier_stn_vars)
                )
            earlier_report = earlier_q.first()

            embed_summary = (
                f"CROSS-CASE SUSPECT IMPLICATION ({recorded_at_eat}): "
                f"Suspect {s_display_name} (Status: {matched_status} under {matched_ref} @ {matched_stn}) "
                f"has been implicated in a subsequent case: {clean_report_ref} "
                f"({getattr(new_record, 'offence', 'UNSPECIFIED')}) at {clean_report_stn}. "
                f"{transfer_rec} Logged by: {active_sig}."
            )

            if earlier_report and getattr(earlier_report, "id", None) != getattr(new_record, "id", None):
                prev_narr = str(getattr(earlier_report, "narrative", "") or "")
                embed_html = (
                    f"<p><br></p><p><strong style=\"color:#b45309;\">[CROSS-CASE UPDATE — {recorded_at_eat}]:</strong> "
                    f"{html.escape(embed_summary)}</p>"
                )
                earlier_report.narrative = f"{prev_narr}{embed_html}"
                if hasattr(earlier_report, "last_updated_by"):
                    earlier_report.last_updated_by = active_sig

                if StatementModel:
                    db.add(StatementModel(
                        report_id=earlier_report.id,
                        statement_category="REFERENCE_UPGRADE",
                        person_name=s_display_name,
                        date_recorded=str(getattr(new_record, "date", now_eat_dt.strftime("%Y-%m-%d"))),
                        time_recorded=str(getattr(new_record, "time", now_eat_dt.strftime("%H:%M"))),
                        place_recorded=clean_report_stn,
                        sd_ref=matched_ref,
                        content=f"CROSS-CASE SUSPECT IMPLICATION\n{embed_summary}",
                        recorded_by=active_sig,
                    ))
                cross_case_embeds += 1

            # 2. Tag existing Suspect Register row (DO NOT create a duplicate detainee in cell headcount)
            if SuspectRegModel and matched_reg_id:
                pk_reg = getattr(SuspectRegModel, "id", getattr(SuspectRegModel, "sn", None))
                reg_row = db.query(SuspectRegModel).filter(pk_reg == int(matched_reg_id)).first() if pk_reg is not None else None
                if reg_row and hasattr(reg_row, "reason_for_detention"):
                    tag_note = f"ALSO IMPLICATED: {getattr(new_record, 'offence', 'CASE')} ({clean_report_ref} @ {clean_report_stn})"
                    curr_reason = str(getattr(reg_row, "reason_for_detention", "") or "").strip()
                    if clean_report_ref not in curr_reason.upper():
                        reg_row.reason_for_detention = f"{curr_reason} | {tag_note}" if curr_reason else tag_note

            new_case_notes.append(
                f"<p><strong style=\"color:#dc2626;\">[KMP CROSS-CASE CUSTODY LINK]:</strong> "
                f"Suspect {html.escape(s_display_name)} matched existing KMP Suspect Register record "
                f"<strong>{html.escape(matched_ref)}</strong> at <strong>{html.escape(matched_stn)}</strong> "
                f"(Status: <strong>{html.escape(matched_status)}</strong>). {html.escape(transfer_rec)}</p>"
            )

        if new_case_notes:
            new_record.narrative = f"{str(getattr(new_record, 'narrative', '') or '')}<p><br></p>{''.join(new_case_notes)}"

        db.commit()
        db.refresh(new_record)
        assigned_id = getattr(new_record, 'id', getattr(new_record, 'sn', 1))


        effective_offence = getattr(new_record, 'offence', data.get('offence'))

        if send_receipt and (normalized_client_phone or client_email_clean):
            background_tasks.add_task(
                send_case_logging_notification,
                case_ref=getattr(new_record, 'sd_ref', data.get('sd_ref', 'N/A')),
                station=getattr(new_record, 'station', data.get('station', 'HQ')),
                region=getattr(new_record, 'region', data.get('region', 'KMP')),
                client_name=client_name_clean or "COMPLAINANT",
                client_phone=normalized_client_phone,
                client_email=client_email_clean,
                statement_text=data.get("complainant_statement") or data.get("statement_text"),
                recorded_by=get_officer_signature(current_user),
                is_complainant=True,
                offence=effective_offence,
                stage="INITIAL_LOGGING",
                recorded_at=recorded_at_eat,
            )

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="REGISTER",
            module="CRIME_REGISTRY",
            target_id=str(assigned_id),
            changes_summary=(
                f"New crime report registered ({ref_mode} mode) for {clean_report_stn} with "
                f"{newly_created_suspects + linked_suspect_count} suspects "
                f"({linked_suspect_count} auto-linked from lockup) and {len(exhibits_data)} exhibits. "
                f"Ref: [{clean_report_ref or 'N/A'}], Date: [{getattr(new_record, 'date', '')}]."
            ),
        )

        return {
            "status": "success",
            "id": assigned_id,
            "sn": assigned_id,
            "sd_ref": getattr(new_record, "sd_ref", data.get("sd_ref")),
            "date": getattr(new_record, "date", data.get("date")),
            "time": getattr(new_record, "time", data.get("time")),
            "ref_mode": ref_mode,
            "auto_linked_suspects": linked_suspect_count,
            "cross_case_embeds": cross_case_embeds,
        }

    except HTTPException as he:
        db.rollback()
        logs_db.rollback()
        raise he
    except IntegrityError:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(
            status_code=400,
            detail=f"Duplicate Rejection: Reference '{data.get('sd_ref')}' already exists for this station.",
        )
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


def _run_case_status_notification_bg(
    report_id: int,
    new_status: str,
    updated_by: str,
    court_hearing_date: str | None = None,
) -> None:
    """Opens an isolated SessionLocal() inside BackgroundTasks after DB commit."""
    async def _runner():
        CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
        if not CrimeModel:
            return

        bg_db = SessionLocal()
        try:
            report = bg_db.query(CrimeModel).filter(CrimeModel.id == report_id).first()
            if not report:
                return

            await send_case_status_notification(
                case_ref=getattr(report, 'sd_ref', None) or getattr(report, 'sdRef', None) or f"SN-{report_id}",
                station=getattr(report, 'station', None) or "HQ",
                region=getattr(report, 'region', None) or "KMP",
                client_name=getattr(report, 'complainant_name', None) or "COMPLAINANT",
                client_phone=getattr(report, 'client_phone', None),
                client_email=getattr(report, 'client_email', None),
                new_status=new_status,
                updated_by=updated_by,
                offence=getattr(report, 'offence', None),
                court_hearing_date=court_hearing_date,
            )
        finally:
            bg_db.close()

    asyncio.run(_runner())


# ====================================================================
# 4. UPDATE CRIME REPORT
# ====================================================================
@router.put("/reports/{sn}")
def update_report(
    sn: int,
    data: dict,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
    SuspectModel = get_model_safe('Suspect_Lockup', 'SuspectLockup', 'suspect_lockup')

    if not CrimeModel:
        raise HTTPException(status_code=500, detail="Crime Reports model not configured.")

    try:
        query_filter = []
        if hasattr(CrimeModel, 'sn'):
            query_filter.append(CrimeModel.sn == sn)
        if hasattr(CrimeModel, 'id'):
            query_filter.append(CrimeModel.id == sn)

        existing_report = db.query(CrimeModel).filter(or_(*query_filter)).first()
        if not existing_report:
            raise HTTPException(status_code=404, detail="Crime Report not found")

        if not verify_record_mutation_clearance(
            current_user,
            str(getattr(existing_report, 'station', '') or '').upper(),
            str(getattr(existing_report, 'region', '') or '').upper(),
        ):
            raise HTTPException(
                status_code=403,
                detail="Jurisdiction Denied: You lack clearance to modify records at this station.",
            )

        previous_status = str(getattr(existing_report, 'status', '') or '').strip().upper()
        incoming_status = str(data.get("status") or previous_status).strip().upper()
        court_hearing_date = str(data.get("court_hearing_date") or "").strip() or None
        notify_flag = bool(data.pop("notify_complainant_on_update", True))
        data.pop("court_hearing_date", None)

        if incoming_status == "FILE SANCTIONED" and not court_hearing_date:
            raise HTTPException(
                status_code=400,
                detail="Date of Court Hearing is required when marking a file as FILE SANCTIONED.",
            )

        suspects_data = data.pop('suspectDetails', None)
        data.pop('sn', None)
        data.pop('id', None)

        is_global_command = _has_global_mutation_clearance(current_user)
        target_station = (data.get("station") or "").strip().upper()
        target_region = (data.get("region") or "").strip().upper()

        can_override_station = bool(target_station) and verify_record_mutation_clearance(
            current_user, target_station, target_region
        )

        if not is_global_command:
            data.pop("region", None)
        if not can_override_station:
            data.pop("station", None)

        if "category" in data and data["category"]:
            existing_report.category = str(data["category"]).strip().upper()
        elif not getattr(existing_report, 'category', None):
            raise HTTPException(status_code=400, detail="Category selection is mandatory.")

        if "client_phone" in data and hasattr(existing_report, "client_phone"):
            raw_phone = data.pop("client_phone")
            existing_report.client_phone = (
                normalize_international_phone(raw_phone)
                or (str(raw_phone).strip() if raw_phone else None)
            )
        else:
            data.pop("client_phone", None)

        if "client_email" in data and hasattr(existing_report, "client_email"):
            raw_email = data.pop("client_email")
            existing_report.client_email = str(raw_email).strip() or None
        else:
            data.pop("client_email", None)

        for key, value in data.items():
            if key != 'category' and hasattr(existing_report, key):
                setattr(existing_report, key, value)

        if incoming_status and hasattr(existing_report, 'status'):
            existing_report.status = incoming_status

        if hasattr(existing_report, "court_hearing_date"):
            existing_report.court_hearing_date = court_hearing_date if incoming_status == "FILE SANCTIONED" else None

        officer_sig = get_officer_signature(current_user)
        if hasattr(existing_report, 'last_updated_by'):
            existing_report.last_updated_by = officer_sig

        AppModel = get_model_safe('PrisonerPropertyAPP', 'Prisoner_Property_APP')
        active_sig = _resolve_active_officer_sig(current_user)
        clean_report_ref = str(getattr(existing_report, 'sd_ref', '') or '').strip().upper()
        clean_report_stn = str(getattr(existing_report, 'station', '') or '').strip().upper()

        if SuspectModel and hasattr(existing_report, 'id') and suspects_data is not None:

            report_pk = existing_report.id
            db.query(SuspectModel).filter(SuspectModel.report_id == report_pk).delete()

            for s in suspects_data:
                valid_s_cols = [c.key for c in SuspectModel.__table__.columns]

                raw_age = s.get('age')
                parsed_age = None
                if raw_age is not None and str(raw_age).strip() != "":
                    digits_only = re.sub(r'\D', '', str(raw_age))
                    parsed_age = int(digits_only) if digits_only else None

                s_payload = {
                    "report_id": report_pk,
                    "sd_ref": clean_report_ref,
                    "station": clean_report_stn,
                    "name": s.get('name'),
                    "sex": s.get('sex'),
                    "age": parsed_age,
                    "tribe": s.get('tribe'),
                    "nationality": s.get('nationality'),
                    "residence": s.get('residence'),
                    "contact": s.get('contact'),
                    "mental_health_status": s.get('mental_health_status'),
                    "photo_url": s.get('photo_url'),
                }
                safe_s_payload = {k: v for k, v in s_payload.items() if k in valid_s_cols}
                suspect_obj = SuspectModel(**safe_s_payload)
                db.add(suspect_obj)
                db.flush()
                _save_suspect_app_if_present(
                    db,
                    AppModel,
                    existing_report,
                    suspect_obj,
                    s,
                    active_sig,
                )

        db.commit()
        db.refresh(existing_report)

        if notify_flag and (incoming_status != previous_status or incoming_status == "FILE SANCTIONED"):
            background_tasks.add_task(
                _run_case_status_notification_bg,
                existing_report.id,
                incoming_status,
                officer_sig,
                court_hearing_date,
            )

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="CRIME_REGISTRY",
            target_id=str(sn),
            changes_summary=f"Crime report record modified. SD Ref: [{getattr(existing_report, 'sd_ref', 'N/A')}], Status: [{incoming_status}], Category: [{getattr(existing_report, 'category', 'GENERAL')}].",
        )

        return {"status": "success"}
    except HTTPException:
        db.rollback()
        logs_db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=str(e))

# ====================================================================
# 5. CONSOLIDATED LEDGER ENDPOINT
# ====================================================================
@router.get("/reports/consolidated-ledger")
def get_consolidated_ledger(
    start_date: Optional[str] = Query(default=None), 
    end_date: Optional[str] = Query(default=None), 
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports', 'Reports', 'reports')
        StatsModel = get_model_safe('Operational_Statistics', 'OperationalStatistics', 'OperationalStats', 'operational_stats', 'Stats', 'stats')
        StoryModel = get_model_safe('Success_Stories', 'SuccessStories', 'success_stories', 'Stories', 'stories')
        SuspectModel = get_model_safe('Suspect_Lockup', 'SuspectLockup', 'suspect_lockup')
        NomModel = get_model_safe('Nominal_Roll', 'NominalRoll', 'Users', 'nominal_roll')
        ExhibitModel = get_model_safe('Impounded_Exhibits', 'Exhibits', 'impounded_exhibits')
        
        crimes_data = []
        if CrimeModel:
            q_crimes = db.query(CrimeModel)
            q_crimes = apply_opsec_scope(current_user, q_crimes, CrimeModel)
            offence_col = getattr(CrimeModel, 'offence', None)
            pk_col = getattr(CrimeModel, 'sn', getattr(CrimeModel, 'id', None))
            
            if offence_col is not None and pk_col is not None:
                q_crimes = q_crimes.order_by(offence_col.asc(), pk_col.desc())
            
            all_crimes = q_crimes.all()
            crime_ids = [getattr(c, 'id') for c in all_crimes if hasattr(c, 'id') and getattr(c, 'id') is not None]
            suspects_by_crime = {}
            if SuspectModel and crime_ids and hasattr(SuspectModel, 'report_id'):
                for s in db.query(SuspectModel).filter(SuspectModel.report_id.in_(crime_ids)).all():
                    suspects_by_crime.setdefault(s.report_id, []).append(clean_model_dict(s))

            for c in all_crimes:
                c_dict = clean_model_dict(c)
                c_dict['offence'] = str(c_dict.get('offence', 'GENERAL CRIME')).strip().upper()
                c_dict['category'] = str(c_dict.get('category', 'GENERAL CRIMES')).strip().upper()
                if SuspectModel and hasattr(c, 'id'):
                    c_dict['suspectDetails'] = suspects_by_crime.get(c.id, [])
                
                parsed_c = parse_crime_incident_backend(c_dict['offence'], c_dict.get('narrative'))
                c_dict['parsedSuspects'] = parsed_c['parsedSuspects']
                c_dict['parsedRecoveries'] = parsed_c['parsedRecoveries']
                
                crimes_data.append(c_dict)

        stories_data = []
        if StoryModel:
            q_stories = db.query(StoryModel)
            q_stories = apply_opsec_scope(current_user, q_stories, StoryModel)
            for st in q_stories.all():
                st_dict = clean_model_dict(st)
                st_dict['category'] = str(st_dict.get('category', 'GENERAL CRIMES')).strip().upper()
                stories_data.append(st_dict)

        exhibits_data = []
        if ExhibitModel:
            q_ex = db.query(ExhibitModel)
            q_ex = apply_opsec_scope(current_user, q_ex, ExhibitModel)
            ex_map = {}
            for ex in q_ex.all():
                cat = str(getattr(ex, 'category', 'GENERAL') or 'GENERAL').upper()
                reg = str(getattr(ex, 'region', 'KMP GENERAL') or 'KMP GENERAL').upper()
                div = str(getattr(ex, 'division', getattr(ex, 'station', 'N/A')) or 'N/A').upper()
                stn = str(getattr(ex, 'station', 'N/A') or 'N/A').upper()
                status = str(getattr(ex, 'status', 'IMPOUNDED') or 'IMPOUNDED').upper()
                key = (cat, reg, div, stn, status)
                ex_map[key] = ex_map.get(key, 0) + 1
            
            for k, total in ex_map.items():
                exhibits_data.append({
                    "category": k[0], "region": k[1], "division": k[2], "station": k[3], "status": k[4], "total": total
                })

        stats_data = [clean_model_dict(s) for s in db.query(StatsModel).all()] if StatsModel else []
        nom_data = [clean_model_dict(n) for n in db.query(NomModel).all()] if NomModel else []

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="VIEW",
            module="CONSOLIDATED_LEDGER",
            target_id="MASTER_SUMMARY",
            changes_summary=f"Officer accessed heavy-lift backend Consolidated Operations & Crime Ledger."
        )

        return {
            "status": "success",
            "crimes": crimes_data,
            "statistics": stats_data,
            "stories": stories_data,
            "exhibits_summary": exhibits_data,
            "manpower": nom_data
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Consolidated ledger compilation error: {str(e)}")


# ====================================================================
# 6. ADD STATEMENT TO CASE FILE
# ====================================================================
@router.post("/reports/{sn}/statements")
def add_case_statement(
    sn: int,
    payload: StatementPayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    clean_category = payload.statement_category.strip().upper()
    if clean_category not in ALLOWED_STATEMENT_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid statement category: {payload.statement_category}")

    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports')
    StatementModel = get_model_safe('Case_Statements', 'CaseStatements')

    if not StatementModel or not CrimeModel:
        raise HTTPException(status_code=500, detail="Database models not configured.")

    query_filter = []
    if hasattr(CrimeModel, 'sn'):
        query_filter.append(CrimeModel.sn == sn)
    if hasattr(CrimeModel, 'id'):
        query_filter.append(CrimeModel.id == sn)

    report = db.query(CrimeModel).filter(or_(*query_filter)).first()
    if not report:
        raise HTTPException(status_code=404, detail="Crime report not found.")

    # 🟢 STRICT OPSEC JURISDICTION CHECK
    if not verify_record_mutation_clearance(current_user, str(report.station).upper(), str(report.region).upper()):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: You lack clearance to modify records at this station.")

    try:
        new_statement = StatementModel(
            report_id=report.id,
            statement_category=clean_category,
            person_name=payload.person_name.strip().upper(),
            date_recorded=payload.date_recorded.strip(),
            time_recorded=payload.time_recorded.strip(),
            place_recorded=payload.place_recorded.strip().upper(),
            sd_ref=payload.sd_ref.strip().upper(),
            content=payload.content,
            recorded_by=get_officer_signature(current_user)
        )

        db.add(new_statement)
        db.commit()
        db.refresh(new_statement)

        stored_phone = (payload.client_phone or getattr(report, 'client_phone', None) or "").strip() or None
        stored_email = (payload.client_email or getattr(report, 'client_email', None) or "").strip() or None
        stored_name = (getattr(report, 'complainant_name', None) or payload.person_name or "COMPLAINANT").strip().upper()

        if clean_category == "COMPLAINANT" and payload.send_client_receipt and (stored_phone or stored_email):
            effective_ref = (payload.sd_ref or getattr(report, 'sd_ref', '') or '').strip().upper()
            effective_offence = payload.offence or getattr(report, 'offence', None)
            background_tasks.add_task(
                send_case_logging_notification,
                case_ref=effective_ref,
                station=str(getattr(report, 'station', payload.place_recorded) or '').upper(),
                region=str(getattr(report, 'region', 'KMP') or '').upper(),
                client_name=stored_name,
                client_phone=stored_phone,
                client_email=stored_email,
                statement_text=payload.content,
                recorded_by=get_officer_signature(current_user),
                is_complainant=True,
                offence=effective_offence,
                stage="STATEMENT_RECORDED",
                next_step=payload.next_step,
            )

        record_neon_activity(
            logs_db=logs_db, fnum=current_user.fnum, action_type="UPDATE", module="CRIME_REGISTRY",
            target_id=str(sn), changes_summary=f"Appended {clean_category} statement for {payload.person_name[:80]} to case file."
        )
        return {"status": "success", "id": new_statement.id, "message": "Statement securely logged to case file."}
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save statement: {str(e)}")

# ====================================================================
# 6B. UPLOAD TYPED STATEMENT (.DOCX) TO CASE FILE
# ====================================================================
@router.post("/reports/{sn}/statements/upload-docx")
async def upload_case_statement_docx(
    request: Request,
    background_tasks: BackgroundTasks,
    sn: int,
    statement_category: str = Form(...),
    person_name: str = Form(...),
    date_recorded: str = Form(...),
    time_recorded: str = Form(...),
    place_recorded: str = Form(...),
    sd_ref: str = Form(...),
    offence: Optional[str] = Form(default=None),
    client_phone: Optional[str] = Form(default=None),
    client_email: Optional[str] = Form(default=None),
    send_client_receipt: bool = Form(default=True),
    next_step: Optional[str] = Form(default="AWAITING FURTHER POLICE INVESTIGATION"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    if not file or not file.filename or not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=400, detail="Only typed Microsoft Word (.docx) files are accepted.")

    clean_category = statement_category.strip().upper()
    if clean_category not in ALLOWED_STATEMENT_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid statement category: {statement_category}")

    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports')
    StatementModel = get_model_safe('Case_Statements', 'CaseStatements')
    if not StatementModel or not CrimeModel:
        raise HTTPException(status_code=500, detail="Database models not configured.")

    query_filter = []
    if hasattr(CrimeModel, 'sn'): query_filter.append(CrimeModel.sn == sn)
    if hasattr(CrimeModel, 'id'): query_filter.append(CrimeModel.id == sn)

    report = db.query(CrimeModel).filter(or_(*query_filter)).first()
    if not report:
        raise HTTPException(status_code=404, detail="Crime report not found.")

    if not verify_record_mutation_clearance(current_user, str(report.station).upper(), str(report.region).upper()):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: You lack clearance to modify records at this station.")

    try:
        import docx
        file_bytes = await file.read()
        doc = docx.Document(io.BytesIO(file_bytes))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        extracted_text = "\n\n".join(paragraphs)

        if not extracted_text:
            raise HTTPException(status_code=400, detail="The uploaded .docx file contains no readable text.")

        # Archive original .docx in S3 (if configured)
        archived_url = None
        if BUCKET_NAME:
            try:
                safe_ref = re.sub(r'[^A-Za-z0-9]+', '_', sd_ref.strip()).strip('_')
                s3_key = f"statements/{safe_ref}_{uuid.uuid4().hex[:8]}.docx"
                s3_client.put_object(
                    Bucket=BUCKET_NAME,
                    Key=s3_key,
                    Body=file_bytes,
                    ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ServerSideEncryption="AES256"
                )
                archived_url = f"https://{BUCKET_NAME}.s3.{os.getenv('AWS_REGION')}.amazonaws.com/{s3_key}"
            except Exception as s3_err:
                print(f"⚠️ S3 Statement Archive notice: {s3_err}")

        final_content = extracted_text
        if archived_url:
            final_content += f"\n\n[ORIGINAL DOCX ARCHIVED: {file.filename}]"

        new_statement = StatementModel(
            report_id=report.id,
            statement_category=clean_category,
            person_name=person_name.strip().upper(),
            date_recorded=date_recorded.strip(),
            time_recorded=time_recorded.strip(),
            place_recorded=place_recorded.strip().upper(),
            sd_ref=sd_ref.strip().upper(),
            content=final_content,
            recorded_by=get_officer_signature(current_user)
        )

        db.add(new_statement)
        db.commit()
        db.refresh(new_statement)

        stored_phone = (client_phone or getattr(report, 'client_phone', None) or "").strip() or None
        stored_email = (client_email or getattr(report, 'client_email', None) or "").strip() or None
        stored_name = (getattr(report, 'complainant_name', None) or person_name or "COMPLAINANT").strip().upper()

        if clean_category == "COMPLAINANT" and send_client_receipt and (stored_phone or stored_email):
            effective_ref = (sd_ref or getattr(report, 'sd_ref', '') or '').strip().upper()
            effective_offence = offence or getattr(report, 'offence', None)
            background_tasks.add_task(
                send_case_logging_notification,
                case_ref=effective_ref,
                station=str(getattr(report, 'station', place_recorded) or '').upper(),
                region=str(getattr(report, 'region', 'KMP') or '').upper(),
                client_name=stored_name,
                client_phone=stored_phone,
                client_email=stored_email,
                statement_text=extracted_text,
                recorded_by=get_officer_signature(current_user),
                is_complainant=True,
                offence=effective_offence,
                stage="STATEMENT_RECORDED",
                next_step=next_step,
            )

        request.state.audit_detail = file.filename
        record_neon_activity(
            logs_db=logs_db, fnum=current_user.fnum, action_type="UPLOAD", module="CRIME_REGISTRY",
            target_id=str(sn),
            changes_summary=f"Uploaded .docx {clean_category} statement ({file.filename}) for {person_name[:80]}."
        )
        return {
            "status": "success",
            "id": new_statement.id,
            "extracted_chars": len(extracted_text),
            "archived_url": archived_url,
            "message": "Typed .docx statement extracted and logged to case file."
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to process .docx statement: {str(e)}")

# ====================================================================
# 6C. PARSE HANDWRITTEN STATEMENT (PDF / IMAGE) VIA GEMINI VISION
# ====================================================================
@router.post("/reports/{sn}/statements/parse-handwritten")
async def parse_handwritten_statement(
    sn: int,
    file: UploadFile = File(...),
    current_user: models.Users = Depends(get_current_user)
):
    allowed_types = {"application/pdf", "image/jpeg", "image/png", "image/webp"}
    if not file or file.content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="Upload a PDF, JPG, or PNG of the handwritten statement.")

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is not configured.")

    try:
        from google import genai
        from google.genai import types

        file_bytes = await file.read()
        client = genai.Client(api_key=api_key, http_options={'api_version': 'v1'})

        prompt = (
            "Transcribe this handwritten Uganda Police Force statement accurately. "
            "Return ONLY a valid JSON object with these exact keys:\n"
            "{\n"
            '  "statement_category": "COMPLAINANT | WITNESS | SUSPECT | CHARGE AND CAUTION",\n'
            '  "person_name": "Full opening bio line before STATES THAT;",\n'
            '  "date_recorded": "YYYY-MM-DD or as written",\n'
            '  "time_recorded": "e.g. 1720 HRS",\n'
            '  "place_recorded": "e.g. CPS MASINDI",\n'
            '  "sd_ref": "e.g. SD REF: 59/31/03/2025 or CRB NO",\n'
            '  "content": "Full verbatim transcribed narrative across all pages"\n'
            "}\n"
            "Preserve all facts, names, plate numbers, and dates accurately. Do not wrap in markdown."
        )

        candidate_models = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash-lite"]
        response = None
        last_err = None

        gen_config = types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
        )

        for m in candidate_models:
            try:
                response = client.models.generate_content(
                    model=m,
                    contents=[
                        prompt,
                        types.Part.from_bytes(data=file_bytes, mime_type=file.content_type),
                    ],
                    config=gen_config,
                )
                if response and getattr(response, "text", None):
                    break
                response = None
            except Exception as mod_err:
                last_err = mod_err
                response = None
                continue

        if not response:
            raise Exception(f"All Gemini models failed: {last_err}")

        raw_text = (response.text or "").strip()
        raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE | re.DOTALL)
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            # Fallback for unescaped control characters/newlines inside long handwritten narratives
            parsed = json.loads(raw_text, strict=False)

        if not isinstance(parsed, dict):
            raise ValueError("Model returned non-object JSON payload.")

        return {"status": "success", "parsed": parsed}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Handwritten statement parsing failed: {str(e)}")

# ====================================================================
# 7. UPGRADE / MODIFY CASE REFERENCE (SYNCED TO EXHIBITS & INTEROP)
# ====================================================================
@router.put("/reports/{sn}/upgrade-reference")
def upgrade_case_reference(
    sn: int,
    payload: ReferenceUpgradePayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    from services.interop_access import detect_ref_type

    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports')
    StatementModel = get_model_safe('Case_Statements', 'CaseStatements')
    ExhibitModel = get_model_safe('Impounded_Exhibits', 'Exhibits', 'impounded_exhibits')
    InteropLinkModel = get_model_safe('InteropCaseLink')

    query_filter = []
    if hasattr(CrimeModel, 'sn'):
        query_filter.append(CrimeModel.sn == sn)
    if hasattr(CrimeModel, 'id'):
        query_filter.append(CrimeModel.id == sn)

    report = db.query(CrimeModel).filter(or_(*query_filter)).first()
    if not report:
        raise HTTPException(status_code=404, detail="Crime report not found.")

    if not verify_record_mutation_clearance(current_user, str(report.station).upper(), str(report.region).upper()):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: You lack clearance to modify records at this station.")

    old_ref = str(getattr(report, 'sd_ref', getattr(report, 'sdRef', 'UNKNOWN')) or 'UNKNOWN').strip().upper()
    new_ref = payload.new_reference.strip().upper()
    new_ref_type = detect_ref_type(new_ref)
    officer_sig = get_officer_signature(current_user)

    try:
        if hasattr(report, 'sd_ref'): report.sd_ref = new_ref
        if hasattr(report, 'sdRef'): report.sdRef = new_ref
        report.last_updated_by = officer_sig

        if StatementModel:
            transition_log = StatementModel(
                report_id=report.id,
                statement_category="REFERENCE_UPGRADE",
                person_name="SYSTEM DIRECTIVE",
                date_recorded=payload.date_recorded,
                time_recorded=payload.time_recorded,
                place_recorded=str(report.station).upper(),
                sd_ref=new_ref,
                content=f"CASE ESCALATION / TRANSITION:\nOriginal Reference: {old_ref}\nNew Reference: {new_ref}\nReason: {payload.reason.upper()}",
                recorded_by=officer_sig
            )
            db.add(transition_log)

        # 1. Keep Impounded Exhibits linked to the escalated CRB/GEF/DEF/CRR/TAR
        exhibits_synced = 0
        if ExhibitModel and old_ref and old_ref != new_ref:
            old_variants = _sd_ref_variants(old_ref)
            stn_variants = _station_match_variants(report.station)
            ex_q = db.query(ExhibitModel).filter(
                func.upper(func.trim(ExhibitModel.case_no)).in_(old_variants)
            )
            if stn_variants and hasattr(ExhibitModel, "station"):
                ex_q = ex_q.filter(func.upper(func.trim(ExhibitModel.station)).in_(stn_variants))
            for ex in ex_q.all():
                ex.case_no = new_ref
                prev_comment = str(getattr(ex, "comment", "") or "").strip()
                note = f"[REF UPGRADED: {old_ref} -> {new_ref}]"
                if note not in prev_comment:
                    ex.comment = f"{prev_comment} {note}".strip() if prev_comment and prev_comment != "NIL" else note
                exhibits_synced += 1

        # 2. Keep InteropCaseLink intact across escalations (preserve origin_ref, advance current_ref)
        interop_synced = False
        if InteropLinkModel and hasattr(InteropLinkModel, "current_ref"):
            old_variants = _sd_ref_variants(old_ref)
            stn_variants = _station_match_variants(report.station)
            link_conds = []
            if hasattr(InteropLinkModel, "crime_report_id"):
                link_conds.append(InteropLinkModel.crime_report_id == report.id)
            if old_variants:
                link_conds.append(
                    and_(
                        or_(
                            func.upper(InteropLinkModel.current_ref).in_(old_variants),
                            func.upper(InteropLinkModel.kmp_sd_ref).in_(old_variants),
                        ),
                        func.upper(InteropLinkModel.station_name).in_(stn_variants) if stn_variants else True,
                    )
                )
            link = db.query(InteropLinkModel).filter(or_(*link_conds)).first() if link_conds else None
            if link:
                if not getattr(link, "crime_report_id", None):
                    link.crime_report_id = report.id
                if not getattr(link, "origin_ref", None):
                    link.origin_ref = old_ref
                link.current_ref = new_ref
                link.ref_type = new_ref_type
                if new_ref_type == "CRB":
                    link.cid_crb_no = new_ref
                history = list(link.ref_history or [])
                history.append({
                    "from": old_ref,
                    "to": new_ref,
                    "ref_type": new_ref_type,
                    "reason": payload.reason.strip().upper(),
                    "actor_fnum": str(current_user.fnum or "").strip().upper(),
                    "upgraded_at": datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT"),
                })
                link.ref_history = history
                interop_synced = True

        db.commit()

        record_neon_activity(
            logs_db=logs_db, fnum=current_user.fnum, action_type="UPDATE", module="CRIME_REGISTRY",
            target_id=str(sn),
            changes_summary=(
                f"Upgraded case reference from {old_ref} to {new_ref} ({new_ref_type}). "
                f"Synced {exhibits_synced} exhibits, interop_linked={interop_synced}. Reason: {payload.reason}"
            )
        )
        return {
            "status": "success",
            "message": f"Case escalated to {new_ref}",
            "ref_type": new_ref_type,
            "exhibits_synced": exhibits_synced,
            "interop_synced": interop_synced,
        }
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to upgrade reference: {str(e)}")

# ====================================================================
# 8. AES-256 SECURE STATEMENT EXPORT
# ====================================================================
@router.get("/reports/statements/{stmt_id}/export")
def export_statement_secure(
    stmt_id: int,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    import docx
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import qn, nsdecls

    StatementModel = get_model_safe('Case_Statements', 'CaseStatements')
    CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports')

    stmt = db.query(StatementModel).filter(StatementModel.id == stmt_id).first()
    if not stmt:
        raise HTTPException(status_code=404, detail="Statement not found.")

    report = db.query(CrimeModel).filter(CrimeModel.id == stmt.report_id).first()
    if report and not verify_record_mutation_clearance(current_user, str(report.station).upper(), str(report.region).upper()):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: You lack clearance to export records from this station.")

    officer_fnum = (current_user.fnum or "UNKNOWN").strip().upper()
    timestamp_str = datetime.now(pytz.timezone('Africa/Nairobi')).strftime("%Y-%m-%d %H:%M:%S EAT")

    doc = docx.Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.6)
    section.left_margin = Inches(0.55)
    section.right_margin = Inches(0.55)

    # Continuation-page header (Page 2+ displays SD REF / CRB NO automatically)
    section.different_first_page_header_footer = True
    ref_label = stmt.sd_ref if any(k in (stmt.sd_ref or "").upper() for k in ["SD", "CRB", "CRR", "DEF", "GEF", "TAR", "CID"]) else f"SD REF: {stmt.sd_ref}"

    cont_header = section.header
    hp = cont_header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
    hrun = hp.add_run(ref_label.upper())
    hrun.bold = True
    hrun.font.size = Pt(9.5)

    # Minified OPSEC footer on Page 1 & continuation pages
    muted_gray = RGBColor(107, 114, 128)
    for footer_obj, include_page_num in [(section.first_page_footer, False), (section.footer, True)]:
        fp = footer_obj.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.LEFT
        frun = fp.add_run(
            f"KMP-CSDMS | {ref_label.upper()} | Exported by: {get_officer_signature(current_user)} | {timestamp_str}"
        )
        frun.font.size = Pt(7.5)
        frun.font.color.rgb = muted_gray
        if include_page_num:
            fp.add_run("   |   Page ").font.size = Pt(7.5)
            fldSimple = OxmlElement('w:fldSimple')
            fldSimple.set(qn('w:instr'), 'PAGE')
            fp._p.append(fldSimple)

    # 2-Column Layout matching Statement Recording UI (Left Margin Metadata | Right Statement Sheet)
    table = doc.add_table(rows=1, cols=2)
    table.autofit = False

    # Fixed XML border definition (properly quoted w:val="none")
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
        '<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="single" w:sz="6" w:color="9CA3AF"/>'
        '</w:tblBorders>'
    )
    tblPr.append(borders)

    left_cell = table.cell(0, 0)
    right_cell = table.cell(0, 1)
    left_cell.width = Inches(1.75)
    right_cell.width = Inches(5.65)

    # Left Margin: ONLY Date, Time, Place, Ref (no Statement Category, no Notifier/Dispatch text)
    meta_items = [
        ("DATE", stmt.date_recorded),
        ("TIME", stmt.time_recorded),
        ("PLACE", stmt.place_recorded),
        ("REF", ref_label),
    ]
    for idx, (label, val) in enumerate(meta_items):
        p = left_cell.paragraphs[0] if idx == 0 else left_cell.add_paragraph()
        p.paragraph_format.space_before = Pt(2 if idx == 0 else 4)
        p.paragraph_format.space_after = Pt(8)
        r_lbl = p.add_run(f"{label}\n")
        r_lbl.bold = True
        r_lbl.font.size = Pt(8.5)
        r_lbl.font.color.rgb = RGBColor(75, 85, 99)
        r_val = p.add_run(str(val or "N/A").upper())
        r_val.bold = (label == "REF")
        r_val.font.size = Pt(9.5)

    # Right Column: Centered Underlined Heading -> Person Particulars -> Narrative -> Recorded By
    title_p = right_cell.paragraphs[0]
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_p.paragraph_format.left_indent = Inches(0.12)
    title_p.paragraph_format.space_after = Pt(12)
    trun = title_p.add_run(f"STATEMENT OF {str(stmt.statement_category or 'COMPLAINANT').strip().upper()}")
    trun.bold = True
    trun.underline = True
    trun.font.size = Pt(12)

    bio_p = right_cell.add_paragraph()
    bio_p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    bio_p.paragraph_format.left_indent = Inches(0.12)
    bio_p.paragraph_format.space_after = Pt(8)
    bio_run = bio_p.add_run(str(stmt.person_name or "").strip().upper())
    bio_run.bold = True
    bio_run.font.size = Pt(10.5)

    for para_text in (stmt.content or "").split("\n"):
        if para_text.strip():
            bp = right_cell.add_paragraph(para_text.strip())
            bp.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            bp.paragraph_format.left_indent = Inches(0.12)
            bp.paragraph_format.space_after = Pt(6)
            bp.paragraph_format.line_spacing = 1.25
            for run in bp.runs:
                run.font.size = Pt(10.5)



    sig_p = right_cell.add_paragraph()
    sig_p.paragraph_format.left_indent = Inches(0.12)
    sig_p.paragraph_format.space_before = Pt(16)
    sig_run = sig_p.add_run(f"RECORDED BY: {stmt.recorded_by}")
    sig_run.bold = True
    sig_run.font.size = Pt(8.5)
    sig_run.font.color.rgb = muted_gray

    docx_buffer = io.BytesIO()
    doc.save(docx_buffer)
    docx_buffer.seek(0)

    safe_name = re.sub(r'[^A-Za-z0-9]+', '_', (stmt.person_name or 'STATEMENT')).strip('_')[:35]
    safe_ref = re.sub(r'[^A-Za-z0-9]+', '_', (stmt.sd_ref or 'REF')).strip('_')[:30]
    filename = f"STATEMENT_{stmt.statement_category}_{safe_name}_{safe_ref}.docx"

    zip_buffer = io.BytesIO()
    with pyzipper.AESZipFile(zip_buffer, 'w', compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zf:
        zf.setpassword(officer_fnum.encode('utf-8'))
        zf.comment = f"Creator: {officer_fnum} | Subject: Official Statement Export | Timestamp: {timestamp_str}".encode('utf-8')
        zf.writestr(filename, docx_buffer.getvalue())

    zip_buffer.seek(0)
    zip_filename = f"SECURE_STATEMENT_{safe_ref}.zip"

    record_neon_activity(
        logs_db=logs_db, fnum=current_user.fnum, action_type="EXPORT", module="CRIME_REGISTRY",
        target_id=f"STMT_{stmt_id}", changes_summary=f"Exported AES-256 official UPF .docx statement for {stmt.person_name[:80]}."
    )

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename={zip_filename}",
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )

# ====================================================================
# 9. ACKNOWLEDGEMENT OF PRISONER'S PROPERTY (APP) ENDPOINTS
# ====================================================================
@router.get("/app-register")
def list_prisoner_property_app(
    sd_ref: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=200, le=1000),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    AppModel = get_model_safe("PrisonerPropertyAPP", "Prisoner_Property_APP")
    if not AppModel:
        return []

    query = apply_opsec_scope(current_user, db.query(AppModel), AppModel)
    if sd_ref:
        query = query.filter(func.upper(AppModel.sd_ref) == sd_ref.strip().upper())
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                AppModel.suspect_name.ilike(term),
                AppModel.sd_ref.ilike(term),
                AppModel.property_details.ilike(term),
                AppModel.property_tags.ilike(term),
            )
        )

    rows = query.order_by(AppModel.id.desc()).limit(limit).all()
    results = []
    for r in rows:
        d = clean_model_dict(r)
        d["sn"] = d.get("id")
        try:
            d["property_tags"] = json.loads(d.get("property_tags") or "[]")
        except Exception:
            d["property_tags"] = []
        results.append(d)
    return results


@router.post("/reports/{sn}/app")
def create_prisoner_property_app(
    sn: int,
    payload: PrisonerPropertyAPPPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    CrimeModel = get_model_safe("Crime_Reports", "CrimeReports")
    AppModel = get_model_safe("PrisonerPropertyAPP", "Prisoner_Property_APP")
    if not CrimeModel or not AppModel:
        raise HTTPException(status_code=500, detail="APP database model not configured.")

    query_filter = []
    if hasattr(CrimeModel, "sn"):
        query_filter.append(CrimeModel.sn == sn)
    if hasattr(CrimeModel, "id"):
        query_filter.append(CrimeModel.id == sn)

    report = db.query(CrimeModel).filter(or_(*query_filter)).first()
    if not report:
        raise HTTPException(status_code=404, detail="Crime report not found.")

    if not verify_record_mutation_clearance(current_user, str(report.station).upper(), str(report.region).upper()):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied.")

    parsed_age = None
    if payload.age is not None and str(payload.age).strip() != "":
        digits = re.sub(r"\D", "", str(payload.age))
        parsed_age = int(digits) if digits else None

    officer_sig = _resolve_active_officer_sig(current_user)
    new_app = AppModel(
        report_id=report.id,
        suspect_id=payload.suspect_id,
        sd_ref=str(payload.sd_ref or getattr(report, "sd_ref", "") or "").strip().upper(),
        region=str(getattr(report, "region", "") or "").strip().upper(),
        station=str(getattr(report, "station", "") or "").strip().upper(),
        suspect_name=payload.suspect_name.strip().upper(),
        sex=(payload.sex or "").strip().upper() or None,
        age=parsed_age,
        residence=(payload.residence or "").strip().upper() or None,
        nationality=(payload.nationality or "").strip().upper() or None,
        property_tags=json.dumps(payload.property_tags or []),
        property_details=payload.property_details.strip(),
        suspect_sign=(payload.suspect_sign or "").strip().upper() or None,
        officer_sign=(payload.officer_sign or officer_sig).strip().upper(),
        release_sign=(payload.release_sign or "").strip().upper() or None,
        release_status=(payload.release_status or "IN CUSTODY").strip().upper(),
        entered_by=officer_sig,
        created_at=datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT"),
    )
    db.add(new_app)
    db.commit()
    db.refresh(new_app)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="REGISTER",
        module="PRISONER_PROPERTY_APP",
        target_id=str(new_app.id),
        changes_summary=f"Logged APP (SN {new_app.id}) for suspect {new_app.suspect_name} under {new_app.sd_ref}.",
    )

    out = clean_model_dict(new_app)
    out["sn"] = out.get("id")
    out["property_tags"] = payload.property_tags or []
    return out


@router.put("/app-register/{app_id}/sign-release")
def sign_release_prisoner_property(
    app_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AppModel = get_model_safe("PrisonerPropertyAPP", "Prisoner_Property_APP")
    if not AppModel:
        raise HTTPException(status_code=500, detail="APP database model not configured.")

    rec = db.query(AppModel).filter(AppModel.id == app_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="APP record not found.")

    if not verify_record_mutation_clearance(current_user, str(rec.station or "").upper(), str(rec.region or "").upper()):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied.")

    rec.release_sign = str(payload.get("release_sign") or "").strip().upper() or rec.release_sign
    rec.release_status = str(payload.get("release_status") or "RETURNED TO PRISONER").strip().upper()
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="PRISONER_PROPERTY_APP",
        target_id=str(rec.id),
        changes_summary=f"Updated APP SN {rec.id} ({rec.suspect_name}) status to {rec.release_status}.",
    )
    return {"status": "success", "id": rec.id, "release_status": rec.release_status}
