# routers/events_management.py
import os
import json
import secrets
import smtplib
from email.mime.text import MIMEText
from datetime import datetime, date
from typing import Optional, List, Dict, Any

import httpx
import pytz
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func, text

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1", tags=["Events Management & Canine"])

EAT_TZ = pytz.timezone("Africa/Nairobi")
_AUTH_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # omits ambiguous 0/O/1/I
_SCHEMA_VERIFIED = False

REQUEST_STATUSES = {
    "PENDING_ACTION",
    "PENDING_REVIEW",
    "RECOMMENDED_FOR_REVIEW",
    "DEFERRED",
    "REJECTED",
    "CLEARED",
}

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


def _ensure_events_schema(db: Session) -> None:
    """Idempotent additive migration for the upgraded Events Management columns."""
    global _SCHEMA_VERIFIED
    if _SCHEMA_VERIFIED:
        return
    try:
        table_name = models.EventManagement.__tablename__
        ddl_statements = [
            f"ALTER TABLE {table_name} ALTER COLUMN event_auth_no DROP NOT NULL",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS organiser_email VARCHAR(160)",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS ura_receipt_no VARCHAR(120)",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS ura_confirmed_at TIMESTAMP",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS request_status VARCHAR(40) DEFAULT 'PENDING_ACTION'",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS decision_notes TEXT",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS cleared_at TIMESTAMP",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS kmp_commander_remarks TEXT",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS kmp_commander_signed_by VARCHAR(160)",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS kmp_commander_at TIMESTAMP",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS rpc_remarks TEXT",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS rpc_signed_by VARCHAR(160)",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS rpc_at TIMESTAMP",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS dpc_acknowledgment TEXT",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS dpc_signed_by VARCHAR(160)",
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS dpc_at TIMESTAMP",
        ]
        for stmt in ddl_statements:
            db.execute(text(stmt))
        db.commit()
        _SCHEMA_VERIFIED = True
    except Exception as e:
        db.rollback()
        print(f"⚠️ Events schema check warning: {e}")


# ===================== ROLE & TIER RESOLVERS =====================
def _is_senior_events_officer(user) -> bool:
    """Restricts Events Management to Senior Officers, Director Ops & Clearance Desk."""
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}

    if fnum == "A/2408" or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "DIVISION_ADMIN", "DPC"}:
        return True
    if any(m in pos for m in (
        "DIRECTOR OPS", "DIRECTOR OPERATIONS", "KMP COMMANDER", "DEPUTY KMP COMMANDER",
        "KMP ADMIN", "RPC", "DEPUTY RPC", "REGIONAL ADMIN", "DPC", "DIVISION COMMANDER", "EVENT CLEARANCE"
    )):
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
        or any(m in pos for m in ("DIRECTOR OPS", "DIRECTOR OPERATIONS", "KMP COMMANDER", "DEPUTY KMP COMMANDER", "KMP ADMIN", "EVENT CLEARANCE"))
    )


