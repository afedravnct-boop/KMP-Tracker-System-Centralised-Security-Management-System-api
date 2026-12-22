# routers/statistics.py
import io
import os
import json
import re
import traceback
from datetime import datetime, date, timedelta
from decimal import Decimal
from typing import Optional
import pytz
import pyzipper
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1", tags=["Operational Statistics"])

EAT_TZ = pytz.timezone("Africa/Nairobi")

REGIONAL_HIERARCHY = {
    "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
    "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
    "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
    "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE", "FLYING SQUAD", "CRIME INTELLIGENCE"],
    "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
}


class SuspectStatsPayload(BaseModel):
    region: Optional[str] = None
    station: Optional[str] = None
    date: str
    arrested: int = 0
    given_bond: int = 0
    cautioned: int = 0
    pending_court_prev_ops: int = 0
    pending_court_today_ops: int = 0
    taken_to_court_prev_lockup: int = 0
    taken_to_court_today_ops: int = 0
    released: int = 0
    remanded: int = 0
    convicted: int = 0
    last_updated_by: Optional[str] = None


class AccidentStatsPayload(BaseModel):
    region: Optional[str] = None
    station: Optional[str] = None
    date: str
    nature_of_accident: str
    minor: int = 0
    serious: int = 0
    fatal: int = 0
    victims: int = 0
    total: Optional[int] = None
    last_updated_by: Optional[str] = None


class FireStatsPayload(BaseModel):
    region: Optional[str] = None
    station: Optional[str] = None
    date: str
    nature_of_fire: str
    minor_outbreaks: int = 0
    major_disasters: int = 0
    fatal_fires: int = 0
    victims: int = 0
    total: Optional[int] = None
    last_updated_by: Optional[str] = None


class AgricSummaryPayload(BaseModel):
    region: Optional[str] = None
    station: Optional[str] = None
    date: str
    agric_crime_report: str
    number_count: int = 0
    recoveries: int = 0
    status: Optional[str] = None


def now_eat() -> datetime:
    return datetime.now(EAT_TZ).replace(tzinfo=None)


def format_officer_sig(user) -> str:
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    rank = str(getattr(user, "rank", "") or "").strip().upper()
    name = str(getattr(user, "name", "") or "").strip().upper()
    return " ".join(part for part in (fnum, rank, name) if part) or "UNKNOWN COMMANDER"


def get_model_safe(*names):
    for name in names:
        if hasattr(models, name):
            return getattr(models, name)
    return None


def get_record_pk(obj) -> str:
    if not obj:
        return ""
    for attr in ("id", "sn"):
        val = getattr(obj, attr, None)
        if val is not None:
            return str(val)
    return ""


def get_pk_filter(ModelClass, record_id: int):
    filters = []
    if hasattr(ModelClass, "id"):
        filters.append(ModelClass.id == record_id)
    if hasattr(ModelClass, "sn"):
        filters.append(ModelClass.sn == record_id)
    return filters


def safe_log_activity(logs_db: Optional[Session], **kwargs):
    if not logs_db:
        return
    try:
        record_neon_activity(logs_db=logs_db, **kwargs)
    except Exception as log_err:
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"⚠️ Failed to record audit activity in statistics.py: {log_err}")


def clean_row(obj):
    if not obj:
        return {}
    if isinstance(obj, dict):
        d = obj.copy()
    elif hasattr(obj, "__dict__"):
        d = obj.__dict__.copy()
        d.pop("_sa_instance_state", None)
    else:
        return {}
    out = {}
    for k, v in d.items():
        if isinstance(v, (datetime, date)):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = float(v)
        else:
            out[k] = v
    return out


def is_station_eq(a: Optional[str], b: Optional[str]) -> bool:
    sa = (a or "").strip().upper()
    sb = (b or "").strip().upper()
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    ca = re.sub(r"(\s+HEADQUARTERS|\s+HQ)$", "", sa)
    cb = re.sub(r"(\s+HEADQUARTERS|\s+HQ)$", "", sb)
    return ca == cb and len(ca) > 0


def _normalize_station_key(name: Optional[str]) -> str:
    raw = re.sub(r"\s+", " ", str(name or "").strip().upper())
    if not raw:
        return ""
    for suffix in (" CHARGE OFFICE", " POLICE STATION", " POL STN", " P/STN", " STATION"):
        if raw.endswith(suffix):
            raw = raw[:-len(suffix)].strip()
    if raw in ("KIRA", "KIRA DIV", "KIRA DIVISION"):
        return "KIRA DIV"
    return raw


def _assert_no_station_duplicate(
    db: Session,
    ModelClass,
    target_station: str,
    record_date: str,
    module_label: str,
    extra_col_name: Optional[str] = None,
    extra_val: Optional[str] = None,
    exclude_record_id: Optional[int] = None,
):
    """
    Blocks duplicate submissions for the same station + date (+ optional nature/report),
    regardless of whether submitted by a Data Officer, Charge Office Desk, or any other officer.
    """
    if not ModelClass or not target_station or not record_date:
        return

    norm_target = _normalize_station_key(target_station)
    q = db.query(ModelClass).filter(ModelClass.date == record_date)

    if extra_col_name and extra_val is not None and hasattr(ModelClass, extra_col_name):
        q = q.filter(
            func.upper(func.trim(getattr(ModelClass, extra_col_name))) == str(extra_val).strip().upper()
        )

    for rec in q.all():
        if exclude_record_id is not None:
            rec_id = getattr(rec, "id", getattr(rec, "sn", None))
            if rec_id == exclude_record_id:
                continue
        if _normalize_station_key(getattr(rec, "station", "")) == norm_target:
            submitter = getattr(rec, "last_updated_by", None) or "another officer/desk"
            extra_desc = f" ({extra_val})" if extra_val else ""
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Duplicate Blocked: {module_label}{extra_desc} for {norm_target} on {record_date} "
                    f"was already submitted by {submitter}. Do not repeat this entry—use 'Update' if a correction is needed."
                ),
            )


def _resolve_region_for_station(station_key: str, db_region: Optional[str]) -> str:
    reg_clean = str(db_region or "").strip().upper()
    for reg_name, stations in REGIONAL_HIERARCHY.items():
        if station_key in {_normalize_station_key(s) for s in stations}:
            return reg_name
    return reg_clean or "UNASSIGNED"


def _resolve_period_bounds_eat(period: Optional[str], start_date: Optional[str], end_date: Optional[str]):
    today_eat = now_eat().date()
    if start_date or end_date:
        return start_date, end_date
    p = str(period or "").strip().upper()
    if p in ("TODAY", "DAY"):
        d_str = today_eat.isoformat()
        return d_str, d_str
    if p in ("WEEK", "LAST_7_DAYS", "7D", "7DAYS"):
        return (today_eat - timedelta(days=6)).isoformat(), today_eat.isoformat()
    if p in ("MONTH", "LAST_30_DAYS", "30D", "30DAYS"):
        return (today_eat - timedelta(days=29)).isoformat(), today_eat.isoformat()
    return None, None


