# routers/charge_office_handover.py
import hmac
import io
import json
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import database, models
from app.database import get_logs_db
from services.charge_office_handover import (
    CHARGE_OFFICE_MAX_CONCURRENT_SESSIONS,
    CHARGE_OFFICE_SHIFT_HOURS,
    DESK_OTP_EXPIRY_MINUTES,
    _CHARGE_OFFICE_LOCK,
    _log_activity,
    _prune_expired_db_sessions,
    _serialize_desk_session,
    _station_variants,
    apply_charge_office_handover,
    build_encrypted_charge_office_zip,
    build_station_desks_board,
    close_charge_office_session,
    generate_desk_otp,
    get_all_active_charge_office_stations,
    get_charge_office_context_payload,
    get_eat_now_naive,
    is_charge_office_user,
    mask_phone,
    normalize_co_fnum,
    open_charge_office_session,
    resolve_station_oc_from_nominal_roll,
    validate_active_charge_office_session,
)
from services.desk_otp_notifier import send_charge_office_desk_otp

router = APIRouter(prefix="/api/v1/charge-office", tags=["Charge Office Handover"])

DESK_OTP_RESEND_COOLDOWN_SECONDS = 60
DESK_OTP_MAX_ATTEMPTS = 5
_OTP_FAILED_ATTEMPTS: Dict[str, int] = {}
RECLAIMABLE_TIMEOUT_REASONS = ("SESSION_INACTIVITY_TIMEOUT",)

