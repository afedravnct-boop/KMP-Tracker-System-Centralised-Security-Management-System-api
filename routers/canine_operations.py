# routers/events_canine.py  (Canine Operations Only — Events Management moved to routers/events_management.py)
import json
from datetime import datetime, date
from typing import Optional, List
import pytz
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func, or_

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1", tags=["Canine Operations"])

EAT_TZ = pytz.timezone("Africa/Nairobi")


def now_eat() -> datetime:
    return datetime.now(EAT_TZ).replace(tzinfo=None)


def _serialize(obj) -> dict:
    out = {}
    for col in obj.__table__.columns:
        val = getattr(obj, col.key)
        out[col.key] = val.isoformat() if isinstance(val, (datetime, date)) else val
    return out


def _parse_perms(user) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def _station_variants(station: Optional[str]) -> List[str]:
    raw = str(station or "").strip().upper()
    if not raw:
        return []
    base = raw
    for suffix in (" POLICE STATION", " STATION", " DIVISION", " DIV", " HEADQUARTERS", " HQ"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].strip()
    variants = {
        raw,
        base,
        f"{base} STATION",
        f"{base} POLICE STATION",
        f"{base} DIVISION",
        f"{base} DIV",
    }
    return [v for v in variants if v]


def _get_handover_model():
    return getattr(
        models,
        "ChargeOfficeShiftHandover",
        getattr(models, "ChargeOfficeHandover", getattr(models, "ChargeOfficeHandovers", None)),
    )


def _is_global_canine_viewer(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = _parse_perms(user)
    return (
        fnum == "A/2408"
        or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}
        or any(m in pos for m in ("KMP COMMANDER", "DEPUTY KMP COMMANDER", "KMP ADMIN", "CANINE COMMANDER"))
        or perms.get("global_open") is True
        or perms.get("global_observer") is True
    )


def _is_regional_canine_viewer(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN"}
        or any(m in pos for m in ("RPC", "DEPUTY RPC", "REGIONAL COMMANDER", "REGIONAL ADMIN"))
    )


# ===================== PAYLOADS =====================
class CanineCreatePayload(BaseModel):
    f_num: str
    rank: str
    handler_name: str
    dog_name: str
    region: Optional[str] = None
    station: Optional[str] = None
    nature_of_incident: str
    nature_of_incident_custom: Optional[str] = None
    incident_reference: Optional[str] = None
    book_out_ref: str
    book_back_ref: Optional[str] = None
    book_back_time: Optional[str] = None
    deployment_outcome: Optional[str] = "DISPATCHED"
    handler_remarks: Optional[str] = None


class CanineBookBackPayload(BaseModel):
    book_back_ref: str
    book_back_time: Optional[str] = None
    deployment_outcome: Optional[str] = "NO_TRACE"
    handler_remarks: Optional[str] = None