def _format_short_date_upper(d: date) -> str:
    return d.strftime("%d %b %y").upper()


def _parse_record_date(val) -> Optional[date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    raw = str(val).strip()
    if not raw:
        return None
    iso_head = raw[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(iso_head, fmt).date()
        except ValueError:
            continue
    return None


def _get_week_bounds_and_label(d: date) -> dict:
    week_start = d - timedelta(days=d.weekday())  # Monday
    week_end = week_start + timedelta(days=6)     # Sunday
    span = f"{_format_short_date_upper(week_start)} TO {_format_short_date_upper(week_end)}"
    return {
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "week_range": span,
        "week_banner_prefix": f"AS OF THE WEEK DATED {span}",
    }


def _days_ago_label(days: Optional[int]) -> str:
    if days is None:
        return "No submissions"
    if days < 0:
        return "Future-dated"
    if days == 0:
        return "Today"
    if days == 1:
        return "1 day ago"
    return f"{days} days ago"


def _compute_unfiltered_freshness(
    db: Session,
    ModelClass,
    current_user,
    region: Optional[str] = None,
    station: Optional[str] = None,
) -> dict:
    """
    Computes the latest submission date, weekly label, and last-updated officer
    strictly ignoring the UI time filter (period / start_date / end_date),
    while still respecting RBAC and region/station scope.
    """
    today_eat = now_eat().date()
    current_week = _get_week_bounds_and_label(today_eat)

    empty = {
        "has_submissions": False,
        "latest_date": None,
        "latest_date_display": None,
        "latest_week_start": None,
        "latest_week_end": None,
        "latest_week_range": None,
        "week_banner_prefix": "NO SUBMISSIONS RECORDED",
        "current_week_range": current_week["week_range"],
        "is_current_week": False,
        "days_since_update": None,
        "age_label": "No submissions",
        "last_updated_at": None,
        "last_updated_by": None,
        "last_updated_station": None,
        "last_updated_region": None,
    }
    if not ModelClass or not hasattr(ModelClass, "date"):
        return empty

    cols = [
        c for c in (
            getattr(ModelClass, "date", None),
            getattr(ModelClass, "created_at", None),
            getattr(ModelClass, "last_updated_by", None),
            getattr(ModelClass, "station", None),
            getattr(ModelClass, "region", None),
        )
        if c is not None
    ]
    q = apply_scope_and_filters(
        db.query(*cols), ModelClass, current_user, region, station, None, None
    )
    if hasattr(ModelClass, "date"):
        q = q.order_by(ModelClass.date.desc())
    if hasattr(ModelClass, "created_at"):
        q = q.order_by(ModelClass.created_at.desc())

    sample = q.limit(50).all()
    if not sample:
        return empty

    col_names = [c.key for c in cols]
    best_date: Optional[date] = None
    best_created: Optional[datetime] = None
    best_rec: dict = {}

    for row_tuple in sample:
        rec = dict(zip(col_names, row_tuple))
        parsed_d = _parse_record_date(rec.get("date"))
        created_dt = rec.get("created_at") if isinstance(rec.get("created_at"), datetime) else None
        if parsed_d is None:
            continue
        if (
            best_date is None
            or parsed_d > best_date
            or (parsed_d == best_date and created_dt and (best_created is None or created_dt > best_created))
        ):
            best_date = parsed_d
            best_created = created_dt
            best_rec = rec

    if best_date is None:
        return empty

    latest_week = _get_week_bounds_and_label(best_date)
    days_ago = (today_eat - best_date).days
    is_current = latest_week["week_start"] == current_week["week_start"]

    return {
        "has_submissions": True,
        "latest_date": best_date.isoformat(),
        "latest_date_display": _format_short_date_upper(best_date),
        "latest_week_start": latest_week["week_start"],
        "latest_week_end": latest_week["week_end"],
        "latest_week_range": latest_week["week_range"],
        "week_banner_prefix": latest_week["week_banner_prefix"],
        "current_week_range": current_week["week_range"],
        "is_current_week": is_current,
        "days_since_update": days_ago,
        "age_label": _days_ago_label(days_ago),
        "last_updated_at": best_created.strftime("%d %b %Y @ %H:%M EAT") if best_created else None,
        "last_updated_by": best_rec.get("last_updated_by") or None,
        "last_updated_station": _normalize_station_key(best_rec.get("station")) or None,
        "last_updated_region": best_rec.get("region") or None,
    }


def _resolve_stats_model_by_domain(domain: str):
    key = (domain or "STATS").strip().upper()
    if key in ("AGRIC", "AGRIC_STATS", "AGRICULTURAL"):
        return get_model_safe(
            "AgricCrimeStatistics",
            "Agric_Crimes_Statistics",
            "agric_crimes_statistics",
            "Agricultural_Statistics",
            "AgriculturalStatistics",
            "Agric_Stats",
        )
    if key in ("AGRIC_SUMMARY", "AGRICULTURAL_SUMMARY"):
        return get_model_safe(
            "Agricultural_Crime_Summary",
            "AgriculturalCrimeSummary",
            "agricultural_crime_summary",
            "Agricultural_Summary",
            "Agric_Summary",
        )
    if key in ("ACCIDENTS", "TRAFFIC"):
        return get_model_safe(
            "Accidents_Statistics",
            "AccidentsStatistics",
            "accidents_statistics",
            "Accident_Statistics",
            "Accidents",
        )
    if key in ("FIRES", "FIRE"):
        return get_model_safe(
            "Fire_Statistics",
            "FireStatistics",
            "fire_statistics",
            "FiresStats",
            "Fires",
        )
    return get_model_safe(
        "Operational_Statistics",
        "OperationalStatistics",
        "OperationalStats",
        "operational_stats",
        "Stats",
        "stats",
    )


def get_user_perms(user) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            return json.loads(perms)
        except Exception:
            return {}
    return perms if isinstance(perms, dict) else {}


def has_global_access(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    reg = str(getattr(user, "region", "") or "").strip().upper()
    perms = get_user_perms(user)
    is_kmp_mgr = role == "SYSTEM_MANAGER" and reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"] and "KMP" in pos
    is_kmp_spec = role == "ASSISTANT_SYSTEM_MANAGER" and reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"] and "KMP" in pos
    return (
        role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or "KMP COMMANDER" in pos
        or "DEPUTY KMP COMMANDER" in pos
        or "KMP ADMIN" in pos
        or perms.get("view_global_roster") is True
        or perms.get("global_observer") is True
        or is_kmp_mgr
        or is_kmp_spec
    )


def has_regional_access(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in ["RPC", "DEPUTY_RPC", "DEPUTY COMMANDER", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "DIVISION_ADMIN"]
        or "RPC" in pos
        or "DEPUTY COMMANDER" in pos
    )


def can_mutate_target(user, target_station: str) -> bool:
    if has_global_access(user):
        return True
    user_reg = str(getattr(user, "region", "") or "").strip().upper()
    user_stn = str(getattr(user, "station", "") or "").strip().upper()
    stn_clean = (target_station or "").strip().upper()

    if has_regional_access(user):
        allowed = [s.upper() for s in REGIONAL_HIERARCHY.get(user_reg, [])]
        if stn_clean in allowed or any(is_station_eq(stn_clean, s) for s in allowed):
            return True

    return is_station_eq(user_stn, stn_clean)


def apply_scope_and_filters(query, ModelClass, current_user, region, station, start_date, end_date):
    if not ModelClass:
        return query

    if not has_global_access(current_user):
        user_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        user_stn = str(getattr(current_user, "station", "") or "").strip().upper()

        if has_regional_access(current_user) and user_reg in REGIONAL_HIERARCHY:
            expanded = set()
            for s in REGIONAL_HIERARCHY[user_reg]:
                expanded.add(s)
                expanded.add(s.replace(" HEADQUARTERS", "").replace(" HQ", ""))
                expanded.add(s + " HEADQUARTERS")
                expanded.add(s + " HQ")
            conds = []
            if hasattr(ModelClass, "region"):
                conds.append(func.upper(ModelClass.region) == user_reg)
            if hasattr(ModelClass, "station"):
                conds.append(func.upper(ModelClass.station).in_(list(expanded)))
            if conds:
                query = query.filter(or_(*conds))
            else:
                query = query.filter(text("1=0"))
        elif hasattr(ModelClass, "station"):
            clean_stn = user_stn.replace(" HEADQUARTERS", "").replace(" HQ", "")
            query = query.filter(
                or_(
                    func.upper(ModelClass.station) == user_stn,
                    func.upper(ModelClass.station) == clean_stn,
                    func.upper(ModelClass.station) == f"{clean_stn} HEADQUARTERS",
                )
            )
        else:
            query = query.filter(text("1=0"))

    if region and region.strip().upper() not in ["ALL REGIONS", "ALL", ""]:
        if hasattr(ModelClass, "region"):
            query = query.filter(func.upper(ModelClass.region) == region.strip().upper())

    if station and station.strip().upper() not in ["ALL STATIONS", "ALL", ""]:
        if hasattr(ModelClass, "station"):
            s_up = station.strip().upper()
            s_clean = s_up.replace(" HEADQUARTERS", "").replace(" HQ", "")
            query = query.filter(
                or_(
                    func.upper(ModelClass.station) == s_up,
                    func.upper(ModelClass.station) == s_clean,
                    func.upper(ModelClass.station) == f"{s_clean} HEADQUARTERS",
                )
            )

    if start_date and hasattr(ModelClass, "date"):
        query = query.filter(ModelClass.date >= start_date)

    if end_date and hasattr(ModelClass, "date"):
        query = query.filter(ModelClass.date <= end_date)

    return query


def validate_suspect_balance(p: SuspectStatsPayload):
    total_in = (p.arrested or 0) + (p.pending_court_prev_ops or 0)
    total_out = (
        (p.given_bond or 0)
        + (p.cautioned or 0)
        + (p.taken_to_court_today_ops or 0)
        + (p.taken_to_court_prev_lockup or 0)
        + (p.pending_court_today_ops or 0)
    )
    if total_in != total_out:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Inconsistent suspects balance: Arrested ({p.arrested}) + Pending Prev ({p.pending_court_prev_ops}) "
                f"must equal Bond ({p.given_bond}) + Cautioned ({p.cautioned}) + Taken Today ({p.taken_to_court_today_ops}) "
                f"+ Taken Prev ({p.taken_to_court_prev_lockup}) + Pending Today ({p.pending_court_today_ops})."
            ),
        )
    if (p.taken_to_court_prev_lockup or 0) > (p.pending_court_prev_ops or 0):
        raise HTTPException(
            status_code=400,
            detail="Taken to court from previous lockup cannot exceed pending court from previous day.",
        )


def build_aes_zip_export(
    rows: list,
    sheet_title: str,
    file_prefix: str,
    current_user,
) -> StreamingResponse:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]
    ws.views.sheetView[0].showGridLines = True

    eat_now = now_eat()
    officer_fnum = str(getattr(current_user, "fnum", "") or "UPF").strip().upper()
    fnum_clean = officer_fnum.replace("/", "_")
    officer_rank = str(getattr(current_user, "rank", "") or "").strip().upper()
    officer_name = str(getattr(current_user, "name", "") or "").strip().upper()
    officer_station = str(getattr(current_user, "station", "") or "").strip().upper()
    officer_region = str(getattr(current_user, "region", "") or "").strip().upper()
    officer_role = str(getattr(current_user, "role", "") or "").strip().upper()
    timestamp_eat = eat_now.strftime("%Y-%m-%d %H:%M:%S EAT")

    officer_sig = format_officer_sig(current_user)
    wb.properties.creator = officer_sig
    wb.properties.lastModifiedBy = f"KMP-CSDMS [{officer_station or 'HQ'}]"
    wb.properties.title = f"{sheet_title} — Restricted Export"
    wb.properties.subject = f"Keyed to Force/File No: {officer_fnum} | Generated: {timestamp_eat}"
    wb.properties.description = json.dumps({
        "fnum": officer_fnum,
        "rank": officer_rank,
        "name": officer_name,
        "station": officer_station,
        "region": officer_region,
        "role": officer_role,
        "exported_at_eat": timestamp_eat,
    })

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin", color="D1D5DB"),
        right=Side(style="thin", color="D1D5DB"),
        top=Side(style="thin", color="D1D5DB"),
        bottom=Side(style="thin", color="D1D5DB"),
    )

    preferred_order = [
        "sn",
        "id",
        "date",
        "region",
        "station",
        "arrested",
        "given_bond",
        "cautioned",
        "taken_to_court",
        "released",
        "remanded",
        "convicted",
        "last_updated_by",
        "created_at",
    ]

    clean_rows = []
    for r in rows:
        row_dict = clean_row(r)
        if "taken_to_court_prev_lockup" in row_dict or "taken_to_court_today_ops" in row_dict:
            t_prev = int(row_dict.get("taken_to_court_prev_lockup") or 0)
            t_today = int(row_dict.get("taken_to_court_today_ops") or 0)
            row_dict["taken_to_court"] = t_prev + t_today
            for k in (
                "pending_court",
                "pending_court_prev_ops",
                "pending_court_today_ops",
                "taken_to_court_prev_lockup",
                "taken_to_court_today_ops",
            ):
                row_dict.pop(k, None)
        clean_rows.append(row_dict)

    clean_rows.sort(key=lambda item: (str(item.get("date") or ""), int(item.get("id") or item.get("sn") or 0)))

    if clean_rows:
        present_keys = set().union(*(d.keys() for d in clean_rows))
        headers = [k for k in preferred_order if k in present_keys] + [
            k for k in present_keys if k not in preferred_order
        ]
    else:
        headers = ["sn", "date", "region", "station", "arrested", "given_bond", "cautioned", "taken_to_court", "released", "remanded", "convicted"]

    for col_idx, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=col_idx, value=h.upper())
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = thin_border

    for r_idx, row_dict in enumerate(clean_rows, 2):
        for c_idx, h in enumerate(headers, 1):
            val = row_dict.get(h, "")
            cell = ws.cell(row=r_idx, column=c_idx, value=val)
            cell.border = thin_border

    if clean_rows and {"arrested", "given_bond", "cautioned", "taken_to_court"}.issubset(set(headers)):
        total_arrested = sum(int(r.get("arrested") or 0) for r in clean_rows)
        total_bond = sum(int(r.get("given_bond") or 0) for r in clean_rows)
        total_cautioned = sum(int(r.get("cautioned") or 0) for r in clean_rows)
        total_court = sum(int(r.get("taken_to_court") or 0) for r in clean_rows)
        deficit = total_arrested - (total_bond + total_cautioned + total_court)

        if deficit != 0:
            note_row = len(clean_rows) + 3
            note_text = (
                f"NB: NOTE: {deficit} SUSPECT{'S ARE' if deficit != 1 else ' IS'} PENDING ACTION IN CELLS."
                if deficit > 0
                else f"NB: NOTE: {abs(deficit)} EXCESS SUSPECT(S) ACCOUNTED FOR FROM PREVIOUS PERIOD'S FORWARDED LOCK-UP."
            )
            ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=len(headers))
            note_cell = ws.cell(row=note_row, column=1, value=note_text)
            note_cell.font = Font(name="Calibri", size=11, bold=True, color="92400E")
            note_cell.fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
            note_cell.alignment = Alignment(horizontal="left", vertical="center")

    for col in ws.columns:
        col_letter = col[0].column_letter
        ws.column_dimensions[col_letter].width = 18

    excel_buf = io.BytesIO()
    wb.save(excel_buf)
    wb.close()
    excel_buf.seek(0)

    today_str = eat_now.strftime("%Y-%m-%d")
    xlsx_name = f"{fnum_clean}_{file_prefix}_{today_str}.xlsx"
    zip_name = f"{file_prefix}_SECURE_EXPORT_{today_str}.zip"

    zip_buf = io.BytesIO()
    with pyzipper.AESZipFile(
        zip_buf,
        "w",
        compression=pyzipper.ZIP_DEFLATED,
        encryption=pyzipper.WZ_AES,
    ) as zf:
        zf.setpassword(officer_fnum.encode("utf-8"))
        zf.writestr(xlsx_name, excel_buf.getvalue())
    excel_buf.close()
    zip_buf.seek(0)

    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{zip_name}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