REGIONAL_HIERARCHY: Dict[str, List[str]] = {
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

ALL_SD_ACTIONS: List[str] = [
    "DUTY HANDOVER",
    "DUTY TAKEOVER",
    "BOOK ON DUTY",
    "BOOK OFF / OUT OF DUTY",
    "BOOK OUT",
    "BOOK BACK",
    "PROPERTY/ITEM HANDOVER",
    "EXHIBIT HANDOVER",
    "GENERAL SD ENTRY",
    "CLOSE SD",
    "OPEN SD",
]

SD_ACTION_ALIASES = {
    "GENERAL ENTRY": "GENERAL SD ENTRY",
    "GENERAL": "GENERAL SD ENTRY",
    "BOOK OFF": "BOOK OFF / OUT OF DUTY",
    "OUT OF DUTY": "BOOK OFF / OUT OF DUTY",
}

CANINE_HANDOFF_ACTIONS = {
    "BOOK OUT",
    "BOOK BACK",
    "BOOK ON DUTY",
    "BOOK OFF / OUT OF DUTY",
    "GENERAL SD ENTRY",
}

def _is_red_ink_shift_label(shift_label: Optional[str]) -> bool:
    lbl = str(shift_label or "").strip().upper()
    return ("DUTY HANDOVER" in lbl) or ("EXHIBIT" in lbl)

def _current_user_dep(
    request: Request,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
):
    import auth as auth_module

    return auth_module.get_current_user(request=request, token=None, db=db, logs_db=logs_db)


def _find_reclaimable_desk_row(
    db: Session, station: str, desk_number: int, now_dt: datetime
) -> Optional[models.ChargeOfficeDeskSession]:
    active_rows = _prune_expired_db_sessions(db, station, now_dt)
    active_locked = next(
        (
            r for r in active_rows
            if int(r.desk_number) == int(desk_number)
            and r.is_verified
            and (not r.shift_expires_at or now_dt < r.shift_expires_at)
        ),
        None,
    )
    if active_locked:
        return active_locked

    return (
        db.query(models.ChargeOfficeDeskSession)
        .filter(
            func.upper(models.ChargeOfficeDeskSession.station) == station,
            models.ChargeOfficeDeskSession.desk_number == int(desk_number),
            models.ChargeOfficeDeskSession.active == False,
            models.ChargeOfficeDeskSession.is_verified == True,
            models.ChargeOfficeDeskSession.ended_reason.in_(RECLAIMABLE_TIMEOUT_REASONS),
            models.ChargeOfficeDeskSession.shift_expires_at > now_dt,
        )
        .order_by(models.ChargeOfficeDeskSession.id.desc())
        .first()
    )


# ====================================================================
# GATEWAY 1 & GATEWAY 2 ENDPOINTS (DESK TOGGLE + PERSONAL PHONE CODE)
# ====================================================================
class DeskToggleRequest(BaseModel):
    desk_number: int
    force_resend: bool = False
    officer_email: Optional[str] = None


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

    locked_row = _find_reclaimable_desk_row(db, station, payload.desk_number, now_dt)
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

    duty_officer_data: Dict[str, Any] = {}
    if getattr(my_row, "duty_officer_json", None):
        try:
            parsed_do = json.loads(my_row.duty_officer_json)
            if isinstance(parsed_do, dict):
                duty_officer_data = parsed_do
        except Exception:
            duty_officer_data = {}

    target_phone = (
        str(duty_officer_data.get("phone") or "").strip()
        or str(my_row.desk_officer_phone or "").strip()
    )
    target_name = (
        f"{duty_officer_data.get('rank') or my_row.duty_officer_rank or ''} "
        f"{duty_officer_data.get('name') or my_row.duty_officer_name or ''}"
    ).strip() or f"{my_row.desk_officer_rank or ''} {my_row.desk_officer_name or ''}".strip()

    same_desk = int(my_row.desk_number or 0) == int(payload.desk_number)
    has_live_otp = bool(
        my_row.otp_code and my_row.otp_expires_at and now_dt < my_row.otp_expires_at
    )

    my_row.desk_number = int(payload.desk_number)
    my_row.desk_label = f"DESK {int(payload.desk_number)}"
    my_row.last_seen_at = now_dt

    ok, failures, _exempt_reason = _verify_desk_session_nominal_roll(db, station, my_row, current_user)
    if not ok:
        raise HTTPException(
            status_code=403,
            detail={
                "message": f"Charge Office activation denied: listed personnel do not match {station}'s active Nominal Roll.",
                "station": station,
                "unverified_personnel": failures,
            },
        )

    if same_desk and has_live_otp and not payload.force_resend:
        db.commit()
        db.refresh(my_row)
        sms_result = {
            "sent": True,
            "mode": "REUSED_ACTIVE_OTP",
            "masked_phone": mask_phone(target_phone),
            "reused": True,
        }
    else:
        if same_desk and has_live_otp and payload.force_resend:
            issued_at = my_row.otp_expires_at - timedelta(minutes=DESK_OTP_EXPIRY_MINUTES)
            elapsed_sec = int((now_dt - issued_at).total_seconds())
            if elapsed_sec < DESK_OTP_RESEND_COOLDOWN_SECONDS:
                wait_sec = DESK_OTP_RESEND_COOLDOWN_SECONDS - elapsed_sec
                raise HTTPException(
                    status_code=429,
                    detail=f"Please wait {wait_sec} seconds before requesting a new verification code.",
                )

        otp_code = generate_desk_otp()
        my_row.otp_code = otp_code
        my_row.otp_expires_at = now_dt + timedelta(minutes=DESK_OTP_EXPIRY_MINUTES)
        db.commit()
        db.refresh(my_row)

        with _CHARGE_OFFICE_LOCK:
            _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)

        # 1. Email Priority: Gate Override -> Duty Officer -> Orderly Sgt -> Station Account
        officer_email = (
            (payload.officer_email or "").strip()
            or str(duty_officer_data.get("email") or "").strip()
            or None
        )

        if not officer_email:
            for lookup_fnum in [
                str(my_row.duty_officer_fnum or duty_officer_data.get("fnum") or "").strip().upper(),
                str(my_row.desk_officer_fnum or "").strip().upper(),
            ]:
                if not lookup_fnum:
                    continue
                user_match = (
                    db.query(models.Users)
                    .filter(func.upper(models.Users.fnum) == lookup_fnum)
                    .first()
                )
                if user_match and getattr(user_match, "email", None):
                    officer_email = str(user_match.email).strip()
                    break
                nom_match = (
                    db.query(models.NominalRoll)
                    .filter(func.upper(models.NominalRoll.f_num) == lookup_fnum)
                    .first()
                )
                if nom_match and getattr(nom_match, "email", None):
                    officer_email = str(nom_match.email).strip()
                    break

        if not officer_email and getattr(current_user, "email", None):
            officer_email = str(current_user.email).strip()

        sms_result = send_charge_office_desk_otp(
            phone=target_phone,
            email=officer_email,
            station=station,
            region=str(my_row.region or current_user.region or "KMP"),
            desk_label=my_row.desk_label,
            officer_name=target_name,
            otp_code=otp_code,
            expiry_minutes=DESK_OTP_EXPIRY_MINUTES,
        )

        if not sms_result.get("sent"):
            my_row.otp_code = None
            my_row.otp_expires_at = None
            db.commit()
            raise HTTPException(
                status_code=503,
                detail="Unable to deliver desk verification OTP via Email or SMS. Check gateway settings and officer contact details.",
            )

    serialized = _serialize_desk_session(my_row)
    return {
        "status": "code_sent",
        "desk_number": my_row.desk_number,
        "desk_label": my_row.desk_label,
        "otp_expires_in_seconds": serialized.get("otp_expires_in_seconds", DESK_OTP_EXPIRY_MINUTES * 60),
        "sms_dispatch": sms_result,
        "active_session": serialized,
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
        other_locked = _find_reclaimable_desk_row(db, station, payload.desk_number, now_dt)
        if other_locked and other_locked.jti != sess["jti"]:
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

        ok, failures, exempt_reason = _verify_desk_session_nominal_roll(db, station, my_row, current_user)
        if not ok:
            raise HTTPException(
                status_code=403,
                detail={
                    "message": f"Charge Office lock denied: listed personnel do not match {station}'s active Nominal Roll.",
                    "station": station,
                    "unverified_personnel": failures,
                },
            )


        if not my_row.otp_code or not my_row.otp_expires_at or now_dt > my_row.otp_expires_at:
            _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)
            raise HTTPException(
                status_code=400, detail="Verification code expired. Toggle your desk again to receive a fresh code."
            )

        submitted_code = str(payload.code or "").strip()
        expected_code = str(my_row.otp_code or "").strip()
        if not hmac.compare_digest(submitted_code, expected_code):
            attempts = _OTP_FAILED_ATTEMPTS.get(my_row.jti, 0) + 1
            if attempts >= DESK_OTP_MAX_ATTEMPTS:
                _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)
                my_row.otp_code = None
                my_row.otp_expires_at = None
                db.commit()
                raise HTTPException(
                    status_code=429,
                    detail="Too many incorrect attempts. Verification code invalidated — request a fresh code.",
                )
            _OTP_FAILED_ATTEMPTS[my_row.jti] = attempts
            remaining = DESK_OTP_MAX_ATTEMPTS - attempts
            raise HTTPException(
                status_code=400,
                detail=f"Invalid verification code. {remaining} attempt(s) remaining.",
            )

        _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)
        my_row.is_verified = True
        my_row.verified_at = now_dt
        my_row.last_seen_at = now_dt
        my_row.otp_code = None
        my_row.otp_expires_at = None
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

    oc_resolved = resolve_station_oc_from_nominal_roll(
        db, station, str(my_row.region or current_user.region or "KMP HEADQUARTERS")
    )
    serialized["oc_station"] = {
        **(serialized.get("oc_station") or {}),
        **oc_resolved,
    }
    serialized["oc_contact"] = oc_resolved.get("phone") or ""
    serialized["oc_email"] = oc_resolved.get("email") or ""

    return {
        "status": "verified",
        "message": f"{my_row.desk_label} verified and locked to {my_row.desk_officer_rank} {my_row.desk_officer_name}.",
        "active_session": serialized,
        "desks_board": build_station_desks_board(db, station, my_row.jti),
    }


# ====================================================================
# REGAIN ACCESS OTP ENDPOINTS (RESUME RUNNING 12-HOUR DESK SHIFT)
# ====================================================================
class DeskRegainOtpRequest(BaseModel):
    desk_number: int
    officer_fnum: str
    officer_email: Optional[str] = None
    force_resend: bool = False


class DeskRegainVerifyRequest(BaseModel):
    desk_number: int
    officer_fnum: str
    code: str


