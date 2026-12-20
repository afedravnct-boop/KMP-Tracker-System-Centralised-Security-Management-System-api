# routers/eru_999.py
import io
import json
import re
from datetime import date as dt_date, datetime, timedelta
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import pytz
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import database, models
from app.database import get_logs_db
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1/eru-999", tags=["999 ERU"])

ERU_REPORT_CATEGORIES: List[str] = [
    "ACCIDENT CASUALTY EVACUATION",
    "CRIMINAL ACTIVITY",
    "FIRE",
    "PUBLIC DISORDER",
    "TERRITORIAL SUPPORT",
    "ESCORT DUTY",
    "MEDICAL EVACUATION",
    "FALSE ALARM",
]

REGIONAL_UNITS: Dict[str, List[str]] = {
    "KMP NORTH": [
        "KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI",
        "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA",
    ],
    "KMP EAST": [
        "KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV",
        "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA",
    ],
    "KMP SOUTH": [
        "KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT",
        "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI",
    ],
    "KMP HEADQUARTERS": [
        "KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT",
        "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE",
    ],
    "POLICE HEADQUARTERS": [
        "NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID",
        "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE",
    ],
}


def _eat_now_naive() -> datetime:
    return datetime.now(pytz.timezone("Africa/Nairobi")).replace(tzinfo=None)


def _current_user_dep(
    request: Request,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
):
    import auth as auth_module

    return auth_module.get_current_user(request=request, token=None, db=db, logs_db=logs_db)


def _format_account_actor(user: models.Users) -> str:
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    rank = str(getattr(user, "rank", "") or "").strip().upper()
    name = str(getattr(user, "name", "") or "").strip().upper()
    parts = [p for p in (fnum, rank, name) if p]
    return " ".join(parts) if parts else "999_ERU"


def _parse_user_perms(user: models.Users) -> Dict[str, Any]:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def _can_access_eru_999(user: models.Users) -> bool:
    if not user:
        return False

    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    stn = str(getattr(user, "station", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = _parse_user_perms(user)

    # 1. Principal / Super Admin always has access
    if "A/2408" in fnum or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}:
        return True

    # 2. Respect explicit Admin Users Clearance Matrix overrides (grant or revoke)
    if perms.get("acc_eru_999") is False:
        return False
    if (
        perms.get("acc_eru_999") is True
        or perms.get("eru_999_global") is True
        or perms.get("global_open") is True
        or perms.get("global_observer") is True
    ):
        return True

    # 3. RPCs & Deputy RPCs
    if role in {"RPC", "DEPUTY_RPC", "D_RPC", "DEPUTY COMMANDER"}:
        return True
    if any(kw in pos for kw in ("RPC", "D/RPC", "DEP RPC", "DEPUTY RPC", "REGIONAL COMMANDER", "DEPUTY COMMANDER")):
        return True

    # 4. Commander KMP, Deputy Commander KMP, Admin KMP, Operations KMP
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
        )
    ):
        return True

    # 5. Commander ERU 999 & ERU Regional Personnel
    if any("999" in field or "ERU" in field for field in (role, pos, stn, fnum)):
        return True

    return False


def _is_global_eru_999_user(user: models.Users) -> bool:
    """
    Determines whether the user can view/filter across ALL regions in 999 ERU.
    Recognizes both command tier (Super Admin / KMP HQ Command / Central 999)
    and explicit global clearances granted through Admin Users.
    """
    if not user:
        return False

    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    reg = str(getattr(user, "region", "") or "").strip().upper()
    stn = str(getattr(user, "station", "") or "").strip().upper()
    perms = _parse_user_perms(user)

    # 1. Principal / Super Admins / IGP / DIGP
    if "A/2408" in fnum or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "IGP", "DIGP"}:
        return True

    # 2. Explicit global clearance granted via Admin Users / Clearance Matrix
    if (
        perms.get("eru_999_global") is True
        or perms.get("global_open") is True
        or perms.get("bypass_jurisdiction") is True
        or perms.get("view_global_roster") is True
        or perms.get("global_observer") is True
    ):
        return True

    # 3. Regional Command (RPC / Deputy RPC / Regional Admin) stays scoped to own region
    if role in {"RPC", "DEPUTY_RPC", "D_RPC", "DEPUTY COMMANDER", "REGIONAL_ADMIN"}:
        return False
    if any(kw in pos for kw in ("RPC", "D/RPC", "DEP RPC", "DEPUTY RPC", "REGIONAL COMMANDER")):
        return False

    # 4. KMP HQ Command & Central 999 ERU Command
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

    # 5. Central 999/ERU personnel stationed at KMP HQ or Police HQ
    if reg in {"KMP HEADQUARTERS", "POLICE HEADQUARTERS"} and any(
        "999" in f or "ERU" in f for f in (pos, stn, fnum)
    ):
        return True

    return False


