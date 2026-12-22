# routers/events_canine.py
import json
import secrets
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

router = APIRouter(prefix="/api/v1", tags=["Events Management & Canine"])

EAT_TZ = pytz.timezone("Africa/Nairobi")
_AUTH_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # omits ambiguous 0/O/1/I

REGIONAL_HIERARCHY = {
    "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
    "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
    "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
    "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "FLYING SQUAD", "CRIME INTELLIGENCE"],
    "POLICE HEADQUARTERS": ["NAGURU"],
}


def now_eat() -> datetime:
    return datetime.now(EAT_TZ).replace(tzinfo=None)


def format_officer_sig(user) -> str:
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    rank = str(getattr(user, "rank", "") or "").strip().upper()
    name = str(getattr(user, "name", "") or "").strip().upper()
    return " ".join(part for part in (fnum, rank, name) if part) or "UNKNOWN OFFICER"


def _is_senior_events_officer(user) -> bool:
    """Strictly restricts Events Management to Senior Officers & Event Clearance Desk."""
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}

    if fnum == "A/2408" or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "DIVISION_ADMIN"}:
        return True
    if any(m in pos for m in ("KMP COMMANDER", "DEPUTY KMP COMMANDER", "KMP ADMIN", "RPC", "DEPUTY RPC", "REGIONAL ADMIN", "DPC", "DIVISION COMMANDER", "EVENT CLEARANCE")):
        return True
    if isinstance(perms, dict) and (perms.get("acc_events_management") is True or perms.get("global_open") is True):
        return True
    return False


def _is_global_events_officer(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return (
        fnum == "A/2408"
        or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}
        or any(m in pos for m in ("KMP COMMANDER", "DEPUTY KMP COMMANDER", "KMP ADMIN", "EVENT CLEARANCE"))
    )


def _generate_unique_event_auth_no(db: Session, year: int) -> str:
    for _ in range(12):
        g1 = "".join(secrets.choice(_AUTH_ALPHABET) for _ in range(4))
        g2 = "".join(secrets.choice(_AUTH_ALPHABET) for _ in range(4))
        g3 = "".join(secrets.choice(_AUTH_ALPHABET) for _ in range(4))
        candidate = f"KMP-EVT-{year}-{g1}-{g2}-{g3}"
        exists = db.query(models.EventManagement.id).filter(
            models.EventManagement.event_auth_no == candidate
        ).first()
        if not exists:
            return candidate
    raise HTTPException(status_code=500, detail="Could not generate unique Event Authorisation Number.")


def _serialize(obj) -> dict:
    out = {}
    for col in obj.__table__.columns:
        val = getattr(obj, col.key)
        out[col.key] = val.isoformat() if isinstance(val, (datetime, date)) else val
    return out