@router.post("/desks/request-regain-otp")
def request_desk_regain_otp(
    payload: DeskRegainOtpRequest,
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Regain Access OTP applies only to Charge Office accounts.")

    sess = getattr(current_user, "_charge_office_session", None)
    if not sess:
        raise HTTPException(status_code=401, detail="Charge Office session not found. Please sign in again.")

    now_dt = get_eat_now_naive()
    station = str(current_user.station or "HQ").strip().upper()

    locked_row = _find_reclaimable_desk_row(db, station, payload.desk_number, now_dt)
    if not locked_row:
        raise HTTPException(
            status_code=404,
            detail=f"{station} DESK {payload.desk_number} does not have an active locked 12-hour shift. You can toggle it directly.",
        )

    requested_fnum = str(payload.officer_fnum or "").strip().upper()
    owner_fnum = str(locked_row.desk_officer_fnum or "").strip().upper()
    if not requested_fnum or requested_fnum != owner_fnum:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Access Denied: DESK {payload.desk_number} is locked to "
                f"{locked_row.desk_officer_rank} {locked_row.desk_officer_name} ({owner_fnum}). "
                f"Only the active desk officer can regain access via OTP."
            ),
        )

    my_row = (
        db.query(models.ChargeOfficeDeskSession)
        .filter(models.ChargeOfficeDeskSession.jti == sess["jti"])
        .first()
    )
    if not my_row:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")

    same_desk = int(my_row.desk_number or 0) == int(payload.desk_number)
    has_live_otp = bool(
        my_row.otp_code and my_row.otp_expires_at and now_dt < my_row.otp_expires_at
    )

    if same_desk and has_live_otp and payload.force_resend:
        issued_at = my_row.otp_expires_at - timedelta(minutes=DESK_OTP_EXPIRY_MINUTES)
        elapsed_sec = int((now_dt - issued_at).total_seconds())
        if elapsed_sec < DESK_OTP_RESEND_COOLDOWN_SECONDS:
            wait_sec = DESK_OTP_RESEND_COOLDOWN_SECONDS - elapsed_sec
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {wait_sec} seconds before requesting a new Regain Access OTP.",
            )

    otp_code = generate_desk_otp()
    my_row.desk_number = int(locked_row.desk_number)
    my_row.desk_label = locked_row.desk_label or f"DESK {int(locked_row.desk_number)}"
    my_row.otp_code = otp_code
    my_row.otp_expires_at = now_dt + timedelta(minutes=DESK_OTP_EXPIRY_MINUTES)
    my_row.last_seen_at = now_dt
    db.commit()
    db.refresh(my_row)

    with _CHARGE_OFFICE_LOCK:
        _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)

    target_phone = str(locked_row.desk_officer_phone or "").strip()
    target_name = f"{locked_row.desk_officer_rank or ''} {locked_row.desk_officer_name or ''}".strip()

    # Email priority: Gate input -> Users table -> NominalRoll -> Station account
    officer_email = (payload.officer_email or "").strip() or None
    if not officer_email and owner_fnum:
        user_match = (
            db.query(models.Users)
            .filter(func.upper(models.Users.fnum) == owner_fnum)
            .first()
        )
        if user_match and getattr(user_match, "email", None):
            officer_email = str(user_match.email).strip()
        else:
            nom_match = (
                db.query(models.NominalRoll)
                .filter(func.upper(models.NominalRoll.f_num) == owner_fnum)
                .first()
            )
            if nom_match and getattr(nom_match, "email", None):
                officer_email = str(nom_match.email).strip()

    if not officer_email and getattr(current_user, "email", None):
        officer_email = str(current_user.email).strip()

    sms_result = send_charge_office_desk_otp(
        phone=target_phone,
        email=officer_email,
        station=station,
        region=str(locked_row.region or current_user.region or "KMP"),
        desk_label=f"{my_row.desk_label} (REGAIN ACCESS)",
        officer_name=target_name,
        otp_code=otp_code,
        expiry_minutes=DESK_OTP_EXPIRY_MINUTES,
    )

    if not sms_result.get("sent"):
        my_row.otp_code = None
        my_row.otp_expires_at = None
        db.commit()
        raise HTTPException(
            status_code=503,
            detail="Unable to deliver Regain Access OTP via Email or SMS. Check officer contact details.",
        )

    serialized = _serialize_desk_session(my_row)
    return {
        "status": "regain_code_sent",
        "desk_number": my_row.desk_number,
        "desk_label": my_row.desk_label,
        "otp_expires_in_seconds": serialized.get("otp_expires_in_seconds", DESK_OTP_EXPIRY_MINUTES * 60),
        "sms_dispatch": sms_result,
        "active_session": serialized,
        "desks_board": build_station_desks_board(db, station, my_row.jti),
    }