def _enforce_eru_mutation_clearance(user: models.Users) -> None:
    role = str(getattr(user, "role", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = _parse_user_perms(user)

    if "A/2408" in fnum or role == "SUPER_ADMIN" or perms.get("global_open") is True:
        return

    if perms.get("global_observer") is True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Read-Only Observer Restriction: Your account is cleared for global viewing only and cannot create or modify 999 ERU entries.",
        )


def _resolve_eru_region(user: models.Users, requested_region: Optional[str]) -> Optional[str]:
    if _is_global_eru_999_user(user):
        return requested_region
    user_reg = str(getattr(user, "region", "") or "").strip().upper()
    if not user_reg:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Jurisdiction Error: Your account has no assigned region for 999 ERU access.",
        )
    return user_reg


def _require_eru_999_access(user: models.Users) -> None:
    if not _can_access_eru_999(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Clearance Denied: 999 ERU is restricted to ERU Regional Personnel, Commander ERU 999, "
                "KMP Command/Admin/Operations, RPCs/Deputy RPCs, Super Admins, or officers explicitly cleared via Admin Approvals."
            ),
        )


def _normalize_category(raw_cat: Optional[str]) -> str:
    val = str(raw_cat or "").strip().upper()
    if not val:
        return "CRIMINAL ACTIVITY"
    aliases = {
        "ACCIDENT CAUSUALITY EVACUATION": "ACCIDENT CASUALTY EVACUATION",
        "ACCIDENT CASUALITY EVACUATION": "ACCIDENT CASUALTY EVACUATION",
        "ACCIDENT EVACUATION": "ACCIDENT CASUALTY EVACUATION",
    }
    val = aliases.get(val, val)
    return val if val in ERU_REPORT_CATEGORIES else val


def normalize_actual_time(raw_val: Optional[str]) -> str:
    txt = str(raw_val or "").strip().upper()
    if not txt:
        return ""
    cleaned = re.sub(r"\s*(HRS|HR|H)\s*$", "", txt).replace(":", "").strip()
    if cleaned.isdigit() and len(cleaned) in (3, 4):
        padded = cleaned.zfill(4)
        hh, mm = int(padded[:2]), int(padded[2:])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return f"{hh:02d}{mm:02d}hrs"
    return txt.lower() if txt.endswith("HRS") else txt


def _parse_minutes_from_time(raw_val: Optional[str]) -> Optional[int]:
    txt = str(raw_val or "").strip().upper()
    if not txt:
        return None
    cleaned = re.sub(r"\s*(HRS|HR|H)\s*$", "", txt).replace(":", "").strip()
    if not cleaned.isdigit() or len(cleaned) not in (3, 4):
        return None
    padded = cleaned.zfill(4)
    hh, mm = int(padded[:2]), int(padded[2:])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh * 60 + mm


def calculate_response_minutes(reported_time: Optional[str], arrival_time: Optional[str]) -> Optional[int]:
    rep_min = _parse_minutes_from_time(reported_time)
    arr_min = _parse_minutes_from_time(arrival_time)
    if rep_min is None or arr_min is None:
        return None
    diff = arr_min - rep_min
    if diff < 0:
        diff += 1440  # Handles overnight wrap past 0000hrs
    return diff


def format_response_display(response_time: Optional[str], response_minutes: Optional[int]) -> str:
    actual = str(response_time or "").strip()
    if response_minutes is not None and actual:
        unit_lbl = "min" if response_minutes == 1 else "mins"
        return f"{actual} ({response_minutes} {unit_lbl})"
    if response_minutes is not None:
        return f"{response_minutes} mins"
    return actual