def _find_aor_commanders(db: Session, region: str, station: str) -> List[str]:
    """
    Strictly resolves RPC, Deputy RPC, Regional Admin (same region)
    and DPC / Division Commander (same region & station).
    """
    reg_up = (region or "").strip().upper()
    stn_up = (station or "").strip().upper().replace(" HEADQUARTERS", "").replace(" HQ", "")

    users = db.query(models.Users).filter(models.Users.is_approved == True).all()
    recipients = set()
    for u in users:
        u_role = str(getattr(u, "role", "") or "").strip().upper()
        u_pos = str(getattr(u, "position", "") or "").strip().upper()
        u_reg = str(getattr(u, "region", "") or "").strip().upper()
        u_stn = str(getattr(u, "station", "") or "").strip().upper().replace(" HEADQUARTERS", "").replace(" HQ", "")
        u_fnum = str(getattr(u, "fnum", "") or "").strip().upper()

        if not u_fnum or u_reg != reg_up:
            continue

        is_regional_cmd = (
            u_role in {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN"}
            or any(m in u_pos for m in ("RPC", "DEPUTY RPC", "REGIONAL ADMIN"))
        )
        is_div_dpc = (
            u_stn == stn_up
            and (u_role == "DIVISION_ADMIN" or "DPC" in u_pos or "DIVISION COMMANDER" in u_pos)
        )
        if is_regional_cmd or is_div_dpc:
            recipients.add(u_fnum)

    return sorted(recipients)


def _dispatch_event_assignment_comm(db: Session, event_obj: models.EventManagement, recipients: List[str], creator_sig: str) -> bool:
    if not recipients:
        return False
    CommModel = getattr(models, "Admin_Communication", None) or getattr(models, "AdminCommunication", None)
    if not CommModel:
        return False

    try:
        nature = event_obj.nature_of_event_custom or event_obj.nature_of_event
        ev_date = event_obj.agreed_date or event_obj.planned_date
        subject = f"ASSIGNMENT: Event Clearance {event_obj.event_auth_no} — {event_obj.exact_address}"
        body = (
            f"EVENT CLEARANCE ASSIGNMENT\n"
            f"Auth No: {event_obj.event_auth_no}\n"
            f"Request No: {event_obj.clearance_request_no}\n"
            f"Nature: {nature}\n"
            f"Date: {ev_date}\n"
            f"AOR: {event_obj.region} / {event_obj.station}\n"
            f"Exact Address: {event_obj.exact_address}\n"
            f"Organiser: {event_obj.organiser_name or 'N/A'} ({event_obj.organiser_phone or 'N/A'})\n"
            f"Action Required: Post-event remarks by AOR Commander.\n"
            f"Open: /events-management?highlight={event_obj.event_auth_no}\n"
            f"Issued By: {creator_sig}"
        )

        valid_cols = {c.key for c in CommModel.__table__.columns}
        data = {
            "category": "ASSIGNMENT",
            "title": subject,
            "subject": subject,
            "message": body,
            "body": body,
            "sender_fnum": event_obj.created_by_fnum,
            "sender_name": creator_sig,
            "target_region": event_obj.region,
            "region": event_obj.region,
            "target_station": event_obj.station,
            "station": event_obj.station,
            "target_recipients": json.dumps(recipients),
            "recipients": ",".join(recipients),
            "action_route": f"/events-management?highlight={event_obj.event_auth_no}",
            "created_at": now_eat(),
        }
        safe_data = {k: v for k, v in data.items() if k in valid_cols}
        db.add(CommModel(**safe_data))
        db.commit()
        return True
    except Exception as e:
        db.rollback()
        print(f"⚠️ Failed to dispatch Event ASSIGNMENT communication: {e}")
        return False


# ===================== PAYLOADS =====================
class EventCreatePayload(BaseModel):
    clearance_request_no: str
    nature_of_event: str
    nature_of_event_custom: Optional[str] = None
    planned_date: str
    agreed_date: Optional[str] = None
    region: str
    station: str
    exact_address: str
    organiser_name: Optional[str] = None
    organiser_phone: Optional[str] = None


class EventCommanderRemarksPayload(BaseModel):
    commander_status: str
    incident_details: Optional[str] = None
    improvement_suggestions: Optional[str] = None
    postpone_cancel_reason: Optional[str] = None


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


# ===================== EVENTS MANAGEMENT ROUTES =====================
@router.get("/events")
def list_events(
    region: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_senior_events_officer(current_user):
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Events Management is strictly restricted to Senior Officers & Event Clearance Desk.",
        )

    q = db.query(models.EventManagement)
    if not _is_global_events_officer(current_user):
        u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        q = q.filter(func.upper(models.EventManagement.region) == u_reg)
    elif region and region.strip().upper() not in ("", "ALL", "ALL REGIONS"):
        q = q.filter(func.upper(models.EventManagement.region) == region.strip().upper())

    if status and status.strip().upper() not in ("", "ALL"):
        q = q.filter(func.upper(models.EventManagement.commander_status) == status.strip().upper())

    return [_serialize(r) for r in q.order_by(models.EventManagement.id.desc()).all()]


@router.post("/events")
def create_event(
    payload: EventCreatePayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_senior_events_officer(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Only Senior Officers / Clearance Desk can log events.")

    clean_req = payload.clearance_request_no.strip().upper()
    if db.query(models.EventManagement.id).filter(models.EventManagement.clearance_request_no == clean_req).first():
        raise HTTPException(status_code=409, detail=f"Clearance Request No '{clean_req}' already exists.")

    eat_now = now_eat()
    auth_no = _generate_unique_event_auth_no(db, eat_now.year)
    creator_sig = format_officer_sig(current_user)

    obj = models.EventManagement(
        date_created=eat_now.date(),
        time_created=eat_now.strftime("%H:%M:%S EAT"),
        created_at=eat_now,
        clearance_request_no=clean_req,
        nature_of_event=payload.nature_of_event.strip().upper(),
        nature_of_event_custom=(payload.nature_of_event_custom or "").strip().upper() or None,
        planned_date=date.fromisoformat(payload.planned_date),
        agreed_date=date.fromisoformat(payload.agreed_date) if payload.agreed_date else None,
        region=payload.region.strip().upper(),
        station=payload.station.strip().upper(),
        exact_address=payload.exact_address.strip(),
        organiser_name=(payload.organiser_name or "").strip().upper() or None,
        organiser_phone=(payload.organiser_phone or "").strip() or None,
        event_auth_no=auth_no,
        commander_status="PENDING_COMMANDER_REMARKS",
        created_by_fnum=str(current_user.fnum or "").strip().upper(),
        created_by_name=creator_sig,
    )
    db.add(obj)
    db.flush()
    obj.sn = obj.id
    db.commit()
    db.refresh(obj)

    recipients = _find_aor_commanders(db, obj.region, obj.station)
    if _dispatch_event_assignment_comm(db, obj, recipients, creator_sig):
        obj.notification_sent = True
        db.commit()
        db.refresh(obj)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="CREATE",
        module="EVENTS_MANAGEMENT",
        target_id=auth_no,
        changes_summary=f"Created event {auth_no} (Req: {clean_req}) at {obj.exact_address} ({obj.region}/{obj.station}). Notified AOR: {', '.join(recipients) or 'NONE'}.",
    )
    return {**_serialize(obj), "notified_officers": recipients}


@router.put("/events/{event_id}/remarks")
def submit_commander_remarks(
    event_id: int,
    payload: EventCommanderRemarksPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_senior_events_officer(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Only AOR Senior Officers can submit event remarks.")

    obj = db.query(models.EventManagement).filter(models.EventManagement.id == event_id).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Event not found.")

    st = payload.commander_status.strip().upper()
    if st not in {"SUCCESSFULLY_DONE", "CONDUCTED_WITH_INCIDENTS", "POSTPONED", "CANCELLED"}:
        raise HTTPException(status_code=400, detail=f"Invalid status '{st}'.")

    if st in {"POSTPONED", "CANCELLED"} and not (payload.postpone_cancel_reason or "").strip():
        raise HTTPException(status_code=400, detail="A mandatory reason must be provided when an event is Postponed or Cancelled.")

    obj.commander_status = st
    obj.incident_details = (payload.incident_details or "").strip() or None
    obj.improvement_suggestions = (payload.improvement_suggestions or "").strip() or None
    obj.postpone_cancel_reason = (payload.postpone_cancel_reason or "").strip() or None
    obj.commander_remarks_by = format_officer_sig(current_user)
    obj.commander_remarks_at = now_eat()
    db.commit()
    db.refresh(obj)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="EVENTS_MANAGEMENT",
        target_id=obj.event_auth_no,
        changes_summary=f"Submitted AOR Commander remarks on {obj.event_auth_no} -> Status: {st}.",
    )
    return _serialize(obj)


# ===================== CANINE OPERATIONS ROUTES =====================
@router.get("/canine")
def list_canine_ops(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    q = db.query(models.CanineOperation)
    if region and region.strip().upper() not in ("", "ALL", "ALL REGIONS"):
        q = q.filter(func.upper(models.CanineOperation.region) == region.strip().upper())
    if station and station.strip().upper() not in ("", "ALL", "ALL STATIONS"):
        q = q.filter(func.upper(models.CanineOperation.station) == station.strip().upper())
    return [_serialize(r) for r in q.order_by(models.CanineOperation.id.desc()).all()]


@router.get("/canine/charge-office-ref-lookup")
def lookup_charge_office_ref(
    ref_no: str = Query(..., min_length=2),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Resolves a Charge Office handover/SD reference and its exact recorded EAT time."""
    clean_ref = ref_no.strip().upper()
    HandoverModel = getattr(models, "ChargeOfficeHandover", None) or getattr(models, "Charge_Office_Handovers", None)
    CrimeModel = getattr(models, "CrimeReport", None) or getattr(models, "Crime_Reports", None)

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
            q = q.filter(func.upper(ModelCls.station) == station.strip().upper())

        row = q.order_by(getattr(ModelCls, "id", getattr(ModelCls, "created_at")).desc()).first()
        if row:
            rec_time = None
            for t_col in ("time_recorded", "time_created", "book_time"):
                if t_col in cols and getattr(row, t_col):
                    rec_time = str(getattr(row, t_col))
                    break
            if not rec_time and "created_at" in cols and getattr(row, "created_at"):
                dt = getattr(row, "created_at")
                rec_time = dt.astimezone(EAT_TZ).strftime("%H:%M:%S EAT") if getattr(dt, "tzinfo", None) else dt.strftime("%H:%M:%S EAT")
            return {
                "found": True,
                "ref_no": clean_ref,
                "recorded_time": rec_time or now_eat().strftime("%H:%M:%S EAT"),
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
    obj = models.CanineOperation(
        date_created=eat_now.date(),
        time_created=eat_now.strftime("%H:%M:%S EAT"),
        created_at=eat_now,
        f_num=payload.f_num.strip().upper(),
        rank=payload.rank.strip().upper(),
        handler_name=payload.handler_name.strip().upper(),
        dog_name=payload.dog_name.strip().upper(),
        region=(payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper(),
        station=(payload.station or getattr(current_user, "station", "") or "").strip().upper(),
        nature_of_incident=payload.nature_of_incident.strip().upper(),
        nature_of_incident_custom=(payload.nature_of_incident_custom or "").strip().upper() or None,
        incident_reference=(payload.incident_reference or "").strip().upper() or None,
        book_out_ref=payload.book_out_ref.strip().upper(),
        book_back_ref=(payload.book_back_ref or "").strip().upper() or None,
        book_back_time=(payload.book_back_time or (eat_now.strftime("%H:%M:%S EAT") if payload.book_back_ref else None)),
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
        changes_summary=f"Logged Canine deployment #{obj.sn} — Dog: {obj.dog_name}, Handler: {obj.f_num} {obj.rank} {obj.handler_name}, Book Out: {obj.book_out_ref}.",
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
        changes_summary=f"Booked back Canine #{obj.sn} ({obj.dog_name}) — Ref: {obj.book_back_ref} ({obj.book_back_time}), Outcome: {obj.deployment_outcome}.",
    )
    return _serialize(obj)