@router.post("/desks/verify-regain-otp")
def verify_desk_regain_otp(
    payload: DeskRegainVerifyRequest,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Regain verification applies only to Charge Office accounts.")

    sess = getattr(current_user, "_charge_office_session", None)
    if not sess:
        raise HTTPException(status_code=401, detail="Charge Office session not found. Please sign in again.")

    now_dt = get_eat_now_naive()
    station = str(current_user.station or "HQ").strip().upper()

    with _CHARGE_OFFICE_LOCK:
        locked_row = _find_reclaimable_desk_row(db, station, payload.desk_number, now_dt)
        if not locked_row:
            raise HTTPException(
                status_code=404,
                detail=f"{station} DESK {payload.desk_number} shift has expired or is no longer locked.",
            )

        requested_fnum = str(payload.officer_fnum or "").strip().upper()
        owner_fnum = str(locked_row.desk_officer_fnum or "").strip().upper()
        if not requested_fnum or requested_fnum != owner_fnum:
            raise HTTPException(
                status_code=403,
                detail="Officer identity mismatch. Only the active desk officer can regain this shift.",
            )

        my_row = (
            db.query(models.ChargeOfficeDeskSession)
            .filter(models.ChargeOfficeDeskSession.jti == sess["jti"])
            .first()
        )
        if not my_row:
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")

        if int(my_row.desk_number or 0) != int(payload.desk_number):
            raise HTTPException(
                status_code=400, detail="Desk number mismatch. Request a Regain Access OTP for this desk first."
            )

        if not my_row.otp_code or not my_row.otp_expires_at or now_dt > my_row.otp_expires_at:
            _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)
            raise HTTPException(
                status_code=400, detail="Regain Access OTP expired. Request a fresh code."
            )

        submitted_code = str(payload.code or "").strip()
        expected_code = str(my_row.otp_code or "").strip()
        if not hmac.compare_digest(submitted_code, expected_code):
            attempts = _OTP_FAILED_ATTEMPTS.get(my_row.jti, 0) + 1
            if attempts >= DESK_OTP_MAX_ATTEMPTS:
                _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)
                my_row.otp_code = None
                my_row.otp_expires_at = None
                db.commit()
                raise HTTPException(
                    status_code=429,
                    detail="Too many incorrect attempts. Regain OTP invalidated — request a fresh code.",
                )
            _OTP_FAILED_ATTEMPTS[my_row.jti] = attempts
            remaining = DESK_OTP_MAX_ATTEMPTS - attempts
            raise HTTPException(
                status_code=400,
                detail=f"Invalid Regain Access OTP. {remaining} attempt(s) remaining.",
            )

        _OTP_FAILED_ATTEMPTS.pop(my_row.jti, None)

        # Transfer the running 12-hour shift to my_row WITHOUT resetting shift_started_at or shift_expires_at
        my_row.desk_number = int(locked_row.desk_number)
        my_row.desk_label = locked_row.desk_label or f"DESK {int(locked_row.desk_number)}"
        my_row.desk_officer_fnum = locked_row.desk_officer_fnum
        my_row.desk_officer_rank = locked_row.desk_officer_rank
        my_row.desk_officer_name = locked_row.desk_officer_name
        my_row.desk_officer_phone = locked_row.desk_officer_phone

        for col_name in (
            "oc_fnum", "oc_rank", "oc_name", "oc_station_json",
            "duty_officer_fnum", "duty_officer_rank", "duty_officer_name",
            "duty_cadence", "duty_officer_json",
            "sd_constable_1_fnum", "sd_constable_1_rank", "sd_constable_1_name",
            "sd_constable_2_fnum", "sd_constable_2_rank", "sd_constable_2_name",
            "sd_constable_json", "additional_personnel_json",
        ):
            if hasattr(my_row, col_name) and hasattr(locked_row, col_name):
                val = getattr(locked_row, col_name, None)
                if val is not None:
                    setattr(my_row, col_name, val)

        if locked_row.shift_started_at:
            my_row.shift_started_at = locked_row.shift_started_at
        my_row.shift_expires_at = locked_row.shift_expires_at
        my_row.is_verified = True
        my_row.active = True
        my_row.ended_at = None
        my_row.ended_reason = None
        my_row.verified_at = locked_row.verified_at or now_dt
        my_row.last_seen_at = now_dt
        my_row.otp_code = None
        my_row.otp_expires_at = None

        if locked_row.jti != my_row.jti:
            db.delete(locked_row)

        db.commit()
        db.refresh(my_row)

    serialized = _serialize_desk_session(my_row)
    serialized["resumed"] = True

    _log_activity(
        logs_db=logs_db,
        fnum=my_row.account_fnum,
        action="CHARGE_OFFICE_DESK_REGAINED",
        module="USER_AUTHENTICATION",
        details=(
            f"Regained active {station} {my_row.desk_label} via Regain OTP ({mask_phone(my_row.desk_officer_phone)}) | "
            f"Officer: {serialized['officer_signature']} | "
            f"Original 12h shift lock preserved until {my_row.shift_expires_at.strftime('%Y-%m-%d %H:%M')} EAT."
        ),
    )

    oc_resolved = resolve_station_oc_from_nominal_roll(
        db, station, str(my_row.region or current_user.region or "KMP HEADQUARTERS")
    )
    serialized["oc_station"] = {
        **(serialized.get("oc_station") or {}),
        **oc_resolved,
    }
    serialized["oc_contact"] = oc_resolved.get("phone") or ""
    serialized["oc_email"] = oc_resolved.get("email") or ""

    return {
        "status": "regained",
        "resumed": True,
        "message": f"Resumed active {my_row.desk_label} shift for {my_row.desk_officer_rank} {my_row.desk_officer_name}.",
        "active_session": serialized,
        "desks_board": build_station_desks_board(db, station, my_row.jti),
    }


# ====================================================================
# STATION DIARY ENTRIES & SD LIFECYCLE ENDPOINTS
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
    entered_by_fnum: Optional[str] = None
    entered_by_rank: Optional[str] = None
    entered_by_name: Optional[str] = None
    entered_by_phone: Optional[str] = None
    entered_by_email: Optional[str] = None
    open_exhibits_after_save: Optional[bool] = False
    open_canine_after_save: Optional[bool] = False


def _is_god_mode_user(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or "KMP COMMANDER" in pos
        or "DEPUTY KMP COMMANDER" in pos
        or "KMP ADMIN" in pos
    )