def _list_suspect_domain_records(db: Session, ModelClass, current_user, region, station, start_date, end_date):
    if not ModelClass:
        return []
    q = apply_scope_and_filters(db.query(ModelClass), ModelClass, current_user, region, station, start_date, end_date)
    order_col = getattr(ModelClass, "date", getattr(ModelClass, "id", getattr(ModelClass, "sn", None)))
    if order_col is not None:
        q = q.order_by(order_col.desc())
    return [clean_row(r) for r in q.all()]


def _create_suspect_domain_record(
    db: Session,
    logs_db: Session,
    ModelClass,
    payload: SuspectStatsPayload,
    current_user,
    module_name: str,
):
    if not ModelClass:
        raise HTTPException(status_code=500, detail=f"{module_name} model not configured.")
    validate_suspect_balance(payload)

    target_region = (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
    target_station = _normalize_station_key(payload.station or getattr(current_user, "station", "") or "HQ")
    if not can_mutate_target(current_user, target_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot submit statistics for this station.")

    _assert_no_station_duplicate(
        db=db,
        ModelClass=ModelClass,
        target_station=target_station,
        record_date=payload.date,
        module_label=module_name.replace("_", " ").title(),
    )

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump()
    data["region"] = _resolve_region_for_station(target_station, target_region)
    data["station"] = target_station
    data["pending_court"] = (payload.pending_court_prev_ops or 0) + (payload.pending_court_today_ops or 0)
    data["taken_to_court"] = (payload.taken_to_court_prev_lockup or 0) + (payload.taken_to_court_today_ops or 0)
    data["last_updated_by"] = payload.last_updated_by or actor_sig

    valid_cols = {c.key for c in ModelClass.__table__.columns}
    safe_data = {k: v for k, v in data.items() if k in valid_cols}

    try:
        obj = ModelClass(**safe_data)
        db.add(obj)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="CREATE",
            module=module_name,
            target_id=get_record_pk(obj),
            changes_summary=f"Logged {module_name} statistics for {target_station} on {payload.date} (Arrested: {payload.arrested}).",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Blocked: {module_name.replace('_', ' ').title()} for {target_station} on {payload.date} already exists.",
        )
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [{module_name}] Create error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to create statistics record: {str(e)}")


def _update_suspect_domain_record(
    db: Session,
    logs_db: Session,
    ModelClass,
    record_id: int,
    payload: SuspectStatsPayload,
    current_user,
    module_name: str,
):
    if not ModelClass:
        raise HTTPException(status_code=500, detail=f"{module_name} model not configured.")
    validate_suspect_balance(payload)

    pk_filters = get_pk_filter(ModelClass, record_id)
    if not pk_filters:
        raise HTTPException(status_code=500, detail=f"{module_name} primary key not configured.")

    obj = db.query(ModelClass).filter(or_(*pk_filters)).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Statistics record not found.")

    existing_station = str(getattr(obj, "station", "") or "").strip().upper()
    if not can_mutate_target(current_user, existing_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot update statistics for this station.")

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump(exclude_unset=True)
    data["pending_court"] = (payload.pending_court_prev_ops or 0) + (payload.pending_court_today_ops or 0)
    data["taken_to_court"] = (payload.taken_to_court_prev_lockup or 0) + (payload.taken_to_court_today_ops or 0)
    data["last_updated_by"] = actor_sig

    valid_cols = {c.key for c in ModelClass.__table__.columns}
    try:
        for k, v in data.items():
            if k in valid_cols and k not in ("id", "sn"):
                setattr(obj, k, v)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module=module_name,
            target_id=str(record_id),
            changes_summary=f"Updated {module_name} statistics record {record_id} for {existing_station}.",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [{module_name}] Update error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to update statistics record: {str(e)}")


# ====================================================================
# 1. DISRUPTIVE OPS STATISTICS (/api/v1/stats)
# ====================================================================
@router.get("/stats")
def list_disruptive_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    StatsModel = get_model_safe("Operational_Statistics", "OperationalStatistics", "OperationalStats", "operational_stats", "Stats", "stats")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    return _list_suspect_domain_records(db, StatsModel, current_user, region, station, eff_start, eff_end)


@router.get("/stats/regional-summation")
@router.get("/stats/regional-summary")
def get_disruptive_regional_summation(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="ALL"),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Fetches only columns required by the Regional Summation Table (REVISED REG TEMPLATE)
    and attaches per-station + unfiltered weekly freshness metadata for the table banner and dossier."""
    StatsModel = get_model_safe("Operational_Statistics", "OperationalStatistics", "OperationalStats", "operational_stats", "Stats", "stats")
    if not StatsModel:
        return {"rows": [], "by_region": {}, "grand_total": {}, "week_banner_prefix": "NO SUBMISSIONS RECORDED", "freshness": None}

    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    freshness = _compute_unfiltered_freshness(db, StatsModel, current_user, region, station)
    today_eat = now_eat().date()

    selected_cols = [
        col for col in (
            getattr(StatsModel, "region", None),
            getattr(StatsModel, "station", None),
            getattr(StatsModel, "date", None),
            getattr(StatsModel, "arrested", None),
            getattr(StatsModel, "given_bond", None),
            getattr(StatsModel, "cautioned", None),
            getattr(StatsModel, "pending_court_prev_ops", None),
            getattr(StatsModel, "pending_court_today_ops", None),
            getattr(StatsModel, "taken_to_court_prev_lockup", None),
            getattr(StatsModel, "taken_to_court_today_ops", None),
            getattr(StatsModel, "released", None),
            getattr(StatsModel, "remanded", None),
            getattr(StatsModel, "convicted", None),
            getattr(StatsModel, "last_updated_by", None),
            getattr(StatsModel, "created_at", None),
        )
        if col is not None
    ]

    q = db.query(*selected_cols)
    q = apply_scope_and_filters(q, StatsModel, current_user, region, station, eff_start, eff_end)
    tuples_rows = q.all()

    col_names = [c.key for c in selected_cols]
    metric_keys = ("arrested", "given_bond", "cautioned", "taken_to_court", "released", "remanded", "convicted")
    agg_by_station: dict[str, dict] = {}

    for row_tuple in tuples_rows:
        rec = dict(zip(col_names, row_tuple))
        stn_key = _normalize_station_key(rec.get("station"))
        if not stn_key:
            continue
        reg_key = _resolve_region_for_station(stn_key, rec.get("region"))

        if stn_key not in agg_by_station:
            agg_by_station[stn_key] = {
                "division": stn_key,
                "station": stn_key,
                "region": reg_key,
                **{k: 0 for k in metric_keys},
                "pending_court_prev_ops": 0,
                "pending_court_today_ops": 0,
                "taken_to_court_prev_lockup": 0,
                "taken_to_court_today_ops": 0,
                "record_count": 0,
                "last_updated_date": None,
                "last_updated_date_display": None,
                "last_updated_at": None,
                "last_updated_by": None,
                "_best_date": None,
                "_best_created": None,
            }

        bucket = agg_by_station[stn_key]
        taken_prev = int(rec.get("taken_to_court_prev_lockup") or 0)
        taken_today = int(rec.get("taken_to_court_today_ops") or 0)

        bucket["arrested"] += int(rec.get("arrested") or 0)
        bucket["given_bond"] += int(rec.get("given_bond") or 0)
        bucket["cautioned"] += int(rec.get("cautioned") or 0)
        bucket["pending_court_prev_ops"] += int(rec.get("pending_court_prev_ops") or 0)
        bucket["pending_court_today_ops"] += int(rec.get("pending_court_today_ops") or 0)
        bucket["taken_to_court_prev_lockup"] += taken_prev
        bucket["taken_to_court_today_ops"] += taken_today
        bucket["taken_to_court"] += taken_prev + taken_today
        bucket["released"] += int(rec.get("released") or 0)
        bucket["remanded"] += int(rec.get("remanded") or 0)
        bucket["convicted"] += int(rec.get("convicted") or 0)
        bucket["record_count"] += 1

        parsed_d = _parse_record_date(rec.get("date"))
        created_dt = rec.get("created_at") if isinstance(rec.get("created_at"), datetime) else None
        if parsed_d and (
            bucket["_best_date"] is None
            or parsed_d > bucket["_best_date"]
            or (parsed_d == bucket["_best_date"] and created_dt and (bucket["_best_created"] is None or created_dt > bucket["_best_created"]))
        ):
            bucket["_best_date"] = parsed_d
            bucket["_best_created"] = created_dt
            bucket["last_updated_date"] = parsed_d.isoformat()
            bucket["last_updated_date_display"] = _format_short_date_upper(parsed_d)
            bucket["last_updated_at"] = created_dt.strftime("%d %b %Y @ %H:%M EAT") if created_dt else None
            bucket["last_updated_by"] = rec.get("last_updated_by") or None

    for bucket in agg_by_station.values():
        bd = bucket.pop("_best_date", None)
        bucket.pop("_best_created", None)
        days_ago = (today_eat - bd).days if bd else None
        bucket["days_since_update"] = days_ago
        bucket["age_label"] = _days_ago_label(days_ago)

    ordered_rows = []
    seen_stations = set()
    reg_filter = (region or "").strip().upper()
    target_regions = [reg_filter] if reg_filter and reg_filter not in ("", "ALL", "ALL REGIONS") else list(REGIONAL_HIERARCHY.keys())

    for reg_name in target_regions:
        for stn_raw in REGIONAL_HIERARCHY.get(reg_name, []):
            stn_key = _normalize_station_key(stn_raw)
            if stn_key in seen_stations:
                continue
            seen_stations.add(stn_key)
            if stn_key in agg_by_station:
                ordered_rows.append(agg_by_station[stn_key])
            else:
                ordered_rows.append({
                    "division": stn_key,
                    "station": stn_key,
                    "region": reg_name,
                    **{k: 0 for k in metric_keys},
                    "pending_court_prev_ops": 0,
                    "pending_court_today_ops": 0,
                    "taken_to_court_prev_lockup": 0,
                    "taken_to_court_today_ops": 0,
                    "record_count": 0,
                    "last_updated_date": None,
                    "last_updated_date_display": None,
                    "last_updated_at": None,
                    "last_updated_by": None,
                    "days_since_update": None,
                    "age_label": "No submissions",
                })

    for stn_key, bucket in agg_by_station.items():
        if stn_key not in seen_stations:
            ordered_rows.append(bucket)

    stn_filter_raw = (station or "").strip().upper()
    if stn_filter_raw and stn_filter_raw not in ("", "ALL", "ALL STATIONS"):
        stn_filter = _normalize_station_key(stn_filter_raw)
        ordered_rows = [row for row in ordered_rows if _normalize_station_key(row["station"]) == stn_filter]

    by_region = {}
    for row in ordered_rows:
        r_name = row["region"]
        if r_name not in by_region:
            by_region[r_name] = {k: 0 for k in metric_keys}
        for k in metric_keys:
            by_region[r_name][k] += row[k]

    grand_total = {k: sum(row[k] for row in ordered_rows) for k in metric_keys}
    action_total = (
        grand_total["given_bond"]
        + grand_total["cautioned"]
        + grand_total["taken_to_court"]
    )
    pending_action = grand_total["arrested"] - action_total

    if pending_action > 0:
        pending_note = f"NB: NOTE: {pending_action} SUSPECT{'S ARE' if pending_action != 1 else ' IS'} PENDING ACTION IN CELLS."
    elif pending_action < 0:
        pending_note = f"NB: NOTE: {abs(pending_action)} EXCESS SUSPECT(S) ACCOUNTED FOR FROM PREVIOUS PERIOD'S FORWARDED LOCK-UP."
    else:
        pending_note = None

    return {
        "period": (period or "ALL").upper(),
        "start_date": eff_start,
        "end_date": eff_end,
        "week_banner_prefix": freshness["week_banner_prefix"],
        "freshness": freshness,
        "rows": ordered_rows,
        "by_region": by_region,
        "grand_total": grand_total,
        "pending_action": pending_action,
        "pending_action_note": pending_note,
    }


@router.get("/stats/freshness")
def get_stats_freshness(
    domain: str = Query(default="STATS"),
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Lightweight endpoint (ignores time filter) returning the latest weekly label & timestamp for any stats tab."""
    ModelClass = _resolve_stats_model_by_domain(domain)
    return _compute_unfiltered_freshness(db, ModelClass, current_user, region, station)


@router.get("/stats/dossier")
def get_station_stats_dossier(
    station: str = Query(...),
    region: Optional[str] = Query(default=None),
    domain: str = Query(default="STATS"),
    period: Optional[str] = Query(default="ALL"),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Returns full submission-by-submission dossier for a clicked division/station row."""
    ModelClass = _resolve_stats_model_by_domain(domain)
    if not ModelClass:
        raise HTTPException(status_code=500, detail=f"Model for domain '{domain}' not configured.")

    norm_stn = _normalize_station_key(station)
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    today_eat = now_eat().date()

    q = apply_scope_and_filters(db.query(ModelClass), ModelClass, current_user, region, None, eff_start, eff_end)
    if hasattr(ModelClass, "date"):
        q = q.order_by(ModelClass.date.desc())
    if hasattr(ModelClass, "created_at"):
        q = q.order_by(ModelClass.created_at.desc())

    matched_records = []
    for obj in q.all():
        if _normalize_station_key(getattr(obj, "station", "")) != norm_stn:
            continue
        d = clean_row(obj)
        parsed_d = _parse_record_date(d.get("date"))
        days_ago = (today_eat - parsed_d).days if parsed_d else None
        d["date_display"] = _format_short_date_upper(parsed_d) if parsed_d else str(d.get("date") or "")
        d["days_since_update"] = days_ago
        d["age_label"] = _days_ago_label(days_ago)

        created_val = getattr(obj, "created_at", None)
        d["logged_at_eat"] = created_val.strftime("%d %b %Y @ %H:%M EAT") if isinstance(created_val, datetime) else None

        if domain.strip().upper() in ("STATS", "AGRIC", "AGRIC_STATS", "AGRICULTURAL"):
            total_in = int(d.get("arrested") or 0) + int(d.get("pending_court_prev_ops") or 0)
            total_out = (
                int(d.get("given_bond") or 0)
                + int(d.get("cautioned") or 0)
                + int(d.get("taken_to_court_today_ops") or 0)
                + int(d.get("taken_to_court_prev_lockup") or 0)
                + int(d.get("pending_court_today_ops") or 0)
            )
            d["taken_to_court_total"] = int(d.get("taken_to_court_prev_lockup") or 0) + int(d.get("taken_to_court_today_ops") or 0)
            d["balance_in"] = total_in
            d["balance_out"] = total_out
            d["balance_ok"] = (total_in == total_out)

        matched_records.append(d)

    freshness = _compute_unfiltered_freshness(db, ModelClass, current_user, region, norm_stn)
    return {
        "station": norm_stn,
        "region": _resolve_region_for_station(norm_stn, region),
        "domain": domain.strip().upper(),
        "period": (period or "ALL").upper(),
        "record_count": len(matched_records),
        "freshness": freshness,
        "records": matched_records,
    }


@router.post("/stats")
def create_disruptive_stats(
    payload: SuspectStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    StatsModel = get_model_safe("Operational_Statistics", "OperationalStatistics", "OperationalStats", "operational_stats", "Stats", "stats")
    return _create_suspect_domain_record(db, logs_db, StatsModel, payload, current_user, "OPERATIONAL_STATISTICS")


@router.put("/stats/{record_id}")
def update_disruptive_stats(
    record_id: int,
    payload: SuspectStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    StatsModel = get_model_safe("Operational_Statistics", "OperationalStatistics", "OperationalStats", "operational_stats", "Stats", "stats")
    return _update_suspect_domain_record(db, logs_db, StatsModel, record_id, payload, current_user, "OPERATIONAL_STATISTICS")


@router.post("/stats/export")
def export_disruptive_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    StatsModel = get_model_safe("Operational_Statistics", "OperationalStatistics", "OperationalStats", "operational_stats", "Stats", "stats")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    rows = apply_scope_and_filters(db.query(StatsModel), StatsModel, current_user, region, station, eff_start, eff_end).all() if StatsModel else []
    safe_log_activity(logs_db=logs_db, fnum=current_user.fnum, action_type="EXPORT", module="OPERATIONAL_STATISTICS", target_id="STATS_EXPORT", changes_summary=f"Exported {len(rows)} disruptive ops records.")
    return build_aes_zip_export(rows, "Disruptive OPS Stats", "KMP_DISRUPTIVE_OPS", current_user)


# ====================================================================
# 2. AGRICULTURAL CRIMES SUSPECTS STATS (/api/v1/agric-stats)
# ====================================================================
@router.get("/agric-stats")
def list_agric_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    AgricStatsModel = get_model_safe("AgricCrimeStatistics", "Agric_Crimes_Statistics", "agric_crimes_statistics", "Agricultural_Statistics", "AgriculturalStatistics", "Agric_Stats")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    return _list_suspect_domain_records(db, AgricStatsModel, current_user, region, station, eff_start, eff_end)


@router.post("/agric-stats")
def create_agric_stats(
    payload: SuspectStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AgricStatsModel = get_model_safe("AgricCrimeStatistics", "Agric_Crimes_Statistics", "agric_crimes_statistics", "Agricultural_Statistics", "AgriculturalStatistics", "Agric_Stats")
    return _create_suspect_domain_record(db, logs_db, AgricStatsModel, payload, current_user, "AGRICULTURAL_STATISTICS")


@router.put("/agric-stats/{record_id}")
def update_agric_stats(
    record_id: int,
    payload: SuspectStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AgricStatsModel = get_model_safe("AgricCrimeStatistics", "Agric_Crimes_Statistics", "agric_crimes_statistics", "Agricultural_Statistics", "AgriculturalStatistics", "Agric_Stats")
    return _update_suspect_domain_record(db, logs_db, AgricStatsModel, record_id, payload, current_user, "AGRICULTURAL_STATISTICS")


@router.post("/agric-stats/export")
def export_agric_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AgricStatsModel = get_model_safe("AgricCrimeStatistics", "Agric_Crimes_Statistics", "agric_crimes_statistics", "Agricultural_Statistics", "AgriculturalStatistics", "Agric_Stats")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    rows = apply_scope_and_filters(db.query(AgricStatsModel), AgricStatsModel, current_user, region, station, eff_start, eff_end).all() if AgricStatsModel else []
    safe_log_activity(logs_db=logs_db, fnum=current_user.fnum, action_type="EXPORT", module="AGRICULTURAL_STATISTICS", target_id="AGRIC_STATS_EXPORT", changes_summary=f"Exported {len(rows)} agricultural stats records.")
    return build_aes_zip_export(rows, "Agric Crimes Stats", "KMP_AGRIC_STATS", current_user)


# ====================================================================
# 3. AGRICULTURAL PRODUCE & RECOVERIES SUMMARY (/api/v1/agric-summary)
# ====================================================================
@router.get("/agric-summary")
def list_agric_summary(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    AgricSummaryModel = get_model_safe("Agricultural_Crime_Summary", "AgriculturalCrimeSummary", "agricultural_crime_summary", "Agricultural_Summary", "Agric_Summary")
    if not AgricSummaryModel:
        return []
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    q = apply_scope_and_filters(db.query(AgricSummaryModel), AgricSummaryModel, current_user, region, station, eff_start, eff_end)
    order_col = getattr(AgricSummaryModel, "date", getattr(AgricSummaryModel, "id", getattr(AgricSummaryModel, "sn", None)))
    if order_col is not None:
        q = q.order_by(order_col.desc())

    records = []
    for r in q.all():
        d = clean_row(r)
        raw_status = d.get("status")
        if isinstance(raw_status, str) and raw_status.strip().startswith("{"):
            try:
                parsed = json.loads(raw_status)
                d.setdefault("number_count_label", parsed.get("numLabel", str(d.get("number_count", ""))))
                d.setdefault("recovery_report", parsed.get("recReport", ""))
                d.setdefault("recoveries_label", parsed.get("recLabel", str(d.get("recoveries", ""))))
            except Exception:
                pass
        d.setdefault("number_count_label", str(d.get("number_count", "")))
        d.setdefault("recovery_report", d.get("recovery_report") or d.get("action") or "RECOVERED")
        d.setdefault("recoveries_label", str(d.get("recoveries", "")))
        records.append(d)
    return records


@router.post("/agric-summary")
def create_agric_summary(
    payload: AgricSummaryPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AgricSummaryModel = get_model_safe("Agricultural_Crime_Summary", "AgriculturalCrimeSummary", "agricultural_crime_summary", "Agricultural_Summary", "Agric_Summary")
    if not AgricSummaryModel:
        raise HTTPException(status_code=500, detail="Agricultural summary model not configured.")

    target_region = (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
    target_station = _normalize_station_key(payload.station or getattr(current_user, "station", "") or "HQ")
    if not can_mutate_target(current_user, target_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot submit produce entries for this station.")

    clean_report = (payload.agric_crime_report or "").strip().upper()
    _assert_no_station_duplicate(
        db=db,
        ModelClass=AgricSummaryModel,
        target_station=target_station,
        record_date=payload.date,
        module_label="Agricultural Produce Summary",
        extra_col_name="agric_crime_report",
        extra_val=clean_report,
    )

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump()
    data["region"] = _resolve_region_for_station(target_station, target_region)
    data["station"] = target_station
    data["last_updated_by"] = actor_sig
    valid_cols = {c.key for c in AgricSummaryModel.__table__.columns}
    safe_data = {k: v for k, v in data.items() if k in valid_cols}

    try:
        obj = AgricSummaryModel(**safe_data)
        db.add(obj)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="CREATE",
            module="AGRICULTURAL_STATISTICS",
            target_id=get_record_pk(obj),
            changes_summary=f"Logged agricultural produce entry ({payload.agric_crime_report}) for {target_station}.",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Blocked: Agricultural summary ({clean_report}) for {target_station} on {payload.date} already exists.",
        )
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [AGRICULTURAL_STATISTICS] Create error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to save agricultural summary: {str(e)}")


# ====================================================================
# 4. TRAFFIC & ACCIDENTS STATISTICS (/api/v1/accidents)
# ====================================================================
@router.get("/accidents")
def list_accident_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    AccidentModel = get_model_safe("Accidents_Statistics", "AccidentsStatistics", "accidents_statistics", "Accident_Statistics", "Accidents")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    return _list_suspect_domain_records(db, AccidentModel, current_user, region, station, eff_start, eff_end)


@router.post("/accidents")
def create_accident_stats(
    payload: AccidentStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AccidentModel = get_model_safe("Accidents_Statistics", "AccidentsStatistics", "accidents_statistics", "Accident_Statistics", "Accidents")
    if not AccidentModel:
        raise HTTPException(status_code=500, detail="Accident statistics model not configured.")

    target_region = (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
    target_station = _normalize_station_key(payload.station or getattr(current_user, "station", "") or "HQ")
    if not can_mutate_target(current_user, target_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot submit accident statistics for this station.")

    clean_nature = (payload.nature_of_accident or "UNSPECIFIED").strip().upper()
    _assert_no_station_duplicate(
        db=db,
        ModelClass=AccidentModel,
        target_station=target_station,
        record_date=payload.date,
        module_label="Traffic Accident Statistics",
        extra_col_name="nature_of_accident",
        extra_val=clean_nature,
    )

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump()
    data["region"] = _resolve_region_for_station(target_station, target_region)
    data["station"] = target_station
    data["nature_of_accident"] = (payload.nature_of_accident or "UNSPECIFIED").strip().upper()
    data["total"] = (payload.minor or 0) + (payload.serious or 0) + (payload.fatal or 0)
    data["last_updated_by"] = payload.last_updated_by or actor_sig

    valid_cols = {c.key for c in AccidentModel.__table__.columns}
    safe_data = {k: v for k, v in data.items() if k in valid_cols}

    try:
        obj = AccidentModel(**safe_data)
        db.add(obj)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="CREATE",
            module="ACCIDENT_STATISTICS",
            target_id=get_record_pk(obj),
            changes_summary=f"Logged accident statistics ({data['nature_of_accident']}) for {target_station} on {payload.date}.",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Blocked: Accident statistics ({clean_nature}) for {target_station} on {payload.date} already exists.",
        )
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [ACCIDENT_STATISTICS] Create error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to save accident statistics: {str(e)}")


@router.put("/accidents/{record_id}")
def update_accident_stats(
    record_id: int,
    payload: AccidentStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AccidentModel = get_model_safe("Accidents_Statistics", "AccidentsStatistics", "accidents_statistics", "Accident_Statistics", "Accidents")
    if not AccidentModel:
        raise HTTPException(status_code=500, detail="Accident statistics model not configured.")

    pk_filters = get_pk_filter(AccidentModel, record_id)
    obj = db.query(AccidentModel).filter(or_(*pk_filters)).first() if pk_filters else None
    if not obj:
        raise HTTPException(status_code=404, detail="Accident record not found.")

    existing_station = str(getattr(obj, "station", "") or "").strip().upper()
    if not can_mutate_target(current_user, existing_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot update accident statistics for this station.")

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump(exclude_unset=True)
    if "nature_of_accident" in data and data["nature_of_accident"]:
        data["nature_of_accident"] = data["nature_of_accident"].strip().upper()
    data["total"] = (payload.minor or 0) + (payload.serious or 0) + (payload.fatal or 0)
    data["last_updated_by"] = actor_sig

    valid_cols = {c.key for c in AccidentModel.__table__.columns}
    try:
        for k, v in data.items():
            if k in valid_cols and k not in ("id", "sn"):
                setattr(obj, k, v)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="ACCIDENT_STATISTICS",
            target_id=str(record_id),
            changes_summary=f"Updated accident record {record_id} for {existing_station}.",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [ACCIDENT_STATISTICS] Update error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to update accident record: {str(e)}")


@router.post("/accidents/export")
def export_accident_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    AccidentModel = get_model_safe("Accidents_Statistics", "AccidentsStatistics", "accidents_statistics", "Accident_Statistics", "Accidents")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    rows = apply_scope_and_filters(db.query(AccidentModel), AccidentModel, current_user, region, station, eff_start, eff_end).all() if AccidentModel else []
    safe_log_activity(logs_db=logs_db, fnum=current_user.fnum, action_type="EXPORT", module="ACCIDENT_STATISTICS", target_id="ACCIDENTS_EXPORT", changes_summary=f"Exported {len(rows)} accident records.")
    return build_aes_zip_export(rows, "Traffic Accidents Stats", "KMP_ACCIDENTS_STATS", current_user)


# ====================================================================
# 5. FIRE & RESCUE STATISTICS (/api/v1/fires)
# ====================================================================
@router.get("/fires")
def list_fire_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    FireModel = get_model_safe("Fire_Statistics", "FireStatistics", "fire_statistics", "FiresStats", "Fires")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    return _list_suspect_domain_records(db, FireModel, current_user, region, station, eff_start, eff_end)


@router.post("/fires")
def create_fire_stats(
    payload: FireStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    FireModel = get_model_safe("Fire_Statistics", "FireStatistics", "fire_statistics", "FiresStats", "Fires")
    if not FireModel:
        raise HTTPException(status_code=500, detail="Fire statistics model not configured.")

    target_region = (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
    target_station = _normalize_station_key(payload.station or getattr(current_user, "station", "") or "HQ")
    if not can_mutate_target(current_user, target_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot submit fire statistics for this station.")

    clean_fire = (payload.nature_of_fire or "UNSPECIFIED").strip().upper()
    _assert_no_station_duplicate(
        db=db,
        ModelClass=FireModel,
        target_station=target_station,
        record_date=payload.date,
        module_label="Fire & Rescue Statistics",
        extra_col_name="nature_of_fire",
        extra_val=clean_fire,
    )

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump()
    data["region"] = _resolve_region_for_station(target_station, target_region)
    data["station"] = target_station
    data["nature_of_fire"] = (payload.nature_of_fire or "UNSPECIFIED").strip().upper()
    data["total"] = (payload.minor_outbreaks or 0) + (payload.major_disasters or 0) + (payload.fatal_fires or 0)
    data["last_updated_by"] = payload.last_updated_by or actor_sig

    valid_cols = {c.key for c in FireModel.__table__.columns}
    safe_data = {k: v for k, v in data.items() if k in valid_cols}

    try:
        obj = FireModel(**safe_data)
        db.add(obj)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="CREATE",
            module="FIRE_STATISTICS",
            target_id=get_record_pk(obj),
            changes_summary=f"Logged fire statistics ({data['nature_of_fire']}) for {target_station} on {payload.date}.",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Blocked: Fire statistics ({clean_fire}) for {target_station} on {payload.date} already exists.",
        )
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [FIRE_STATISTICS] Create error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to save fire statistics: {str(e)}")


@router.put("/fires/{record_id}")
def update_fire_stats(
    record_id: int,
    payload: FireStatsPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    FireModel = get_model_safe("Fire_Statistics", "FireStatistics", "fire_statistics", "FiresStats", "Fires")
    if not FireModel:
        raise HTTPException(status_code=500, detail="Fire statistics model not configured.")

    pk_filters = get_pk_filter(FireModel, record_id)
    obj = db.query(FireModel).filter(or_(*pk_filters)).first() if pk_filters else None
    if not obj:
        raise HTTPException(status_code=404, detail="Fire record not found.")

    existing_station = str(getattr(obj, "station", "") or "").strip().upper()
    if not can_mutate_target(current_user, existing_station):
        raise HTTPException(status_code=403, detail="Jurisdiction Denied: Cannot update fire statistics for this station.")

    actor_sig = format_officer_sig(current_user)
    data = payload.model_dump(exclude_unset=True)
    if "nature_of_fire" in data and data["nature_of_fire"]:
        data["nature_of_fire"] = data["nature_of_fire"].strip().upper()
    data["total"] = (payload.minor_outbreaks or 0) + (payload.major_disasters or 0) + (payload.fatal_fires or 0)
    data["last_updated_by"] = actor_sig

    valid_cols = {c.key for c in FireModel.__table__.columns}
    try:
        for k, v in data.items():
            if k in valid_cols and k not in ("id", "sn"):
                setattr(obj, k, v)
        db.commit()
        db.refresh(obj)
        safe_log_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="FIRE_STATISTICS",
            target_id=str(record_id),
            changes_summary=f"Updated fire record {record_id} for {existing_station}.",
        )
        return clean_row(obj)
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"❌ [FIRE_STATISTICS] Update error: {repr(e)}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to update fire record: {str(e)}")


@router.post("/fires/export")
def export_fire_stats(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    FireModel = get_model_safe("Fire_Statistics", "FireStatistics", "fire_statistics", "FiresStats", "Fires")
    eff_start, eff_end = _resolve_period_bounds_eat(period, start_date, end_date)
    rows = apply_scope_and_filters(db.query(FireModel), FireModel, current_user, region, station, eff_start, eff_end).all() if FireModel else []
    safe_log_activity(logs_db=logs_db, fnum=current_user.fnum, action_type="EXPORT", module="FIRE_STATISTICS", target_id="FIRES_EXPORT", changes_summary=f"Exported {len(rows)} fire records.")
    return build_aes_zip_export(rows, "Fire & Rescue Stats", "KMP_FIRES_STATS", current_user)
