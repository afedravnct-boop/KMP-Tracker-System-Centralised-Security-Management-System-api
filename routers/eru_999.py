# routers/eru_999.py
import io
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
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import database, models
from app.database import get_logs_db

router = APIRouter(prefix="/api/v1/eru-999", tags=["999 ERU"])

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
    incident: str
    place_location: str
    response_time: str  # Actual time e.g. 1335hrs
    action_taken: str
    responsible_officer: str
    region: Optional[str] = "KMP HEADQUARTERS"
    unit: Optional[str] = None
    patrol_vehicle: Optional[str] = None


def _filter_eru_rows(
    db: Session,
    region: Optional[str] = None,
    unit: Optional[str] = None,
    period: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
) -> List[models.Eru999Incident]:
    q = db.query(models.Eru999Incident)

    reg_clean = str(region or "").strip().upper()
    unit_clean = str(unit or "").strip().upper()

    if reg_clean and reg_clean not in ("ALL", "ALL REGIONS"):
        q = q.filter(func.upper(models.Eru999Incident.region) == reg_clean)

    if unit_clean and unit_clean not in ("ALL", "ALL UNITS", "ALL STATIONS"):
        q = q.filter(func.upper(models.Eru999Incident.unit) == unit_clean)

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
                str(r.incident or ""),
                str(r.place_location or ""),
                str(r.response_time or ""),
                str(r.action_taken or ""),
                str(r.responsible_officer or ""),
                str(r.region or ""),
                str(r.unit or ""),
            ]).upper()
            if search_q not in hay:
                continue

        out.append(r)

    return out


def _serialize_eru_row(row: models.Eru999Incident, sn_index: int) -> Dict[str, Any]:
    rep_str = str(row.time_of_reporting or "").strip()
    arr_str = str(row.response_time or "").strip()
    mins = row.response_minutes if row.response_minutes is not None else calculate_response_minutes(rep_str, arr_str)
    return {
        "id": row.id,
        "sn": row.sn or sn_index,
        "date": row.date,
        "time_of_reporting": rep_str,
        "eru_ref": row.eru_ref,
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
        "created_at": row.created_at.isoformat() if getattr(row, "created_at", None) else None,
    }


@router.get("/units")
def get_999_regional_units(current_user: models.Users = Depends(_current_user_dep)):
    return {
        "regions": list(REGIONAL_UNITS.keys()),
        "units_by_region": REGIONAL_UNITS,
    }


@router.get("/next-ref")
def get_next_eru_reference(
    date: Optional[str] = Query(default=None),
    region: Optional[str] = Query(default="KMP HEADQUARTERS"),
    unit: Optional[str] = Query(default="999"),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    clean_date = (date or _eat_now_naive().strftime("%d/%m/%Y")).strip()
    return {
        "eru_ref": _derive_next_eru_ref(db, region or "KMP HEADQUARTERS", unit or "999", clean_date),
        "date": clean_date,
    }


@router.get("/metrics")
def get_999_eru_metrics(
    region: Optional[str] = Query(default=None),
    unit: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="30_DAYS"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    rows = _filter_eru_rows(db, region=region, unit=unit, period=period, date_from=date_from, date_to=date_to, search=search)
    today_str = _eat_now_naive().strftime("%d/%m/%Y")

    durations: List[int] = []
    accident_count = 0
    crime_count = 0
    today_count = 0

    for r in rows:
        if str(r.date or "").strip() == today_str:
            today_count += 1
        inc_up = str(r.incident or "").upper()
        if "ACCIDENT" in inc_up or "TRAFFIC" in inc_up:
            accident_count += 1
        else:
            crime_count += 1

        mins = r.response_minutes if r.response_minutes is not None else calculate_response_minutes(r.time_of_reporting, r.response_time)
        if mins is not None:
            durations.append(int(mins))

    avg_mins = round(sum(durations) / len(durations), 1) if durations else 0
    fastest_mins = min(durations) if durations else 0

    return {
        "total_incidents": len(rows),
        "today_incidents": today_count,
        "crime_scene_dispatches": crime_count,
        "accident_scene_dispatches": accident_count,
        "avg_response_minutes": avg_mins,
        "fastest_response_minutes": fastest_mins,
    }


@router.get("/incidents")
def list_999_eru_incidents(
    region: Optional[str] = Query(default=None),
    unit: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="30_DAYS"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    rows = _filter_eru_rows(db, region=region, unit=unit, period=period, date_from=date_from, date_to=date_to, search=search)
    return [_serialize_eru_row(r, idx + 1) for idx, r in enumerate(rows)]


@router.post("/incidents", status_code=status.HTTP_201_CREATED)
def create_999_eru_incident(
    payload: Eru999Create,
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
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

    reg_val = str(payload.region or current_user.region or "KMP HEADQUARTERS").strip().upper()
    unit_val = str(payload.unit or current_user.station or "999 CENTRAL").strip().upper()
    ref_val = str(payload.eru_ref or "").strip().upper() or _derive_next_eru_ref(db, reg_val, unit_val, clean_date)

    calc_mins = calculate_response_minutes(rep_actual, arr_actual)

    next_sn = (db.query(func.coalesce(func.max(models.Eru999Incident.sn), 0)).scalar() or 0) + 1

    entry = models.Eru999Incident(
        sn=int(next_sn),
        date=clean_date,
        time_of_reporting=rep_actual,
        eru_ref=ref_val,
        incident=str(payload.incident).strip(),
        place_location=str(payload.place_location).strip(),
        response_time=arr_actual,
        response_minutes=calc_mins,
        action_taken=str(payload.action_taken).strip(),
        responsible_officer=str(payload.responsible_officer).strip(),
        region=reg_val,
        unit=unit_val,
        patrol_vehicle=str(payload.patrol_vehicle or "").strip().upper() or None,
        recorded_by=str(getattr(current_user, "fnum", "") or "999_ERU").strip().upper(),
    )

    try:
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return _serialize_eru_row(entry, int(next_sn))
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save 999 ERU entry: {str(exc)}")


@router.get("/export")
def export_999_eru_xlsx(
    region: Optional[str] = Query(default=None),
    unit: Optional[str] = Query(default=None),
    period: Optional[str] = Query(default="ALL"),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    rows = _filter_eru_rows(db, region=region, unit=unit, period=period, date_from=date_from, date_to=date_to, search=search)

    headers = [
        "SN",
        "DATE",
        "TIME OF REPORTING INCIDENT",
        "ERU REFERENCE",
        "INCIDENT",
        "PLACE/LOCATION",
        "RESPONSE TIME",
        "ACTION TAKEN",
        "RESPONSIBLE OFFICER",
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
            r.incident or "",
            r.place_location or "",
            format_response_display(r.response_time, mins),
            r.action_taken or "",
            r.responsible_officer or "",
        ])
        for col_idx in range(1, len(headers) + 1):
            ws.cell(row=ws.max_row, column=col_idx).alignment = Alignment(vertical="top", wrap_text=True)

    col_widths = {1: 8, 2: 14, 3: 24, 4: 26, 5: 28, 6: 28, 7: 22, 8: 45, 9: 28}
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