def _parse_any_date(raw: Optional[str]) -> Optional[dt_date]:
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _derive_next_eru_ref(db: Session, region: str, unit: str, date_dmy: str) -> str:
    clean_date = date_dmy if re.match(r"^\d{2}/\d{2}/\d{4}$", date_dmy) else _eat_now_naive().strftime("%d/%m/%Y")
    reg_code = re.sub(r"[^A-Z0-9]+", "-", (region or "KMP").strip().upper()).strip("-") or "KMP"
    unit_code = re.sub(r"[^A-Z0-9]+", "-", (unit or "999").strip().upper()).strip("-") or "999"

    count_today = (
        db.query(func.count(models.Eru999Incident.id))
        .filter(models.Eru999Incident.date == clean_date)
        .scalar()
        or 0
    )
    serial = str(int(count_today) + 1).zfill(3)
    return f"999-ERU/{reg_code}/{unit_code}/{serial}/{clean_date}"


class Eru999Create(BaseModel):
    date: Optional[str] = None
    time_of_reporting: str
    eru_ref: Optional[str] = None
    category: str = "CRIMINAL ACTIVITY"
    incident: str
    place_location: str
    response_time: str  # Actual time e.g. 1335hrs
    action_taken: str
    responsible_officer: str
    region: Optional[str] = "KMP HEADQUARTERS"
    unit: Optional[str] = None
    patrol_vehicle: Optional[str] = None


class Eru999Update(BaseModel):
    date: Optional[str] = None
    time_of_reporting: Optional[str] = None
    eru_ref: Optional[str] = None
    category: Optional[str] = None
    incident: Optional[str] = None
    place_location: Optional[str] = None
    response_time: Optional[str] = None
    action_taken: Optional[str] = None
    responsible_officer: Optional[str] = None
    region: Optional[str] = None
    unit: Optional[str] = None
    patrol_vehicle: Optional[str] = None


def _filter_eru_rows(
    db: Session,
    region: Optional[str] = None,
    unit: Optional[str] = None,
    category: Optional[str] = None,
    period: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
) -> List[models.Eru999Incident]:
    q = db.query(models.Eru999Incident)

    reg_clean = str(region or "").strip().upper()
    unit_clean = str(unit or "").strip().upper()
    cat_clean = str(category or "").strip().upper()

    if reg_clean and reg_clean not in ("ALL", "ALL REGIONS"):
        q = q.filter(func.upper(models.Eru999Incident.region) == reg_clean)

    if unit_clean and unit_clean not in ("ALL", "ALL UNITS", "ALL STATIONS"):
        q = q.filter(func.upper(models.Eru999Incident.unit) == unit_clean)

    if cat_clean and cat_clean not in ("ALL", "ALL CATEGORIES") and hasattr(models.Eru999Incident, "category"):
        q = q.filter(func.upper(models.Eru999Incident.category) == _normalize_category(cat_clean))

    rows = q.order_by(models.Eru999Incident.id.desc()).limit(3000).all()

    today = _eat_now_naive().date()
    d_from = _parse_any_date(date_from)
    d_to = _parse_any_date(date_to)
    p_key = str(period or "").strip().upper()

    if not d_from and not d_to and p_key and p_key != "ALL":
        if p_key == "TODAY":
            d_from, d_to = today, today
        elif p_key == "YESTERDAY":
            d_from = d_to = today - timedelta(days=1)
        elif p_key in ("7_DAYS", "WEEK"):
            d_from, d_to = today - timedelta(days=6), today
        elif p_key in ("30_DAYS", "MONTH"):
            d_from, d_to = today - timedelta(days=29), today
        elif p_key in ("90_DAYS", "QUARTER"):
            d_from, d_to = today - timedelta(days=89), today
        elif p_key in ("1_YEAR", "365_DAYS"):
            d_from, d_to = today - timedelta(days=365), today

    search_q = str(search or "").strip().upper()
    out: List[models.Eru999Incident] = []

    for r in rows:
        rec_dt = _parse_any_date(r.date) or (r.created_at.date() if getattr(r, "created_at", None) else None)
        if rec_dt:
            if d_from and rec_dt < d_from:
                continue
            if d_to and rec_dt > d_to:
                continue

        if search_q:
            hay = " ".join([
                str(r.date or ""),
                str(r.time_of_reporting or ""),
                str(r.eru_ref or ""),
                str(getattr(r, "category", "") or ""),
                str(r.incident or ""),
                str(r.place_location or ""),
                str(r.response_time or ""),
                str(r.action_taken or ""),
                str(r.responsible_officer or ""),
                str(r.region or ""),
                str(r.unit or ""),
                str(getattr(r, "entered_by", "") or r.recorded_by or ""),
            ]).upper()
            if search_q not in hay:
                continue

        out.append(r)

    return out