def _resolve_command_capabilities(user) -> Dict[str, Any]:
    """
    Determines exact tier-gated capabilities for the logged-in officer.
    - Director Operations / Clearance Desk: Full intake, URA, & decision access; NO ground commander remarks.
    - KMP Commander: Can only submit KMP_COMMANDER_REMARKS (cascades to RPC).
    - RPC: Can only submit RPC_REMARKS (cascades to DPC).
    - DPC: Can only submit DPC_ACKNOWLEDGED ("Received for Action").
    - Super Admin (A/2408): Full access for oversight/testing.
    """
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()

    is_super = fnum == "A/2408" or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}
    is_director_ops = any(m in pos for m in ("DIRECTOR OPS", "DIRECTOR OPERATIONS", "EVENT CLEARANCE"))
    is_kmp_cmdr = any(m in pos for m in ("KMP COMMANDER", "DEPUTY KMP COMMANDER", "COMD KMP"))
    is_rpc = (
        role in {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN"}
        or any(m in pos for m in ("RPC", "DEPUTY RPC", "REGIONAL COMMANDER", "REGIONAL ADMIN"))
    )
    is_dpc = (
        role in {"DIVISION_ADMIN", "DPC"}
        or any(m in pos for m in ("DPC", "DIVISION COMMANDER", "DIV COMDR"))
    )

    allowed_command_actions: List[Dict[str, str]] = []
    if is_super or is_kmp_cmdr:
        allowed_command_actions.append({
            "value": "KMP_COMMANDER_REMARKS",
            "label": "KMP Commander Remarks — Forward to RPC with Instructions",
        })
    if is_super or is_rpc:
        allowed_command_actions.append({
            "value": "RPC_REMARKS",
            "label": "RPC Remarks — Forward to DPC for Implementation",
        })
    if is_super or is_dpc:
        allowed_command_actions.append({
            "value": "DPC_ACKNOWLEDGED",
            "label": "DPC Acknowledgment — Received for Action",
        })

    # Director Ops handles national/major clearance desk, NOT ground commander remarks
    if is_director_ops and not is_super:
        allowed_command_actions = []

    tier = "SUPER_ADMIN" if is_super else (
        "DIRECTOR_OPS" if is_director_ops else (
            "KMP_COMMANDER" if is_kmp_cmdr else (
                "RPC" if is_rpc else ("DPC" if is_dpc else "SENIOR_OFFICER")
            )
        )
    )

    return {
        "tier": tier,
        "can_manage_intake_and_decision": bool(is_super or is_director_ops or is_kmp_cmdr),
        "can_edit_ground_command_remarks": len(allowed_command_actions) > 0,
        "allowed_command_actions": allowed_command_actions,
    }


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
        if isinstance(val, (datetime, date)):
            out[col.key] = val.isoformat()
        else:
            out[col.key] = val
    return out


# ===================== ORGANISER EMAIL & SMS NOTIFIER =====================
def _send_organiser_notification_bg(
    organiser_email: Optional[str],
    organiser_phone: Optional[str],
    subject: str,
    body_text: str,
) -> None:
    """Dispatches Email (Resend -> SMTP fallback) and SMS (if gateway configured) in background."""
    email_addr = (organiser_email or "").strip()
    phone_num = (organiser_phone or "").strip()

    # 1. EMAIL DISPATCH
    if email_addr:
        email_sent = False
        resend_key = os.getenv("RESEND_API_KEY", "").strip()
        from_email = os.getenv("RESEND_FROM_EMAIL", "UPF Events Desk <onboarding@resend.dev>").strip()
        if resend_key:
            try:
                res = httpx.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
                    json={"from": from_email, "to": [email_addr], "subject": subject, "text": body_text},
                    timeout=10.0,
                )
                if res.status_code in (200, 201):
                    email_sent = True
            except Exception as e:
                print(f"⚠️ Events Resend email failed for {email_addr}: {e}")

        if not email_sent:
            smtp_user = os.getenv("SMTP_USER", "").strip()
            smtp_pass = os.getenv("SMTP_PASS", "").strip()
            smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
            smtp_port = int(os.getenv("SMTP_PORT", "587"))
            if smtp_user and smtp_pass:
                try:
                    msg = MIMEText(body_text)
                    msg["Subject"] = subject
                    msg["From"] = smtp_user
                    msg["To"] = email_addr
                    with smtplib.SMTP(smtp_host, smtp_port, timeout=12) as server:
                        server.starttls()
                        server.login(smtp_user, smtp_pass)
                        server.sendmail(smtp_user, [email_addr], msg.as_string())
                except Exception as e:
                    print(f"⚠️ Events SMTP email failed for {email_addr}: {e}")

    # 2. SMS DISPATCH (Africa's Talking / Custom SMS Gateway if configured)
    if phone_num:
        at_key = os.getenv("AFRICASTALKING_API_KEY", "").strip()
        at_user = os.getenv("AFRICASTALKING_USERNAME", "").strip()
        sms_webhook = os.getenv("SMS_GATEWAY_WEBHOOK_URL", "").strip()
        sms_text = f"{subject}: {body_text}"[:450]

        if at_key and at_user:
            try:
                httpx.post(
                    "https://api.africastalking.com/version1/messaging",
                    headers={"apiKey": at_key, "Accept": "application/json"},
                    data={"username": at_user, "to": phone_num, "message": sms_text},
                    timeout=10.0,
                )
            except Exception as e:
                print(f"⚠️ Events SMS (AT) failed for {phone_num}: {e}")
        elif sms_webhook:
            try:
                httpx.post(sms_webhook, json={"to": phone_num, "message": sms_text}, timeout=10.0)
            except Exception as e:
                print(f"⚠️ Events SMS webhook failed for {phone_num}: {e}")