# ===================== CANINE OPERATIONS ROUTES =====================
@router.get("/canine")
def list_canine_ops(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    q = db.query(models.CanineOperation)

    if _is_global_canine_viewer(current_user):
        if region and region.strip().upper() not in ("", "ALL", "ALL REGIONS"):
            q = q.filter(func.upper(models.CanineOperation.region) == region.strip().upper())
        if station and station.strip().upper() not in ("", "ALL", "ALL STATIONS"):
            q = q.filter(func.upper(models.CanineOperation.station).in_(_station_variants(station)))
    elif _is_regional_canine_viewer(current_user):
        u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        q = q.filter(func.upper(models.CanineOperation.region) == u_reg)
        if station and station.strip().upper() not in ("", "ALL", "ALL STATIONS"):
            q = q.filter(func.upper(models.CanineOperation.station).in_(_station_variants(station)))
    else:
        u_stn = str(getattr(current_user, "station", "") or "").strip().upper()
        if u_stn:
            q = q.filter(func.upper(models.CanineOperation.station).in_(_station_variants(u_stn)))

    return [_serialize(r) for r in q.order_by(models.CanineOperation.id.desc()).all()]


@router.get("/canine/charge-office-refs")
def list_canine_charge_office_refs(
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Returns recent Charge Office SD references (including BOOK OUT / BOOK BACK) for quick selection."""
    HandoverModel = _get_handover_model()
    if not HandoverModel:
        return []

    q = db.query(HandoverModel)
    is_global = _is_global_canine_viewer(current_user)
    target_stn = (
        (station or getattr(current_user, "station", "") or "").strip().upper()
        if is_global
        else (getattr(current_user, "station", "") or "").strip().upper()
    )

    if target_stn and target_stn not in ("ALL", "ALL STATIONS", "HQ", "KMP HEADQUARTERS"):
        q = q.filter(func.upper(HandoverModel.station).in_(_station_variants(target_stn)))
    elif not is_global and _is_regional_canine_viewer(current_user):
        u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        if u_reg:
            q = q.filter(func.upper(HandoverModel.region) == u_reg)

    rows = q.order_by(HandoverModel.id.desc()).limit(50).all()
    return [
        {
            "ref_no": r.sd_ref,
            "shift_label": str(getattr(r, "shift_label", "") or "").strip().upper(),
            "recorded_time": f"{getattr(r, 'date_recorded', '')} {getattr(r, 'time_recorded', '')}".strip(),
            "station": getattr(r, "station", ""),
        }
        for r in rows
    ]


@router.get("/canine/charge-office-ref-lookup")
def lookup_charge_office_ref(
    ref_no: str = Query(..., min_length=2),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Resolves a Charge Office SD or Crime Registry reference and its exact recorded EAT time."""
    clean_ref = ref_no.strip().upper()
    HandoverModel = _get_handover_model()
    CrimeModel = getattr(models, "Crime_Reports", None) or getattr(models, "CrimeReports", None)

    for ModelCls in (HandoverModel, CrimeModel):
        if not ModelCls or not hasattr(ModelCls, "__table__"):
            continue
        cols = {c.key for c in ModelCls.__table__.columns}
        ref_cols = [c for c in ("sd_ref", "reference_no", "ref_no", "handover_ref", "book_ref", "crb_no") if c in cols]
        if not ref_cols:
            continue

        conds = [func.upper(getattr(ModelCls, c)) == clean_ref for c in ref_cols]
        q = db.query(ModelCls).filter(or_(*conds))
        if station and "station" in cols:
            q = q.filter(func.upper(ModelCls.station).in_(_station_variants(station)))

        row = q.order_by(getattr(ModelCls, "id", getattr(ModelCls, "created_at")).desc()).first()
        if row:
            rec_time = None
            for t_col in ("time_recorded", "time", "time_created", "book_time"):
                if t_col in cols and getattr(row, t_col):
                    rec_time = str(getattr(row, t_col))
                    break
            if not rec_time and "created_at" in cols and getattr(row, "created_at"):
                dt = getattr(row, "created_at")
                rec_time = dt.astimezone(EAT_TZ).strftime("%H:%M:%S EAT") if getattr(dt, "tzinfo", None) else dt.strftime("%H:%M:%S EAT")
            rec_date = getattr(row, "date_recorded", None) or getattr(row, "date", None) or ""
            return {
                "found": True,
                "ref_no": clean_ref,
                "recorded_time": f"{rec_date} {rec_time or ''}".strip() or now_eat().strftime("%H:%M:%S EAT"),
                "station": getattr(row, "station", station or ""),
            }

    return {"found": False, "ref_no": clean_ref, "recorded_time": None}


@router.post("/canine")
def create_canine_op(
    payload: CanineCreatePayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    eat_now = now_eat()
    is_global = _is_global_canine_viewer(current_user)

    final_region = (
        (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
        if is_global
        else (getattr(current_user, "region", "") or payload.region or "KMP HEADQUARTERS").strip().upper()
    )
    final_station = (
        (payload.station or getattr(current_user, "station", "") or "").strip().upper()
        if is_global
        else (getattr(current_user, "station", "") or payload.station or "").strip().upper()
    )

    resolved_book_back_time = (
        (payload.book_back_time or "").strip() or eat_now.strftime("%H:%M:%S EAT")
        if payload.book_back_ref
        else None
    )

    obj = models.CanineOperation(
        date_created=eat_now.date(),
        time_created=eat_now.strftime("%H:%M:%S EAT"),
        created_at=eat_now,
        f_num=payload.f_num.strip().upper(),
        rank=payload.rank.strip().upper(),
        handler_name=payload.handler_name.strip().upper(),
        dog_name=payload.dog_name.strip().upper(),
        region=final_region,
        station=final_station,
        nature_of_incident=payload.nature_of_incident.strip().upper(),
        nature_of_incident_custom=(payload.nature_of_incident_custom or "").strip().upper() or None,
        incident_reference=(payload.incident_reference or "").strip().upper() or None,
        book_out_ref=payload.book_out_ref.strip().upper(),
        book_back_ref=(payload.book_back_ref or "").strip().upper() or None,
        book_back_time=resolved_book_back_time,
        deployment_outcome=(payload.deployment_outcome or "DISPATCHED").strip().upper(),
        handler_remarks=(payload.handler_remarks or "").strip() or None,
        logged_by_fnum=str(current_user.fnum or "").strip().upper(),
    )
    db.add(obj)
    db.flush()
    obj.sn = obj.id
    db.commit()
    db.refresh(obj)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="CREATE",
        module="CANINE_OPERATIONS",
        target_id=str(obj.sn),
        changes_summary=(
            f"Logged Canine deployment #{obj.sn} — Dog: {obj.dog_name}, "
            f"Handler: {obj.f_num} {obj.rank} {obj.handler_name}, Book Out: {obj.book_out_ref}."
        ),
    )
    return _serialize(obj)


@router.put("/canine/{op_id}/book-back")
def update_canine_book_back(
    op_id: int,
    payload: CanineBookBackPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    obj = db.query(models.CanineOperation).filter(models.CanineOperation.id == op_id).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Canine operation record not found.")

    if not _is_global_canine_viewer(current_user):
        if _is_regional_canine_viewer(current_user):
            u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
            if str(obj.region or "").strip().upper() != u_reg:
                raise HTTPException(status_code=403, detail="Access Denied: Record belongs to another region.")
        else:
            u_stn_vars = set(_station_variants(getattr(current_user, "station", "")))
            if u_stn_vars and str(obj.station or "").strip().upper() not in u_stn_vars:
                raise HTTPException(status_code=403, detail="Access Denied: Record belongs to another station.")

    eat_now = now_eat()
    obj.book_back_ref = payload.book_back_ref.strip().upper()
    obj.book_back_time = (payload.book_back_time or "").strip() or eat_now.strftime("%H:%M:%S EAT")
    obj.deployment_outcome = (payload.deployment_outcome or "NO_TRACE").strip().upper()
    if payload.handler_remarks is not None:
        obj.handler_remarks = payload.handler_remarks.strip() or obj.handler_remarks
    db.commit()
    db.refresh(obj)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="CANINE_OPERATIONS",
        target_id=str(obj.sn),
        changes_summary=(
            f"Booked back Canine #{obj.sn} ({obj.dog_name}) — "
            f"Ref: {obj.book_back_ref} ({obj.book_back_time}), Outcome: {obj.deployment_outcome}."
        ),
    )
    return _serialize(obj)