def _serialize_eru_row(row: models.Eru999Incident, sn_index: int) -> Dict[str, Any]:
    rep_str = str(row.time_of_reporting or "").strip()
    arr_str = str(row.response_time or "").strip()
    mins = row.response_minutes if row.response_minutes is not None else calculate_response_minutes(rep_str, arr_str)
    entered_by_val = getattr(row, "entered_by", None) or row.recorded_by or ""
    return {
        "id": row.id,
        "sn": row.sn or sn_index,
        "date": row.date,
        "time_of_reporting": rep_str,
        "eru_ref": row.eru_ref,
        "category": _normalize_category(getattr(row, "category", None)),
        "incident": row.incident,
        "place_location": row.place_location,
        "response_time": arr_str,
        "response_minutes": mins,
        "response_time_display": format_response_display(arr_str, mins),
        "action_taken": row.action_taken,
        "responsible_officer": row.responsible_officer,
        "region": row.region or "",
        "unit": row.unit or "",
        "patrol_vehicle": row.patrol_vehicle or "",
        "recorded_by": row.recorded_by or "",
        "entered_by": entered_by_val,
        "last_updated_by": getattr(row, "last_updated_by", None) or "",
        "created_at": row.created_at.isoformat() if getattr(row, "created_at", None) else None,
        "updated_at": row.updated_at.isoformat() if getattr(row, "updated_at", None) else None,
    }


@router.get("/units")
def get_999_regional_units(current_user: models.Users = Depends(_current_user_dep)):
    _require_eru_999_access(current_user)
    is_global = _is_global_eru_999_user(current_user)

    if is_global:
        units_map = REGIONAL_UNITS
        scoped_region = None
    else:
        scoped_region = _resolve_eru_region(current_user, None)
        units_map = {scoped_region: REGIONAL_UNITS.get(scoped_region, [scoped_region])}

    return {
        "is_global": is_global,
        "scoped_region": scoped_region,
        "regions": list(units_map.keys()),
        "units_by_region": units_map,
        "categories": ERU_REPORT_CATEGORIES,
    }