def _build_liaison_instruction(region: str, station: str) -> str:
    reg_up = (region or "").strip().upper()
    stn_up = (station or "").strip().upper()
    if reg_up.startswith("KMP") or "KAMPALA" in reg_up:
        return (
            f"You are required to liaise with the KMP Commander, who cascades instructions from "
            f"Directorate of Operations to the RPC ({reg_up}) and downwards to the respective DPC ({stn_up}) "
            f"where the event is planned to take place."
        )
    return (
        f"You are required to liaise with the Regional Police Commander ({reg_up}), "
        f"who will coordinate with the respective DPC ({stn_up}) for ground security."
    )


# ===================== COMMAND COMMUNICATIONS DISPATCH =====================
def _find_aor_commanders(db: Session, region: str, station: str, target_tier: Optional[str] = None) -> List[str]:
    """Resolves KMP Commander, RPC, and/or DPC in the event's AOR."""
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
        if not u_fnum:
            continue

        is_kmp_cmd = any(m in u_pos for m in ("KMP COMMANDER", "DEPUTY KMP COMMANDER"))
        is_regional_cmd = u_reg == reg_up and (
            u_role in {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN"}
            or any(m in u_pos for m in ("RPC", "DEPUTY RPC", "REGIONAL ADMIN"))
        )
        is_div_dpc = u_reg == reg_up and u_stn == stn_up and (
            u_role in {"DIVISION_ADMIN", "DPC"} or "DPC" in u_pos or "DIVISION COMMANDER" in u_pos
        )

        if target_tier == "KMP_COMMANDER" and is_kmp_cmd:
            recipients.add(u_fnum)
        elif target_tier == "RPC" and is_regional_cmd:
            recipients.add(u_fnum)
        elif target_tier == "DPC" and is_div_dpc:
            recipients.add(u_fnum)
        elif target_tier is None and (is_kmp_cmd or is_regional_cmd or is_div_dpc):
            recipients.add(u_fnum)

    return sorted(recipients)


def _dispatch_event_assignment_comm(
    db: Session,
    event_obj: models.EventManagement,
    recipients: List[str],
    creator_sig: str,
    custom_subject: Optional[str] = None,
    custom_note: Optional[str] = None,
) -> bool:
    """Inserts a targeted ASSIGNMENT notification in Admin_Communication."""
    if not recipients:
        return False
    CommModel = getattr(models, "Admin_Communication", None) or getattr(models, "AdminCommunication", None)
    if not CommModel:
        return False

    try:
        nature = event_obj.nature_of_event_custom or event_obj.nature_of_event
        ev_date = event_obj.agreed_date or event_obj.planned_date
        ref_code = event_obj.event_auth_no or event_obj.clearance_request_no
        subject = custom_subject or f"ASSIGNMENT: Event Clearance {ref_code} — {event_obj.exact_address}"
        body = (
            f"EVENT CLEARANCE ASSIGNMENT\n"
            f"Auth No: {event_obj.event_auth_no or 'PENDING CLEARANCE'}\n"
            f"Request No: {event_obj.clearance_request_no}\n"
            f"Request Status: {getattr(event_obj, 'request_status', 'CLEARED')}\n"
            f"Nature: {nature}\n"
            f"Date: {ev_date}\n"
            f"AOR: {event_obj.region} / {event_obj.station}\n"
            f"Exact Address: {event_obj.exact_address}\n"
            f"Organiser: {event_obj.organiser_name or 'N/A'} ({event_obj.organiser_phone or 'N/A'})\n"
            f"{f'Command Instructions: {custom_note}' + chr(10) if custom_note else ''}"
            f"Open: /events-management?highlight={ref_code}\n"
            f"Issued By: {creator_sig}"
        )

        valid_cols = {c.key for c in CommModel.__table__.columns}
        data = {
            "msg_ref": ref_code,
            "sender_fnum": event_obj.created_by_fnum,
            "sender_name": creator_sig,
            "target_audience": "SPECIFIC_USER",
            "target_region": event_obj.region,
            "target_fnum": recipients,
            "message_type": "ASSIGNMENT",
            "subject": subject,
            "message": body,
            "status": "ACTIVE",
            "created_at": now_eat(),
        }
        safe_data = {k: v for k, v in data.items() if k in valid_cols}
        comm = CommModel(**safe_data)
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
    organiser_email: Optional[str] = None
    ura_receipt_no: Optional[str] = None


class EventUraConfirmPayload(BaseModel):
    ura_receipt_no: str


class EventDecisionPayload(BaseModel):
    request_status: str  # CLEARED, REJECTED, DEFERRED, RECOMMENDED_FOR_REVIEW, PENDING_REVIEW, PENDING_ACTION
    decision_notes: Optional[str] = None


class EventCommandCascadePayload(BaseModel):
    action_type: str  # KMP_COMMANDER_REMARKS | RPC_REMARKS | DPC_ACKNOWLEDGED
    remarks: str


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
    deployment_outcome: Optional[str] = "DISPATCHED"
    handler_remarks: Optional[str] = None


class CanineBookBackPayload(BaseModel):
    book_back_ref: str
    deployment_outcome: Optional[str] = "NO_TRACE"
    handler_remarks: Optional[str] = None


# ===================== EVENTS MANAGEMENT ENDPOINTS =====================
@router.get("/events/my-capabilities")
def get_my_events_capabilities(
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_senior_events_officer(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied.")
    return _resolve_command_capabilities(current_user)


@router.get("/events")
def list_events(
    region: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    request_status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_senior_events_officer(current_user):
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Events Management is strictly restricted to Senior Officers & Event Clearance Desk.",
        )
    _ensure_events_schema(db)

    q = db.query(models.EventManagement)
    if not _is_global_events_officer(current_user):
        u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        q = q.filter(func.upper(models.EventManagement.region) == u_reg)
    elif region and region.strip().upper() not in ("", "ALL", "ALL REGIONS"):
        q = q.filter(func.upper(models.EventManagement.region) == region.strip().upper())

    if status and status.strip().upper() not in ("", "ALL"):
        q = q.filter(func.upper(models.EventManagement.commander_status) == status.strip().upper())

    if request_status and request_status.strip().upper() not in ("", "ALL") and hasattr(models.EventManagement, "request_status"):
        q = q.filter(func.upper(models.EventManagement.request_status) == request_status.strip().upper())

    rows = q.order_by(models.EventManagement.id.desc()).all()
    return [_serialize(r) for r in rows]


@router.post("/events")
def create_event(
    payload: EventCreatePayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not _is_senior_events_officer(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Only Senior Officers / Clearance Desk can log events.")
    _ensure_events_schema(db)

    clean_req = payload.clearance_request_no.strip().upper()
    if db.query(models.EventManagement.id).filter(models.EventManagement.clearance_request_no == clean_req).first():
        raise HTTPException(status_code=409, detail=f"Clearance Request No '{clean_req}' already exists.")

    eat_now = now_eat()
    creator_sig = format_officer_sig(current_user)
    ura_receipt = (payload.ura_receipt_no or "").strip().upper() or None
    initial_req_status = "PENDING_REVIEW" if ura_receipt else "PENDING_ACTION"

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
        event_auth_no=None,  # Auto-generated ONLY when decision is toggled to CLEARED
        commander_status="PENDING_COMMANDER_REMARKS",
        created_by_fnum=str(current_user.fnum or "").strip().upper(),
        created_by_name=creator_sig,
    )
    if hasattr(obj, "organiser_email"):
        obj.organiser_email = (payload.organiser_email or "").strip() or None
    if hasattr(obj, "ura_receipt_no"):
        obj.ura_receipt_no = ura_receipt
        obj.ura_confirmed_at = eat_now if ura_receipt else None
    if hasattr(obj, "request_status"):
        obj.request_status = initial_req_status

    db.add(obj)
    db.flush()
    obj.sn = obj.id
    db.commit()
    db.refresh(obj)

    # Notify organiser via Email + SMS
    org_name = obj.organiser_name or "Organiser"
    if ura_receipt:
        subject = f"Event Clearance Request Pending Review — {clean_req}"
        msg = (
            f"Dear {org_name},\n\n"
            f"Your Event Clearance Request ({clean_req}) with URA Receipt ({ura_receipt}) has been received "
            f"and is now PENDING REVIEW.\n\nUganda Police Force — Events Clearance Desk."
        )
    else:
        subject = f"Event Clearance Request Received — {clean_req}"
        msg = (
            f"Dear {org_name},\n\n"
            f"Your Event Clearance Request ({clean_req}) has been received (Status: PENDING ACTION). "
            f"Please proceed to clear all requisite terms including URA Revenue and return with proof of payment "
            f"for final review.\n\nUganda Police Force — Events Clearance Desk."
        )
    background_tasks.add_task(
        _send_organiser_notification_bg,
        payload.organiser_email,
        obj.organiser_phone,
        subject,
        msg,
    )

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="CREATE",
        module="EVENTS_MANAGEMENT",
        target_id=clean_req,
        changes_summary=f"Logged Event Request {clean_req} at {obj.exact_address} ({obj.region}/{obj.station}) -> Status: {initial_req_status}.",
    )
    return _serialize(obj)


@router.patch("/events/{event_id}/ura-payment")
def confirm_ura_payment(
    event_id: int,
    payload: EventUraConfirmPayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Stage 2: Desk inputs URA Receipt / proof of terms -> auto-transitions status to PENDING_REVIEW."""
    caps = _resolve_command_capabilities(current_user)
    if not caps["can_manage_intake_and_decision"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Only Clearance Desk / Director Ops can confirm URA payment.")
    _ensure_events_schema(db)

    obj = db.query(models.EventManagement).filter(models.EventManagement.id == event_id).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Event not found.")

    receipt = payload.ura_receipt_no.strip().upper()
    if not receipt:
        raise HTTPException(status_code=400, detail="URA Payment Confirmation / Receipt number is required.")

    obj.ura_receipt_no = receipt
    obj.ura_confirmed_at = now_eat()
    obj.request_status = "PENDING_REVIEW"
    db.commit()
    db.refresh(obj)

    org_name = obj.organiser_name or "Organiser"
    background_tasks.add_task(
        _send_organiser_notification_bg,
        getattr(obj, "organiser_email", None),
        obj.organiser_phone,
        f"Event Clearance Pending Review — {obj.clearance_request_no}",
        (
            f"Dear {org_name},\n\n"
            f"Proof of payment (URA Ref: {receipt}) has been confirmed for your event request "
            f"({obj.clearance_request_no}). Your request is now PENDING REVIEW.\n\n"
            f"Uganda Police Force — Events Clearance Desk."
        ),
    )

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="EVENTS_MANAGEMENT",
        target_id=obj.clearance_request_no,
        changes_summary=f"Confirmed URA Receipt {receipt} for {obj.clearance_request_no} -> Status: PENDING_REVIEW.",
    )
    return _serialize(obj)


@router.patch("/events/{event_id}/decision")
def update_event_decision(
    event_id: int,
    payload: EventDecisionPayload,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Stage 3 & 4: Desk toggles Request Status. Toggling to CLEARED auto-generates event_auth_no and notifies Command + Organiser."""
    caps = _resolve_command_capabilities(current_user)
    if not caps["can_manage_intake_and_decision"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Only Clearance Desk / Director Ops can issue clearance decisions.")
    _ensure_events_schema(db)

    obj = db.query(models.EventManagement).filter(models.EventManagement.id == event_id).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Event not found.")

    new_status = payload.request_status.strip().upper()
    if new_status not in REQUEST_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid request status '{new_status}'.")

    eat_now = now_eat()
    actor_sig = format_officer_sig(current_user)
    obj.request_status = new_status
    obj.decision_notes = (payload.decision_notes or "").strip() or None

    recipients: List[str] = []
    if new_status == "CLEARED":
        if not obj.event_auth_no:
            obj.event_auth_no = _generate_unique_event_auth_no(db, eat_now.year)
        obj.cleared_at = eat_now
        db.commit()
        db.refresh(obj)

        # Notify KMP Commander (if Kampala) or Regional Commander + DPC
        target_tier = "KMP_COMMANDER" if str(obj.region or "").upper().startswith("KMP") else None
        recipients = _find_aor_commanders(db, obj.region, obj.station, target_tier=target_tier)
        if not recipients:
            recipients = _find_aor_commanders(db, obj.region, obj.station)
        sent = _dispatch_event_assignment_comm(db, obj, recipients, actor_sig)
        if sent:
            obj.notification_sent = True
            db.commit()
            db.refresh(obj)

        liaison_msg = _build_liaison_instruction(obj.region, obj.station)
        background_tasks.add_task(
            _send_organiser_notification_bg,
            getattr(obj, "organiser_email", None),
            obj.organiser_phone,
            f"EVENT CLEARED — Authorisation No: {obj.event_auth_no}",
            (
                f"Dear {obj.organiser_name or 'Organiser'},\n\n"
                f"Your request ({obj.clearance_request_no}) for the event at {obj.exact_address} has been CLEARED.\n"
                f"Event Authorisation Clearance Number: {obj.event_auth_no}\n\n"
                f"{liaison_msg}\n\n"
                f"Uganda Police Force — Events Clearance Desk."
            ),
        )
    else:
        db.commit()
        db.refresh(obj)
        background_tasks.add_task(
            _send_organiser_notification_bg,
            getattr(obj, "organiser_email", None),
            obj.organiser_phone,
            f"Event Clearance Update ({new_status}) — {obj.clearance_request_no}",
            (
                f"Dear {obj.organiser_name or 'Organiser'},\n\n"
                f"Update on your Event Clearance Request ({obj.clearance_request_no}):\n"
                f"Current Status: {new_status.replace('_', ' ')}\n"
                f"{f'Remarks: {obj.decision_notes}' + chr(10) if obj.decision_notes else ''}\n"
                f"Uganda Police Force — Events Clearance Desk."
            ),
        )

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="EVENTS_MANAGEMENT",
        target_id=obj.event_auth_no or obj.clearance_request_no,
        changes_summary=f"Decision on {obj.clearance_request_no} -> {new_status} (Auth No: {obj.event_auth_no or 'N/A'}).",
    )
    return {**_serialize(obj), "notified_officers": recipients}


@router.patch("/events/{event_id}/command-cascade")
def submit_command_cascade(
    event_id: int,
    payload: EventCommandCascadePayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Tier-gated Ground Command Cascade:
    - KMP_COMMANDER_REMARKS -> forwards to RPC
    - RPC_REMARKS -> forwards to DPC
    - DPC_ACKNOWLEDGED -> marks Received for Action
    """
    caps = _resolve_command_capabilities(current_user)
    allowed_values = {a["value"] for a in caps["allowed_command_actions"]}
    action = payload.action_type.strip().upper()

    if action not in allowed_values:
        raise HTTPException(
            status_code=403,
            detail=f"Clearance Denied: Your command tier ({caps['tier']}) is not authorized to submit '{action}'.",
        )
    _ensure_events_schema(db)

    obj = db.query(models.EventManagement).filter(models.EventManagement.id == event_id).first()
    if not obj:
        raise HTTPException(status_code=404, detail="Event not found.")

    clean_remarks = payload.remarks.strip()
    if not clean_remarks:
        raise HTTPException(status_code=400, detail="Command remarks / acknowledgment text is required.")

    eat_now = now_eat()
    sig = format_officer_sig(current_user)
    next_recipients: List[str] = []

    if action == "KMP_COMMANDER_REMARKS":
        obj.kmp_commander_remarks = clean_remarks
        obj.kmp_commander_signed_by = sig
        obj.kmp_commander_at = eat_now
        next_recipients = _find_aor_commanders(db, obj.region, obj.station, target_tier="RPC")
        _dispatch_event_assignment_comm(
            db, obj, next_recipients, sig,
            custom_subject=f"KMP COMMANDER DIRECTIVE (RPC ACTION): {obj.event_auth_no or obj.clearance_request_no}",
            custom_note=clean_remarks,
        )
    elif action == "RPC_REMARKS":
        obj.rpc_remarks = clean_remarks
        obj.rpc_signed_by = sig
        obj.rpc_at = eat_now
        next_recipients = _find_aor_commanders(db, obj.region, obj.station, target_tier="DPC")
        _dispatch_event_assignment_comm(
            db, obj, next_recipients, sig,
            custom_subject=f"RPC DIRECTIVE (DPC IMPLEMENTATION): {obj.event_auth_no or obj.clearance_request_no}",
            custom_note=clean_remarks,
        )
    elif action == "DPC_ACKNOWLEDGED":
        obj.dpc_acknowledgment = clean_remarks
        obj.dpc_signed_by = sig
        obj.dpc_at = eat_now

    db.commit()
    db.refresh(obj)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="EVENTS_MANAGEMENT",
        target_id=obj.event_auth_no or obj.clearance_request_no,
        changes_summary=f"Command Cascade [{action}] by {sig} on {obj.event_auth_no or obj.clearance_request_no}.",
    )
    return {**_serialize(obj), "cascaded_to": next_recipients}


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
        target_id=obj.event_auth_no or obj.clearance_request_no,
        changes_summary=f"Submitted AOR Commander remarks on {obj.event_auth_no or obj.clearance_request_no} -> Status: {st}.",
    )
    return _serialize(obj)


# ===================== CANINE OPERATIONS ENDPOINTS =====================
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
    rows = q.order_by(models.CanineOperation.id.desc()).all()
    return [_serialize(r) for r in rows]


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
        book_back_time=eat_now.strftime("%H:%M:%S EAT") if payload.book_back_ref else None,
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
    obj.book_back_time = eat_now.strftime("%H:%M:%S EAT")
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
        changes_summary=f"Booked back Canine #{obj.sn} ({obj.dog_name}) — Ref: {obj.book_back_ref}, Outcome: {obj.deployment_outcome}.",
    )
    return _serialize(obj)