def _is_regional_command_user(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in [
            "RPC", "DEPUTY_RPC", "D_RPC",
            "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN",
            "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER", "REGIONAL_HR"
        ]
        or "RPC" in pos
        or "REGIONAL COMMANDER" in pos
        or "REGIONAL ADMIN" in pos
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

GLOBAL_EXEMPT_ROLES = {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}
KMP_EXEMPT_POSITIONS = (
    "KMP COMMANDER",
    "COMD KMP",
    "COMMANDER KMP",
    "DEPUTY KMP COMMANDER",
    "DEP KMP COMMANDER",
    "KMP ADMIN",
    "KMP CID COMMANDER",
    "CID COMMANDER KMP",
)
REGIONAL_COMMAND_ROLES = {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN"}
INACTIVE_NOMINAL_STATUSES = {
    "ARCHIVED",
    "TRANSFERRED",
    "DISMISSED",
    "DESERTED",
    "RETIRED",
    "DECEASED",
}


def _norm_fnum(val: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").strip().upper())


def _is_nominal_roll_exempt(
    current_user: models.Users,
    station: str,
    region: Optional[str] = None,
) -> tuple[bool, Optional[str]]:
    role = " ".join(str(getattr(current_user, "role", "") or "").strip().upper().split())
    pos = " ".join(str(getattr(current_user, "position", "") or "").strip().upper().split())
    user_reg = " ".join(str(getattr(current_user, "region", "") or "").strip().upper().split())
    target_reg = " ".join(str(region or "").strip().upper().split())

    if role in GLOBAL_EXEMPT_ROLES:
        return True, f"GLOBAL_COMMAND:{role}"

    if any(token in pos for token in KMP_EXEMPT_POSITIONS):
        return True, f"KMP_COMMAND:{pos}"

    if role in REGIONAL_COMMAND_ROLES or "RPC" in pos:
        target_variants = set(_station_variants(station))
        region_stations = {
            v
            for s in REGIONAL_HIERARCHY.get(user_reg, [])
            for v in _station_variants(s)
        }
        in_own_region = (
            user_reg in REGIONAL_HIERARCHY
            and (
                (target_variants and (target_variants & region_stations))
                or (target_reg and target_reg == user_reg)
            )
        )
        if in_own_region:
            return True, f"REGIONAL_RPC:{user_reg}"

    return False, None


def _collect_desk_personnel(row: models.ChargeOfficeDeskSession) -> List[Dict[str, str]]:
    slots: List[Dict[str, str]] = []

    def _add(slot: str, fnum: Optional[str], name: Optional[str]):
        f_clean = " ".join(str(fnum or "").strip().upper().split())
        n_clean = " ".join(str(name or "").strip().upper().split())
        if f_clean or n_clean:
            slots.append({"slot": slot, "f_num": f_clean, "name": n_clean})

    _add("DESK_OFFICER", row.desk_officer_fnum, row.desk_officer_name)
    _add("OC_STATION", row.oc_fnum, row.oc_name)
    _add("DUTY_OFFICER", row.duty_officer_fnum, row.duty_officer_name)
    _add("SD_CONSTABLE_1", row.sd_constable_1_fnum, row.sd_constable_1_name)
    _add("SD_CONSTABLE_2", row.sd_constable_2_fnum, row.sd_constable_2_name)

    for json_field in ("duty_officer_json", "sd_constable_json", "additional_personnel_json"):
        raw = getattr(row, json_field, None)
        if not raw:
            continue
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            continue
        items = (
            list(parsed.values())
            if isinstance(parsed, dict)
            else (parsed if isinstance(parsed, list) else [])
        )
        for item in items:
            if isinstance(item, dict):
                _add(
                    json_field.upper(),
                    item.get("f_num") or item.get("fnum"),
                    item.get("name"),
                )

    return slots


def _verify_desk_session_nominal_roll(
    db: Session,
    station: str,
    row: models.ChargeOfficeDeskSession,
    current_user: models.Users,
) -> tuple[bool, List[Dict[str, str]], Optional[str]]:
    region = str(getattr(row, "region", "") or getattr(current_user, "region", "") or "").strip().upper()
    exempt, reason = _is_nominal_roll_exempt(current_user, station, region)
    if exempt:
        return True, [], reason

    slots = _collect_desk_personnel(row)
    if not slots:
        return (
            False,
            [{"slot": "ROSTER", "f_num": "", "name": "", "reason": "No personnel assigned to desk session."}],
            None,
        )

    NomModel = getattr(models, "NominalRoll", None) or getattr(models, "Nominal_Roll", None)
    if NomModel is None:
        return (
            False,
            [{"slot": "SYSTEM", "f_num": "", "name": "", "reason": "Nominal Roll model unavailable."}],
            None,
        )

    target_variants = set(_station_variants(station))
    station_roster = []
    for nr in db.query(NomModel).all():
        nr_stn = " ".join(str(getattr(nr, "station", "") or "").strip().upper().split())
        if set(_station_variants(nr_stn)) & target_variants:
            status_val = str(getattr(nr, "status", "") or "").strip().upper()
            if status_val in INACTIVE_NOMINAL_STATUSES:
                continue
            station_roster.append(nr)

    failures: List[Dict[str, str]] = []
    for person in slots:
        f_norm = _norm_fnum(person["f_num"])
        n_norm = " ".join(person["name"].split())
        matched = None

        for nr in station_roster:
            nr_f = _norm_fnum(getattr(nr, "f_num", ""))
            nr_n = " ".join(str(getattr(nr, "name", "") or "").strip().upper().split())
            if f_norm and nr_f == f_norm:
                if not n_norm or nr_n == n_norm or set(n_norm.split()).issubset(set(nr_n.split())):
                    matched = nr
                    break
            elif not f_norm and n_norm and nr_n == n_norm:
                matched = nr
                break

        if matched is None:
            failures.append({
                "slot": person["slot"],
                "f_num": person["f_num"] or "MISSING",
                "name": person["name"] or "MISSING",
                "reason": f"Not on active Nominal Roll for {station}",
            })

    return (len(failures) == 0), failures, None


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
        detail="Clearance Denied: Charge Office entries are restricted to station personnel, OCs, Division/Regional Commanders, and Super Admins.",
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


def _get_lockup_model():
    for name in ("Lockup_Matrix", "LockupMatrix", "lockup_matrix"):
        if hasattr(models, name):
            return getattr(models, name)
    return None


def derive_next_sd_ref(db: Session, HandoverModel, station: str, date_recorded: str) -> str:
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


def _parse_sd_date(date_str: Optional[str]):
    raw = str(date_str or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _compute_sd_lifecycle_state(
    db: Session,
    HandoverModel,
    station: str,
    target_date_str: Optional[str] = None,
) -> Dict[str, Any]:
    now_eat = get_eat_now_naive()
    today_eat = now_eat.date()
    today_dmy = today_eat.strftime("%d/%m/%Y")
    effective_dmy = (
        target_date_str.strip()
        if (target_date_str and re.match(r"^\d{2}/\d{2}/\d{4}$", target_date_str.strip()))
        else today_dmy
    )

    variants = _station_variants(station)
    station_rows = []
    if HandoverModel and variants:
        station_rows = (
            db.query(HandoverModel)
            .filter(func.upper(HandoverModel.station).in_(variants))
            .order_by(HandoverModel.id.desc())
            .limit(200)
            .all()
        )

    closed_today = False
    opened_today = False
    latest_sd_event = None
    latest_handover_event = None

    for r in station_rows:
        lbl = str(getattr(r, "shift_label", "") or "").strip().upper()
        r_date = _parse_sd_date(getattr(r, "date_recorded", ""))

        if latest_sd_event is None and lbl in ("CLOSE SD", "OPEN SD"):
            latest_sd_event = lbl
        if latest_handover_event is None and lbl in ("DUTY HANDOVER", "DUTY TAKEOVER"):
            latest_handover_event = lbl

        if r_date == today_eat:
            if lbl == "CLOSE SD":
                closed_today = True
            elif lbl == "OPEN SD":
                opened_today = True

    is_2359_window = (now_eat.hour == 23 and now_eat.minute == 59)
    is_0000_window = (now_eat.hour == 0 and now_eat.minute == 0)

    # Gate 1: CLOSE SD -> OPEN SD
    needs_open_sd = bool(
        latest_sd_event == "CLOSE SD"
        or (closed_today and not opened_today)
        or (is_0000_window and latest_sd_event == "CLOSE SD" and not opened_today)
    )
    needs_close_sd = bool(is_2359_window and not closed_today and not needs_open_sd)

    # Gate 2: DUTY HANDOVER -> DUTY TAKEOVER
    needs_duty_takeover = bool(
        not needs_open_sd
        and not needs_close_sd
        and latest_handover_event == "DUTY HANDOVER"
    )

    if needs_open_sd:
        allowed_actions = ["OPEN SD"]
        auto_select_action = "OPEN SD"
        warning_message = (
            "SD REOPEN REQUIRED: CLOSE SD has been logged. Type and log OPEN SD before any other action."
        )
    elif needs_close_sd:
        allowed_actions = ["CLOSE SD"]
        auto_select_action = "CLOSE SD"
        warning_message = (
            "23:59 HRS NOTICE: All other actions are locked. Type and log CLOSE SD first, then OPEN SD."
        )
    elif needs_duty_takeover:
        allowed_actions = ["DUTY TAKEOVER"]
        auto_select_action = "DUTY TAKEOVER"
        warning_message = (
            "DUTY TAKEOVER REQUIRED: DUTY HANDOVER has been logged. Type and log DUTY TAKEOVER to unlock all other actions."
        )
    else:
        allowed_actions = [
            a for a in ALL_SD_ACTIONS if a not in ("CLOSE SD", "OPEN SD")
        ]
        auto_select_action = None
        warning_message = None

    return {
        "station": str(station or "HQ").strip().upper(),
        "date_recorded": effective_dmy,
        "server_time_eat": now_eat.strftime("%Y-%m-%d %H:%M:%S"),
        "is_2359_warning_window": is_2359_window,
        "is_0000_reopen_window": is_0000_window,
        "closed_today": closed_today,
        "opened_today": opened_today,
        "needs_close_sd": needs_close_sd,
        "needs_open_sd": needs_open_sd,
        "needs_duty_takeover": needs_duty_takeover,
        "auto_select_action": auto_select_action,
        "is_sd_ready": not (needs_open_sd or needs_close_sd or needs_duty_takeover),
        "allowed_actions": allowed_actions,
        "warning_message": warning_message,
    }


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
    lifecycle = _compute_sd_lifecycle_state(db, HandoverModel, target_stn, target_date)
    return {
        "sd_ref": next_ref,
        "station": target_stn,
        "date_recorded": target_date,
        "sd_lifecycle": lifecycle,
    }


@router.get("/handovers")
def list_charge_office_handovers(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    period: Optional[str] = Query(
        default="1_YEAR",
        description="Time window: TODAY, YESTERDAY, 7_DAYS, 30_DAYS, 90_DAYS, 1_YEAR",
    ),
    date_from: Optional[str] = Query(default=None, description="Start date DD/MM/YYYY or YYYY-MM-DD"),
    date_to: Optional[str] = Query(default=None, description="End date DD/MM/YYYY or YYYY-MM-DD"),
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
        if station and station.strip().upper() not in ["ALL", "ALL STATIONS"]:
            query = query.filter(func.upper(HandoverModel.station).in_(_station_variants(station)))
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

    rows = query.order_by(HandoverModel.id.desc()).limit(2500).all()

    today_eat = get_eat_now_naive().date()
    min_allowed_date = today_eat - timedelta(days=365)

    start_date = _parse_sd_date(date_from)
    end_date = _parse_sd_date(date_to)
    period_key = str(period or "1_YEAR").strip().upper()

    if not start_date and not end_date:
        if period_key == "TODAY":
            start_date = today_eat
            end_date = today_eat
        elif period_key == "YESTERDAY":
            start_date = today_eat - timedelta(days=1)
            end_date = today_eat - timedelta(days=1)
        elif period_key in ("7_DAYS", "WEEK", "7D"):
            start_date = today_eat - timedelta(days=6)
            end_date = today_eat
        elif period_key in ("30_DAYS", "MONTH", "30D"):
            start_date = today_eat - timedelta(days=29)
            end_date = today_eat
        elif period_key in ("90_DAYS", "QUARTER", "90D"):
            start_date = today_eat - timedelta(days=89)
            end_date = today_eat
        else:
            start_date = min_allowed_date
            end_date = today_eat

    if start_date and start_date < min_allowed_date and not date_from:
        start_date = min_allowed_date

    filtered_rows = []
    for r in rows:
        rec_date = _parse_sd_date(r.date_recorded) or (
            r.created_at.date() if getattr(r, "created_at", None) else None
        )
        if rec_date:
            if start_date and rec_date < start_date:
                continue
            if end_date and rec_date > end_date:
                continue
        filtered_rows.append(r)

    filtered_rows.sort(
        key=lambda r: (
            _parse_sd_date(r.date_recorded)
            or (r.created_at.date() if getattr(r, "created_at", None) else min_allowed_date),
            r.id or 0,
        ),
        reverse=True,
    )

    return [
        {
            "id": r.id,
            "sd_ref": r.sd_ref,
            "station": r.station,
            "region": r.region,
            "division": r.division,
            "date_recorded": r.date_recorded,
            "time_recorded": r.time_recorded,
            "shift_label": str(r.shift_label or "").strip().upper(),
            "is_red_ink": _is_red_ink_shift_label(r.shift_label),
            "handover_narrative": (
                str(r.handover_narrative or "").upper()
                if "DUTY HANDOVER" in str(r.shift_label or "").upper()
                else r.handover_narrative
            ),
            "created_by_account": r.created_by_account,
            "desk_label": getattr(r, "desk_label", None),
            "officer_fnum": getattr(r, "officer_fnum", None),
            "officer_rank": getattr(r, "officer_rank", None),
            "officer_name": getattr(r, "officer_name", None),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in filtered_rows
    ]


@router.get("/handovers/export")
def export_charge_office_handovers_encrypted_zip(
    period: str = Query(
        default="30_DAYS",
        description="DAY, WEEK, 30_DAYS, 60_DAYS, 90_DAYS, 120_DAYS, 360_DAYS, CUSTOM, or ALL",
    ),
    start_date: Optional[str] = Query(default=None, description="Start date YYYY-MM-DD or DD/MM/YYYY for CUSTOM"),
    end_date: Optional[str] = Query(default=None, description="End date YYYY-MM-DD or DD/MM/YYYY for CUSTOM"),
    region: str = Query(default="ALL REGIONS"),
    station: str = Query(default="ALL STATIONS"),
    search: str = Query(default=""),
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_handover_access(current_user)

    zip_bytes, zip_filename = build_encrypted_charge_office_zip(
        db=db,
        current_user=current_user,
        period=period,
        start_date=start_date,
        end_date=end_date,
        region=region,
        station=station,
        search=search,
        logs_db=logs_db,
    )

    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{zip_filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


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
        raise HTTPException(status_code=400, detail="Detailed Charge Office facts are mandatory.")

    if _is_god_mode_user(current_user):
        final_station = str(payload.station or current_user.station or "HQ").strip().upper()
        final_region = str(payload.region or current_user.region or "KMP HEADQUARTERS").strip().upper()
        final_division = str(payload.division or current_user.division or final_station).strip().upper()
    else:
        final_station = str(current_user.station or "HQ").strip().upper()
        final_region = str(current_user.region or "KMP HEADQUARTERS").strip().upper()
        final_division = str(current_user.division or final_station).strip().upper()

    entry_type = str(payload.shift_label or "DUTY HANDOVER").strip().upper()
    clean_date = str(payload.date_recorded or get_eat_now_naive().strftime("%d/%m/%Y")).strip()

    entry_type = str(payload.shift_label or "DUTY HANDOVER").strip().upper()
    entry_type = SD_ACTION_ALIASES.get(entry_type, entry_type)
    clean_date = str(payload.date_recorded or get_eat_now_naive().strftime("%d/%m/%Y")).strip()

    if entry_type not in ALL_SD_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid SD action '{entry_type}'. Allowed actions: {', '.join(ALL_SD_ACTIONS)}.",
        )

    if entry_type not in ALL_SD_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid SD action '{entry_type}'. Allowed actions: {', '.join(ALL_SD_ACTIONS)}.",
        )

    # Enforce CLOSE SD -> OPEN SD and DUTY HANDOVER -> DUTY TAKEOVER sequential locks
    lifecycle = _compute_sd_lifecycle_state(db, HandoverModel, final_station, clean_date)
    if lifecycle.get("needs_open_sd") and entry_type != "OPEN SD":
        raise HTTPException(
            status_code=409,
            detail="SD LOCKED: CLOSE SD has been recorded. You must record OPEN SD before any other entry.",
        )
    if lifecycle.get("needs_close_sd") and entry_type != "CLOSE SD":
        raise HTTPException(
            status_code=409,
            detail="23:59 HRS LOCK: You must record CLOSE SD before any other entry.",
        )
    if lifecycle.get("needs_duty_takeover") and entry_type != "DUTY TAKEOVER":
        raise HTTPException(
            status_code=409,
            detail="HANDOVER LOCK: DUTY HANDOVER has been recorded. You must record DUTY TAKEOVER before any other entry.",
        )

    if "DUTY HANDOVER" in entry_type:
        clean_narrative = clean_narrative.upper()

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

    current_sess = getattr(current_user, "_charge_office_session", None)
    desk_officer = (current_sess or {}).get("desk_officer") or {}
    entry_desk_label = str((current_sess or {}).get("desk_label") or "").strip().upper() or None

    entry_officer_fnum = str(
        payload.entered_by_fnum or desk_officer.get("fnum") or current_user.fnum or ""
    ).strip().upper()
    entry_officer_rank = str(
        payload.entered_by_rank or desk_officer.get("rank") or getattr(current_user, "rank", "") or ""
    ).strip().upper()
    entry_officer_name = str(
        payload.entered_by_name or desk_officer.get("name") or getattr(current_user, "name", "") or ""
    ).strip().upper()

    explicit_actor = str(payload.created_by_account or "").strip()
    if explicit_actor:
        if entry_desk_label and entry_desk_label not in explicit_actor.upper():
            created_account = f"{entry_desk_label} • {explicit_actor}"
        else:
            created_account = explicit_actor
    elif current_sess and current_sess.get("officer_signature"):
        created_account = str(current_sess["officer_signature"]).strip()
    else:
        created_account = normalize_co_fnum(current_user.fnum or "CHARGE_OFFICE")

    created_account = created_account[:160]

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
        desk_label=entry_desk_label,
        officer_fnum=entry_officer_fnum,
        officer_rank=entry_officer_rank,
        officer_name=entry_officer_name,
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

        is_movement_action = entry_type in ("BOOK OUT", "BOOK BACK")
        is_canine_redirect = bool(getattr(payload, "open_canine_after_save", False) and is_movement_action)
        is_exhibit_redirect = bool(payload.open_exhibits_after_save or "EXHIBIT" in entry_type)
        is_movement_action = entry_type in CANINE_HANDOFF_ACTIONS
        is_canine_redirect = bool(getattr(payload, "open_canine_after_save", False) and is_movement_action)
        updated_lifecycle = _compute_sd_lifecycle_state(db, HandoverModel, final_station, clean_date)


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
            "is_red_ink": _is_red_ink_shift_label(new_entry.shift_label),
            "handover_narrative": new_entry.handover_narrative,
            "created_by_account": new_entry.created_by_account,
            "desk_label": getattr(new_entry, "desk_label", None),
            "officer_fnum": getattr(new_entry, "officer_fnum", None),
            "officer_rank": getattr(new_entry, "officer_rank", None),
            "officer_name": getattr(new_entry, "officer_name", None),
            "sd_lifecycle": updated_lifecycle,
            "next_action": (
                "OPEN_EXHIBITS" if is_exhibit_redirect
                else ("OPEN_CANINE" if is_canine_redirect else None)
            ),
            "exhibits_handoff": {
                "sd_ref": new_entry.sd_ref,
                "station": new_entry.station,
                "region": new_entry.region,
                "desk_officer": created_account,
                "charge_office_entry_id": new_entry.id,
                "handover_facts": new_entry.handover_narrative,
            } if is_exhibit_redirect else None,
            "movement_handoff": {
                "action": entry_type,
                "sd_ref": new_entry.sd_ref,
                "station": new_entry.station,
                "region": new_entry.region,
                "date_recorded": new_entry.date_recorded,
                "time_recorded": new_entry.time_recorded,
                "desk_officer": created_account,
                "charge_office_entry_id": new_entry.id,
                "narrative": new_entry.handover_narrative,
            } if is_movement_action else None,
        }
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save Charge Office handover record: {str(exc)}",
        )

@router.get("/lockup-metrics")
def get_charge_office_lockup_metrics(
    station: Optional[str] = Query(default=None),
    region: Optional[str] = Query(default=None),
    target_date: Optional[str] = Query(default=None),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    """
    Returns Station Lockup and Region Lockup totals using the same regional
    hierarchy and lockup metrics used in the Crime Incident Registry.
    """
    _require_handover_access(current_user)
    LockupModel = _get_lockup_model()
    if not LockupModel:
        return {
            "date": target_date or get_eat_now_naive().date().isoformat(),
            "station": station or current_user.station or "HQ",
            "region": region or current_user.region or "KMP HEADQUARTERS",
            "station_lockup": 0,
            "region_lockup": 0,
        }

    date_iso = (target_date or get_eat_now_naive().date().isoformat()).strip()
    stn_name = str(station or current_user.station or "HQ").strip().upper()
    reg_name = str(region or current_user.region or "").strip().upper()

    if not reg_name:
        for r_key, r_stns in REGIONAL_HIERARCHY.items():
            if any(s.upper() == stn_name or s.upper() in stn_name for s in r_stns):
                reg_name = r_key
                break
    reg_name = reg_name or "KMP HEADQUARTERS"

    stn_vars = _station_variants(stn_name)
    station_rows = (
        db.query(LockupModel)
        .filter(
            func.date(LockupModel.date) == date_iso,
            func.upper(LockupModel.station).in_(stn_vars),
            ~func.upper(LockupModel.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]),
        )
        .all()
    )

    station_lockup = sum(int(getattr(r, "suspects", 0) or 0) for r in station_rows)
    station_male = sum(int(getattr(r, "male_count", 0) or 0) for r in station_rows)
    station_female = sum(int(getattr(r, "female_count", 0) or 0) for r in station_rows)
    station_juveniles = sum(
        int(getattr(r, "male_juvenile_count", 0) or 0) + int(getattr(r, "female_juvenile_count", 0) or 0)
        for r in station_rows
    )
    station_overstay_3d = sum(int(getattr(r, "detention_3days_over", 0) or 0) for r in station_rows)

    reg_stations = REGIONAL_HIERARCHY.get(reg_name, [stn_name])
    reg_variants: List[str] = []
    for rs in reg_stations:
        reg_variants.extend(_station_variants(rs))
    reg_variants = list(set(reg_variants))

    region_rows = (
        db.query(LockupModel)
        .filter(
            func.date(LockupModel.date) == date_iso,
            ~func.upper(LockupModel.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]),
            or_(
                func.upper(LockupModel.region) == reg_name,
                func.upper(LockupModel.station).in_(reg_variants) if reg_variants else False,
            ),
        )
        .all()
    )

    region_lockup = sum(int(getattr(r, "suspects", 0) or 0) for r in region_rows)
    region_male = sum(int(getattr(r, "male_count", 0) or 0) for r in region_rows)
    region_female = sum(int(getattr(r, "female_count", 0) or 0) for r in region_rows)
    region_juveniles = sum(
        int(getattr(r, "male_juvenile_count", 0) or 0) + int(getattr(r, "female_juvenile_count", 0) or 0)
        for r in region_rows
    )
    region_overstay_3d = sum(int(getattr(r, "detention_3days_over", 0) or 0) for r in region_rows)

    return {
        "date": date_iso,
        "station": stn_name,
        "region": reg_name,
        "station_lockup": station_lockup,
        "station_breakdown": {
            "male": station_male,
            "female": station_female,
            "juveniles": station_juveniles,
            "detention_3days_over": station_overstay_3d,
        },
        "region_lockup": region_lockup,
        "region_breakdown": {
            "male": region_male,
            "female": region_female,
            "juveniles": region_juveniles,
            "detention_3days_over": region_overstay_3d,
        },
    }


@router.get("/active-stations")
def get_active_charge_office_stations_god_mode(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(_current_user_dep),
):
    _require_handover_access(current_user)
    stations = get_all_active_charge_office_stations(db, current_user) or []

    user_region = str(getattr(current_user, "region", "") or "").strip().upper()
    user_station = str(getattr(current_user, "station", "") or "").strip().upper()
    user_division = str(getattr(current_user, "division", "") or user_station).strip().upper()

    if not _is_god_mode_user(current_user):
        if _is_regional_command_user(current_user):
            stations = [
                s for s in stations
                if str(s.get("region") or "").strip().upper() == user_region
            ]
        elif _is_division_or_oc_user(current_user):
            allowed_variants = set(_station_variants(user_station)) | set(_station_variants(user_division))
            stations = [
                s for s in stations
                if str(s.get("region") or "").strip().upper() == user_region
                and (
                    str(s.get("station") or "").strip().upper() in allowed_variants
                    or str(s.get("division") or "").strip().upper() in allowed_variants
                )
            ]
        else:
            allowed_variants = set(_station_variants(user_station))
            stations = [
                s for s in stations
                if str(s.get("station") or "").strip().upper() in allowed_variants
            ]

    return {
        "total_active_stations": len(stations),
        "stations": stations,
    }
