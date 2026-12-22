# routers/events_management.py
import json
import secrets
from datetime import datetime, date
from typing import Optional, List
import pytz
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1", tags=["Events Management"])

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
    """Strictly restricts Events Management to Senior Officers & authorized Clearance Desk."""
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
    """Inserts a targeted ASSIGNMENT notification in Admin_Communication matching app/models.py."""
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
            f"<p><strong>EVENT CLEARANCE ASSIGNMENT</strong></p>"
            f"<p><strong>Auth No:</strong> {event_obj.event_auth_no}<br/>"
            f"<strong>Request No:</strong> {event_obj.clearance_request_no}<br/>"
            f"<strong>Nature:</strong> {nature}<br/>"
            f"<strong>Date:</strong> {ev_date}<br/>"
            f"<strong>AOR:</strong> {event_obj.region} / {event_obj.station}<br/>"
            f"<strong>Exact Address:</strong> {event_obj.exact_address}<br/>"
            f"<strong>Organiser:</strong> {event_obj.organiser_name or 'N/A'} ({event_obj.organiser_phone or 'N/A'})<br/>"
            f"<strong>Action Required:</strong> Post-event remarks by AOR Commander.<br/>"
            f"<strong>Open:</strong> /events-management?highlight={event_obj.event_auth_no}<br/>"
            f"<strong>Issued By:</strong> {creator_sig}</p>"
        )

        comm = CommModel(
            msg_ref=event_obj.event_auth_no,
            sender_fnum=event_obj.created_by_fnum,
            sender_name=creator_sig,
            target_audience="SPECIFIC_USER",
            target_region=event_obj.region,
            target_fnum=recipients,
            message_type="ASSIGNMENT",
            subject=subject,
            message=body,
            status="ACTIVE",
            created_at=now_eat(),
        )
        db.add(comm)
        db.commit()
        return True
    except Exception as e:
        db.rollback()
        print(f"⚠️ Failed to dispatch Event ASSIGNMENT communication: {e}")
        return False


# ===================== SCHEMAS =====================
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


# ===================== EVENTS MANAGEMENT ENDPOINTS =====================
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

    rows = q.order_by(models.EventManagement.id.desc()).all()
    return [_serialize(r) for r in rows]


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
    sent = _dispatch_event_assignment_comm(db, obj, recipients, creator_sig)
    if sent:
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
    allowed = {"SUCCESSFULLY_DONE", "CONDUCTED_WITH_INCIDENTS", "POSTPONED", "CANCELLED"}
    if st not in allowed:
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