@router.get("/next-ref")
def get_next_eru_reference(
    date: Optional[str] = Query(default=None),
    region: Optional[str] = Query(default="KMP HEADQUARTERS"),
    unit: Optional[str] = Query(default="999"),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_eru_999_access(current_user)
    scoped_reg = _resolve_eru_region(current_user, region) or "KMP HEADQUARTERS"
    clean_date = (date or _eat_now_naive().strftime("%d/%m/%Y")).strip()
    return {
        "eru_ref": _derive_next_eru_ref(db, scoped_reg, unit or "999", clean_date),
        "date": clean_date,
    }


@router.get("/metrics")
def get_999_eru_metrics(
    region: Optional[str] = Query(default=None),
    unit: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="30_DAYS"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_eru_999_access(current_user)
    scoped_region = _resolve_eru_region(current_user, region)
    rows = _filter_eru_rows(
        db,
        region=scoped_region,
        unit=unit,
        category=category,
        period=period,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )
    today_str = _eat_now_naive().strftime("%d/%m/%Y")

    durations: List[int] = []
    category_counts: Dict[str, int] = {c: 0 for c in ERU_REPORT_CATEGORIES}
    today_count = 0

    for r in rows:
        if str(r.date or "").strip() == today_str:
            today_count += 1
        cat_val = _normalize_category(getattr(r, "category", None))
        category_counts[cat_val] = category_counts.get(cat_val, 0) + 1

        mins = r.response_minutes if r.response_minutes is not None else calculate_response_minutes(r.time_of_reporting, r.response_time)
        if mins is not None:
            durations.append(int(mins))

    avg_mins = round(sum(durations) / len(durations), 1) if durations else 0
    fastest_mins = min(durations) if durations else 0

    return {
        "total_incidents": len(rows),
        "today_incidents": today_count,
        "crime_scene_dispatches": category_counts.get("CRIMINAL ACTIVITY", 0),
        "accident_scene_dispatches": category_counts.get("ACCIDENT CASUALTY EVACUATION", 0),
        "false_alarms": category_counts.get("FALSE ALARM", 0),
        "avg_response_minutes": avg_mins,
        "fastest_response_minutes": fastest_mins,
        "by_category": category_counts,
    }


@router.get("/incidents")
def list_999_eru_incidents(
    region: Optional[str] = Query(default=None),
    unit: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="30_DAYS"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_eru_999_access(current_user)
    scoped_region = _resolve_eru_region(current_user, region)
    rows = _filter_eru_rows(
        db,
        region=scoped_region,
        unit=unit,
        category=category,
        period=period,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )
    return [_serialize_eru_row(r, idx + 1) for idx, r in enumerate(rows)]


@router.post("/incidents", status_code=status.HTTP_201_CREATED)
def create_999_eru_incident(
    payload: Eru999Create,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_eru_999_access(current_user)
    _enforce_eru_mutation_clearance(current_user)

    clean_date = str(payload.date or _eat_now_naive().strftime("%d/%m/%Y")).strip()
    rep_actual = normalize_actual_time(payload.time_of_reporting)
    arr_actual = normalize_actual_time(payload.response_time)

    if not rep_actual or not arr_actual:
        raise HTTPException(
            status_code=400,
            detail="Both Time of Reporting Incident and Response Time (actual arrival time, e.g. 1335hrs) are required.",
        )

    if not str(payload.incident or "").strip() or not str(payload.place_location or "").strip():
        raise HTTPException(status_code=400, detail="Incident and Place/Location are required.")

    if not str(payload.action_taken or "").strip() or not str(payload.responsible_officer or "").strip():
        raise HTTPException(status_code=400, detail="Action Taken and Responsible Officer are required.")

    is_global = _is_global_eru_999_user(current_user)
    if is_global:
        reg_val = str(payload.region or current_user.region or "KMP HEADQUARTERS").strip().upper()
    else:
        user_reg = _resolve_eru_region(current_user, None)
        requested_reg = str(payload.region or "").strip().upper()
        if requested_reg and requested_reg not in {"ALL", "ALL REGIONS", user_reg}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Jurisdiction Denied: You can only log 999 ERU incidents within {user_reg}.",
            )
        reg_val = user_reg

    unit_val = str(payload.unit or current_user.station or "999 CENTRAL").strip().upper()
    cat_val = _normalize_category(payload.category)
    ref_val = str(payload.eru_ref or "").strip().upper() or _derive_next_eru_ref(db, reg_val, unit_val, clean_date)

    calc_mins = calculate_response_minutes(rep_actual, arr_actual)
    next_sn = (db.query(func.coalesce(func.max(models.Eru999Incident.sn), 0)).scalar() or 0) + 1

    actor_label = _format_account_actor(current_user)
    fnum_upper = str(getattr(current_user, "fnum", "") or "999_ERU").strip().upper()

    entry = models.Eru999Incident(
        sn=int(next_sn),
        date=clean_date,
        time_of_reporting=rep_actual,
        eru_ref=ref_val,
        category=cat_val,
        incident=str(payload.incident).strip(),
        place_location=str(payload.place_location).strip(),
        response_time=arr_actual,
        response_minutes=calc_mins,
        action_taken=str(payload.action_taken).strip(),
        responsible_officer=str(payload.responsible_officer).strip(),
        region=reg_val,
        unit=unit_val,
        patrol_vehicle=str(payload.patrol_vehicle or "").strip().upper() or None,
        recorded_by=fnum_upper,
        entered_by=actor_label,
        last_updated_by=actor_label,
    )

    try:
        db.add(entry)
        db.commit()
        db.refresh(entry)

        record_neon_activity(
            logs_db=logs_db,
            fnum=fnum_upper,
            action_type="REGISTER",
            module="ERU_999",
            target_id=ref_val,
            changes_summary=f"{actor_label} logged 999 ERU [{cat_val}] incident ({ref_val}) at {payload.place_location}.",
        )
        return _serialize_eru_row(entry, int(next_sn))
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save 999 ERU entry: {str(exc)}")


@router.put("/incidents/{incident_id}")
def update_999_eru_incident(
    incident_id: int,
    payload: Eru999Update,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_eru_999_access(current_user)
    _enforce_eru_mutation_clearance(current_user)

    entry = db.query(models.Eru999Incident).filter(models.Eru999Incident.id == incident_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="999 ERU incident record not found.")

    if not _is_global_eru_999_user(current_user):
        user_reg = _resolve_eru_region(current_user, None)
        if str(entry.region or "").strip().upper() != user_reg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Jurisdiction Denied: You can only modify 999 ERU incidents belonging to {user_reg}.",
            )
        if payload.region is not None and str(payload.region).strip().upper() != user_reg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Jurisdiction Denied: Cannot reassign incident outside {user_reg}.",
            )

    old_category = getattr(entry, "category", "CRIMINAL ACTIVITY")

    if payload.date is not None and str(payload.date).strip():
        entry.date = str(payload.date).strip()
    if payload.eru_ref is not None and str(payload.eru_ref).strip():
        entry.eru_ref = str(payload.eru_ref).strip().upper()
    if payload.category is not None:
        entry.category = _normalize_category(payload.category)
    if payload.incident is not None and str(payload.incident).strip():
        entry.incident = str(payload.incident).strip()
    if payload.place_location is not None and str(payload.place_location).strip():
        entry.place_location = str(payload.place_location).strip()
    if payload.action_taken is not None and str(payload.action_taken).strip():
        entry.action_taken = str(payload.action_taken).strip()
    if payload.responsible_officer is not None and str(payload.responsible_officer).strip():
        entry.responsible_officer = str(payload.responsible_officer).strip()
    if payload.region is not None and str(payload.region).strip():
        entry.region = str(payload.region).strip().upper()
    if payload.unit is not None and str(payload.unit).strip():
        entry.unit = str(payload.unit).strip().upper()
    if payload.patrol_vehicle is not None:
        entry.patrol_vehicle = str(payload.patrol_vehicle).strip().upper() or None

    if payload.time_of_reporting is not None and str(payload.time_of_reporting).strip():
        entry.time_of_reporting = normalize_actual_time(payload.time_of_reporting)
    if payload.response_time is not None and str(payload.response_time).strip():
        entry.response_time = normalize_actual_time(payload.response_time)

    entry.response_minutes = calculate_response_minutes(entry.time_of_reporting, entry.response_time)

    actor_label = _format_account_actor(current_user)
    fnum_upper = str(getattr(current_user, "fnum", "") or "999_ERU").strip().upper()
    entry.last_updated_by = actor_label
    entry.updated_at = _eat_now_naive()

    try:
        db.commit()
        db.refresh(entry)

        record_neon_activity(
            logs_db=logs_db,
            fnum=fnum_upper,
            action_type="UPDATE",
            module="ERU_999",
            target_id=entry.eru_ref,
            changes_summary=(
                f"{actor_label} updated 999 ERU entry ({entry.eru_ref}). "
                f"Category: {old_category} -> {entry.category}."
            ),
        )
        return _serialize_eru_row(entry, entry.sn or entry.id)
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to update 999 ERU entry: {str(exc)}")


@router.get("/export")
def export_999_eru_xlsx(
    region: Optional[str] = Query(default=None),
    unit: Optional[str] = Query(default=None),
    category: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="ALL"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_eru_999_access(current_user)
    scoped_region = _resolve_eru_region(current_user, region)
    rows = _filter_eru_rows(
        db,
        region=scoped_region,
        unit=unit,
        category=category,
        period=period,
        date_from=date_from,
        date_to=date_to,
        search=search,
    )

    headers = [
        "SN",
        "DATE",
        "TIME OF REPORTING INCIDENT",
        "ERU REFERENCE",
        "REPORT CATEGORY",
        "INCIDENT",
        "PLACE/LOCATION",
        "RESPONSE TIME",
        "ACTION TAKEN",
        "RESPONSIBLE OFFICER",
        "ENTERED BY",
        "LAST UPDATED BY",
    ]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "999 ERU"

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for idx, r in enumerate(rows, start=1):
        mins = r.response_minutes if r.response_minutes is not None else calculate_response_minutes(r.time_of_reporting, r.response_time)
        ws.append([
            r.sn or idx,
            r.date or "",
            r.time_of_reporting or "",
            r.eru_ref or "",
            _normalize_category(getattr(r, "category", None)),
            r.incident or "",
            r.place_location or "",
            format_response_display(r.response_time, mins),
            r.action_taken or "",
            r.responsible_officer or "",
            getattr(r, "entered_by", None) or r.recorded_by or "",
            getattr(r, "last_updated_by", None) or "",
        ])
        for col_idx in range(1, len(headers) + 1):
            ws.cell(row=ws.max_row, column=col_idx).alignment = Alignment(vertical="top", wrap_text=True)

    col_widths = {1: 8, 2: 14, 3: 24, 4: 26, 5: 26, 6: 28, 7: 28, 8: 22, 9: 45, 10: 28, 11: 28, 12: 28}
    for c_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(c_idx)].width = width

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    stamp = _eat_now_naive().strftime("%Y%m%d_%H%M")
    filename = f"999_ERU_INCIDENTS_{stamp}.xlsx"

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )
