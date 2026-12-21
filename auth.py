# auth.py
import os
import io
import re
import smtplib
import traceback
import asyncio
import json
from email.message import EmailMessage
import boto3
import httpx
import pytz
import threading
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from jose import jwt, JWTError
from passlib.context import CryptContext
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, and_

from fastapi import APIRouter, Body, Depends, HTTPException, status, Form, UploadFile, File, Request, BackgroundTasks
from fastapi.security import OAuth2PasswordRequestForm, OAuth2PasswordBearer
from fastapi_mail import ConnectionConfig, FastMail, MessageSchema
from pydantic import BaseModel

# Google GenAI SDK imports for automated crash diagnosis
from google import genai
from google.genai import types

from app.core import security
from app import database, models, schemas
from app.database import get_logs_db
from services.charge_office_handover import (
    CHARGE_OFFICE_SHIFT_HOURS,
    apply_charge_office_handover,
    close_charge_office_session,
    get_charge_office_context_payload,
    is_charge_office_user,
    open_charge_office_session,
    resolve_station_oc_from_nominal_roll,
    validate_active_charge_office_session,
)

from routers.activity_logger import record_neon_activity

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

s3_client = boto3.client(
    "s3",
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
    region_name=os.getenv("AWS_REGION")
)
BUCKET_NAME = os.getenv("AWS_BUCKET_NAME")


from services.hybrid_mailer import build_smtp_config, send_email_async

conf = build_smtp_config()

async def send_auth_notification(email_to: List[str], subject: str, html_body: str):
    await send_email_async(email_to, subject, html_body)


# ====================================================================
# HELPERS & VALIDATORS
# ====================================================================
def normalize_fnum(fnum_str: str) -> str:
    """Normalizes both Officer File Numbers (e.g. A/2408) and NCO Force Numbers (e.g. 63034)."""
    if not fnum_str:
        return ""
    return str(fnum_str).strip().upper()

def validate_and_normalize_nin(nin_str: Optional[str]) -> Optional[str]:
    """Validates that NIN starts with CM or CF and consists of exactly 14 characters."""
    if not nin_str or str(nin_str).strip().lower() in ['nan', 'none', 'null', '', 'n/a']:
        return None

    clean_nin = str(nin_str).strip().upper()

    if len(clean_nin) != 14:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid NIN: Must be exactly 14 characters long. You entered {len(clean_nin)} characters."
        )

    if not re.match(r"^C[MF][A-Z0-9]{12}$", clean_nin):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid NIN format: Must start with CM or CF."
        )
    return clean_nin

def validate_and_normalize_phone(phone_str: Optional[str]) -> Optional[str]:
    """Validates that the phone number contains exactly 10 digits."""
    if not phone_str or str(phone_str).strip().lower() in ['nan', 'none', 'null', '', 'n/a']:
        return None

    clean_phone = re.sub(r'\D', '', str(phone_str))

    if len(clean_phone) != 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid Phone Number: Must be exactly 10 digits. You entered {len(clean_phone)} digits."
        )
    return clean_phone

def get_eat_datetime():
    eat_tz = pytz.timezone('Africa/Nairobi')
    return datetime.now(eat_tz).replace(tzinfo=None)

def get_eat_time():
    return get_eat_datetime().strftime('%Y-%m-%d %H:%M:%S')

def log_independent_activity(logs_db: Session, fnum: str, action: str, module: str, details: str):
    try:
        new_activity = models.Activity_Logs(
            fnum=str(fnum or "SYSTEM").strip().upper(),
            action=str(action or "ACTION").strip().upper(),
            module=str(module or "GENERAL").strip().upper(),
            details=details,
            created_at=get_eat_datetime()
        )
        logs_db.add(new_activity)
        logs_db.commit()
    except Exception as e:
        logs_db.rollback()
        print(f"⚠️ Neon Activity Log Failure [{action}]: {str(e)}")


def _format_additional_personnel_summary(additional_personnel: Optional[List[Dict[str, Any]]]) -> str:
    if not additional_personnel or not isinstance(additional_personnel, list):
        return ""
    parts = []
    for p in additional_personnel:
        if not isinstance(p, dict):
            continue
        resp = str(p.get("responsibility") or "").strip().upper()
        officer_label = " ".join(
            str(p.get(k) or "").strip() for k in ("fnum", "rank", "name") if str(p.get(k) or "").strip()
        )
        phone_val = str(p.get("phone") or "").strip()
        if resp and officer_label:
            parts.append(f"{resp}: {officer_label}" + (f" ({phone_val})" if phone_val else ""))
    return f" | Additional Shift: {', '.join(parts)}" if parts else ""

class ChargeOfficeHandoverRequest(BaseModel):
    use_last_duty_officer: Optional[bool] = None
    duty_officer_fnum: Optional[str] = None
    duty_officer_rank: Optional[str] = None
    duty_officer_name: Optional[str] = None
    duty_officer_phone: Optional[str] = None
    duty_cadence: Optional[str] = "DAILY"
    use_last_sd_constable: Optional[bool] = None
    sd_constable_fnum: Optional[str] = None
    sd_constable_rank: Optional[str] = None
    sd_constable_name: Optional[str] = None
    sd_constable_phone: Optional[str] = None
    additional_personnel: Optional[List[Dict[str, Any]]] = None
    assigned_constable_tags: Optional[Any] = None
    reason: Optional[str] = "SHIFT_HANDOVER"

# ====================================================================
# AUTHENTICATION DEPENDENCY (WITH UNIVERSAL MUTATION & DESK GATE GUARD)
# ====================================================================
def get_current_user(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
    )

    if token is not None and not isinstance(token, str):
        token = None

    if not token and request:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
        elif request.cookies and "access_token" in request.cookies:
            token = request.cookies.get("access_token")

    if not token:
        raise credentials_exception

    try:
        payload = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
        fnum: str = payload.get("sub")
        if fnum is None:
            raise credentials_exception
    except JWTError:
        try:
            unverified_payload = jwt.get_unverified_claims(token)
            expired_fnum = unverified_payload.get("sub")
            if expired_fnum:
                log_independent_activity(
                    logs_db=logs_db,
                    fnum=expired_fnum,
                    action="TIMEOUT",
                    module="SESSION",
                    details=f"Officer {expired_fnum} session expired due to inactivity or laptop sleep.",
                )
        except Exception:
            pass
        raise credentials_exception

    clean_fnum = normalize_fnum(fnum)
    alt_fnum = clean_fnum.replace("/", "")

    user = db.query(models.Users).filter(
        or_(
            func.trim(func.upper(models.Users.fnum)) == clean_fnum,
            func.trim(func.upper(models.Users.fnum)) == alt_fnum
        )
    ).first()

    if user is None and _is_charge_office_login_id(clean_fnum):
        user = _find_charge_office_user(db, clean_fnum)

    if user is None:
        raise credentials_exception

    user_role = str(user.role or "").strip().upper()
    user_status = str(getattr(user, "status", "") or "").strip().upper()

    if user_status == "BLOCKED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Account is currently blocked pending Command/Super Admin review."
        )

    if user_role == "REVOKED" or not user.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Account is revoked or pending approval."
        )

    if is_charge_office_user(user):
        co_jti = payload.get("co_jti")
        matched = validate_active_charge_office_session(db, user, co_jti)
        setattr(user, "_charge_office_session", matched)
        setattr(user, "_charge_office_oc", resolve_station_oc_from_nominal_roll(db, user.station, user.region))

        # Enforce Gateway 1 & 2 Desk Confirmation before operational routes can be used
        if matched and matched.get("is_desk_verified") is False:
            req_path = request.url.path if request else ""
            unverified_allowed_paths = [
                "/desks/status",
                "/desks/select-and-send-code",
                "/desks/verify-code",
                "/desks/request-regain-otp",
                "/desks/verify-regain-otp",
                "/charge-office/context",
                "/log-logout",
                "/log-timeout",
                "/heartbeat",
                "/users/online",
                "/log-session",
                "/activity-logs",
                "/ping-unread",
                "/api/v1/users",
            ]

            if not any(p in req_path for p in unverified_allowed_paths):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Desk Verification Required: Please toggle your assigned Desk (1–5) and enter your personal phone verification code to unlock this Charge Office session.",
                )


    # ================================================================
    # 🟢 THE UNIVERSAL READ-ONLY MUTATION GUARD
    # ================================================================
    if request.method in ["POST", "PUT", "PATCH", "DELETE"]:

        safe_paths = [
            "/heartbeat",
            "/acknowledge",
            "/diagnose-glitch",
            "/login",
            "/toggle-my-delegation",
            "/log-session",
            "/activity-logs",
            "/desks/select-and-send-code",
            "/desks/verify-code",
            "/desks/request-regain-otp",
            "/desks/verify-regain-otp",
        ]


        if not any(safe_path in request.url.path for safe_path in safe_paths):
            perms = user.permissions or {}
            if isinstance(perms, str):
                try:
                    perms = json.loads(perms)
                except Exception:
                    perms = {}

            is_readonly = (
                perms.get("global_observer") is True and
                perms.get("global_open") is not True and
                user_role != "SUPER_ADMIN"
            )

            if is_readonly:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="SYSTEM LOCK: Your account is in Read-Only Global Observer mode. All data mutations, edits, and administrative actions are strictly disabled."
                )
    # ================================================================

    def is_lockdown_exempt(u: models.Users) -> bool:
        if not u:
            return False
        role = str(u.role or "").strip().upper()
        pos = str(u.position or "").strip().upper()

        if role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]:
            return True

        exempt_positions = [
            "KMP COMMANDER",
            "DEPUTY KMP COMMANDER",
            "KMP ADMIN",
            "KMP ADMIN OFFICER",
            "PRINCIPAL SUPER ADMIN"
        ]
        for exempt_pos in exempt_positions:
            if exempt_pos in pos:
                return True
        return False

    if not is_lockdown_exempt(user):
        ConfigModel = getattr(models, 'SystemConfig', None)
        if ConfigModel:
            try:
                user_reg = (user.region or "").strip().upper()
                user_stn = (user.station or "").strip().upper()
                active_locks = db.query(ConfigModel).filter(
                    ConfigModel.config_value == 'ACTIVE',
                    or_(
                        ConfigModel.config_key == 'LOCKDOWN_SYSTEM',
                        ConfigModel.config_key == f"LOCKDOWN_REGION_{user_reg}",
                        ConfigModel.config_key == f"LOCKDOWN_STATION_{user_stn}"
                    )
                ).all()
            except Exception as lock_err:
                db.rollback()
                print(f"⚠️ Non-fatal SystemConfig lockdown check error: {lock_err}")
                active_locks = []

            if active_locks:
                highest_lock = active_locks[0].config_key
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"🚨 SECURITY LOCKDOWN ACTIVE: System operations for your jurisdiction are currently frozen by High Command [{highest_lock}]. Access is restricted to Supreme Command."
                )

    return user

# ====================================================================
# ROLE & CLEARANCE PERMISSION DEPENDENCIES
# ====================================================================
def require_admin(current_user: models.Users = Depends(get_current_user)):
    user_role = str(current_user.role).strip().upper() if current_user.role else ""
    if "ADMIN" not in user_role and "RPC" not in user_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Clearance Denied: Administrator clearance required."
        )
    return current_user

def require_export_privilege(current_user: models.Users = Depends(get_current_user)):
    user_role = str(current_user.role).strip().upper() if current_user.role else ""
    perms = current_user.permissions or {}

    if (
        user_role not in ["ADMIN", "SUPER_ADMIN", "RPC"]
        and not perms.get("export_data", False)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Clearance Denied: Forensic Data Export privileges required."
        )
    return current_user

# ====================================================================
# 1. LOGIN ENDPOINTS (STANDARD OFFICERS + DEDICATED CHARGE OFFICE PATH)
# ====================================================================
def _is_charge_office_login_id(raw_username: str) -> bool:
    return bool(re.match(r"^CO[\s_\-]", str(raw_username or "").strip().upper()))


def _find_charge_office_user(db: Session, raw_username: str) -> Optional[models.Users]:
    clean_input = str(raw_username or "").strip().upper()
    if not clean_input:
        return None

    normalized_prefix = re.sub(r"^CO[\s_\-]+", "CO-", clean_input)
    co_hyphen = re.sub(r"[\s_]+", "-", normalized_prefix)
    co_space = re.sub(r"[\-_]+", " ", normalized_prefix).replace("CO ", "CO-", 1)
    co_compact = re.sub(r"[\s_\-]+", "", co_hyphen)
    station_compact = re.sub(r"^CO", "", co_compact)

    db_fnum_compact = func.replace(
        func.replace(
            func.replace(func.trim(func.upper(models.Users.fnum)), " ", ""),
            "-",
            "",
        ),
        "_",
        "",
    )

    user = db.query(models.Users).filter(
        or_(
            func.trim(func.upper(models.Users.fnum)) == clean_input,
            func.trim(func.upper(models.Users.fnum)) == co_hyphen,
            func.trim(func.upper(models.Users.fnum)) == co_space,
            db_fnum_compact == co_compact,
        )
    ).first()

    if user:
        return user

    # Fallback: match Charge Office desk account by station name if formatted as CO-<STATION>
    if station_compact:
        candidates = db.query(models.Users).filter(
            or_(
                func.upper(func.trim(models.Users.fnum)).like("CO%"),
                func.upper(func.trim(models.Users.role)).in_(["CHARGE_OFFICE", "STATION_CHARGE_OFFICE", "CO_DESK"]),
            )
        ).all()
        for candidate in candidates:
            if not is_charge_office_user(candidate):
                continue
            cand_fnum = re.sub(r"[\s_\-]+", "", str(candidate.fnum or "").strip().upper())
            cand_stn = re.sub(r"[\s_\-]+", "", str(candidate.station or "").strip().upper())
            if cand_fnum == co_compact or cand_stn == station_compact:
                return candidate

    return None


def _authenticate_charge_office_desk(
    db: Session,
    logs_db: Session,
    username: str,
    password: str,
    body: Dict[str, Any],
):
    user = _find_charge_office_user(db, username)

    if not user or not is_charge_office_user(user):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect Charge Office Desk ID or Security Key",
        )

    if str(user.role).strip().upper() == "REVOKED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCESS DENIED: This Charge Office desk account has been revoked by Command.",
        )

    if not user.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Charge Office desk account is pending Command approval.",
        )

    if not security.verify_password(password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect Charge Office Desk ID or Security Key",
        )

    co_session = open_charge_office_session(db, user, body)
    if not co_session.get("allowed"):
        detail_msg = co_session.get("detail", "Unable to open Charge Office desk session.")
        low_detail = detail_msg.lower()
        if "required" in low_detail or "invalid desk" in low_detail:
            err_code = status.HTTP_400_BAD_REQUEST
        elif "already toggled" in low_detail or "already locked" in low_detail:
            err_code = status.HTTP_409_CONFLICT
        else:
            err_code = status.HTTP_429_TOO_MANY_REQUESTS
        raise HTTPException(status_code=err_code, detail=detail_msg)

    oc_info = co_session.get("oc_station") or {}
    duty_officer = co_session.get("duty_officer") or {}
    sd_constable = co_session.get("sd_constable") or {}
    desk_officer = co_session.get("desk_officer") or {}
    desk_number = co_session.get("desk_number") or co_session.get("slot") or 1
    desk_label = co_session.get("desk_label") or f"DESK {desk_number}"
    extra_shift_summary = _format_additional_personnel_summary(co_session.get("additional_personnel"))

    log_independent_activity(
        logs_db=logs_db,
        fnum=user.fnum,
        action="CHARGE_OFFICE_SHIFT_START",
        module="USER_AUTHENTICATION",
        details=(
            f"Charge Office [{user.fnum} - {desk_label}] ({co_session.get('active_sessions_count', 1)}/"
            f"{co_session.get('max_concurrent_sessions', 5)} active) initiated at {user.station} ({user.region}) | "
            f"12h shift window | Desk Officer: {desk_officer.get('fnum', '')} {desk_officer.get('rank', '')} "
            f"{desk_officer.get('name', '')} ({desk_officer.get('phone', 'N/A')}) | "
            f"SD Constable: {sd_constable.get('fnum', '')} {sd_constable.get('rank', '')} {sd_constable.get('name', '')} | "
            f"Duty Officer: {duty_officer.get('fnum', '')} {duty_officer.get('rank', '')} {duty_officer.get('name', '')} | "
            f"OC Station: {oc_info.get('fnum', '')} {oc_info.get('rank', '')} {oc_info.get('name', '')}"
            f"{extra_shift_summary}."
        ),
    )

    access_token = security.create_access_token(
        data={
            "sub": user.fnum,
            "co_jti": co_session["jti"],
            "co_desk": desk_label,
            "desk_number": desk_number,
            "account_type": "CHARGE_OFFICE",
        },
        expires_delta=timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS),
    )

    is_verified = bool(co_session.get("is_desk_verified", False))

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "account_type": "CHARGE_OFFICE",
        "desk_verification_required": not is_verified,
        "is_desk_verified": is_verified,
        "desk_number": desk_number,
        "desk_label": desk_label,
        "fnum": user.fnum,
        "rank": user.rank or "PC",
        "role": user.role or "CHARGE_OFFICE",
        "name": user.name or "CHARGE OFFICE",
        "sex": user.sex or "MALE",
        "ipps": user.ipps or "",
        "nin": getattr(user, "nin", "") or "",
        "region": user.region or "KMP HEADQUARTERS",
        "division": user.division or user.station or "HQ",
        "station": user.station or "HQ",
        "position": user.position or "CHARGE OFFICE",
        "email": user.email or "",
        "phone": user.phone or "",
        "permissions": user.permissions or {},
        "profile_photo_path": getattr(user, "profile_photo_path", "") or "",
        "policy_accepted": getattr(user, "policy_accepted", True),
        "charge_office": {
            k: v for k, v in co_session.items() if k not in {"allowed", "jti"}
        },
    }


async def _parse_login_request(request: Request):
    body: Dict[str, Any] = {}
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        body = await request.json()
        username = body.get("username") or body.get("fnum")
        password = body.get("password")
    else:
        form_data = await request.form()
        body = dict(form_data)
        username = form_data.get("username") or form_data.get("fnum")
        password = form_data.get("password")
    return username, password, body


@router.post("/charge-office/login")
@router.post("/api/auth/charge-office/login")
@router.post("/api/v1/auth/charge-office/login")
async def charge_office_login(
    request: Request,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
):
    username, password, body = await _parse_login_request(request)
    if not username or not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Charge Office Desk ID and Security Key are required.",
        )
    return _authenticate_charge_office_desk(db, logs_db, username, password, body)


@router.post("/login")
@router.post("/api/auth/login")
@router.post("/api/v1/auth/login")
async def login(
    request: Request,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db)
):
    username, password, body = await _parse_login_request(request)

    if not username or not password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Force Number and Password are required."
        )

    # Delegate special CO- station desk usernames directly to the Charge Office auth path
    if _is_charge_office_login_id(username):
        return _authenticate_charge_office_desk(db, logs_db, username, password, body)

    clean_username = normalize_fnum(username)
    alt_username = clean_username.replace("/", "")

    user = db.query(models.Users).filter(
        or_(
            func.trim(func.upper(models.Users.fnum)) == clean_username,
            func.trim(func.upper(models.Users.fnum)) == alt_username,
        )
    ).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect Force Number or password"
        )

    if is_charge_office_user(user):
        return _authenticate_charge_office_desk(db, logs_db, username, password, body)

    if str(user.role).strip().upper() == "REVOKED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACCESS DENIED: Your system access credentials have been revoked by Command. Please contact your Regional Administrator."
        )

    if not user.is_approved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account pending Command approval. Please contact the administrator."
        )

    if not security.verify_password(password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect Force Number or password"
        )

    log_independent_activity(
        logs_db=logs_db,
        fnum=user.fnum,
        action="USER_AUTHENTICATION",
        module="USER_AUTHENTICATION",
        details=f"Officer {user.fnum} successfully authenticated into session."
    )

    access_token = security.create_access_token(
        data={"sub": user.fnum},
        expires_delta=timedelta(minutes=security.ACCESS_TOKEN_EXPIRE_MINUTES)
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "fnum": user.fnum,
        "rank": user.rank or "PC",
        "role": user.role or "USER",
        "name": user.name or "OFFICER",
        "sex": user.sex or "MALE",
        "ipps": user.ipps or "",
        "nin": getattr(user, "nin", "") or "",
        "region": user.region or "KMP HEADQUARTERS",
        "division": user.division or user.station or "HQ",
        "station": user.station or "HQ",
        "position": user.position or "GENERAL DUTIES",
        "email": user.email or "",
        "phone": user.phone or "",
        "permissions": user.permissions or {},
        "profile_photo_path": getattr(user, 'profile_photo_path', '') or '',
        "policy_accepted": getattr(user, 'policy_accepted', True)
    }

@router.get("/charge-office/context")
@router.get("/api/auth/charge-office/context")
@router.get("/api/v1/auth/charge-office/context")
def get_charge_office_context(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Charge Office context applies only to station Charge Office accounts.")
    return get_charge_office_context_payload(db, current_user, getattr(current_user, "_charge_office_session", None))

@router.post("/charge-office/handover")
@router.post("/api/auth/charge-office/handover")
@router.post("/api/v1/auth/charge-office/handover")
def handover_charge_office_shift(
    payload: ChargeOfficeHandoverRequest,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if not is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Shift handover applies only to station Charge Office accounts.")

    current_sess = getattr(current_user, "_charge_office_session", None)
    desk_sig = (current_sess or {}).get("officer_signature") or current_user.fnum
    updated = apply_charge_office_handover(db, current_user, current_sess, payload.model_dump())
    oc_info = updated["oc_station"]
    duty_officer = updated["duty_officer"]
    sd_constable = updated["sd_constable"]
    extra_shift_summary = _format_additional_personnel_summary(updated.get("additional_personnel"))

    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="CHARGE_OFFICE_SHIFT_HANDOVER",
        module="USER_AUTHENTICATION",
        details=(
            f"Shift handover & desk release [{desk_sig}] at {current_user.station} ({payload.reason or 'SHIFT_HANDOVER'}) | "
            f"SD Constable: {sd_constable.get('fnum')} {sd_constable.get('rank')} {sd_constable.get('name')} | "
            f"Duty Officer: {duty_officer.get('fnum')} {duty_officer.get('rank')} {duty_officer.get('name')} | "
            f"OC Station: {oc_info.get('fnum')} {oc_info.get('rank')} {oc_info.get('name')}{extra_shift_summary}."
        ),
    )

    return {
        "status": "success",
        "message": "Charge Office shift handed over cleanly and desk unlocked for next shift.",
        **updated,
    }

# ====================================================================
# 2. SIGNUP ENDPOINT (WITH HIERARCHICAL APPROVER NOTIFICATIONS)
# ====================================================================
@router.post("/signup", status_code=status.HTTP_201_CREATED)
@router.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
@router.post("/api/v1/auth/signup", status_code=status.HTTP_201_CREATED)
async def signup(
    background_tasks: BackgroundTasks,
    fnum: str = Form(...),
    ipps: str = Form(...),
    nin: Optional[str] = Form(None),
    name: str = Form(...),
    rank: str = Form(...),
    sex: str = Form("MALE"),
    region: str = Form(...),
    station: str = Form(...),
    position: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    password: str = Form(...),
    role: str = Form("USER"),
    division: Optional[str] = Form(None),
    profile_photo_path: Optional[str] = Form(None),
    policy_accepted: bool = Form(False),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db)
):
    if not policy_accepted:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Error: You must accept the Terms, Information Security Policy & User Guide to register."
        )

    if len(password) > 72:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password exceeds maximum allowed length."
        )

    clean_fnum = normalize_fnum(fnum)
    clean_nin = validate_and_normalize_nin(nin)
    clean_phone = validate_and_normalize_phone(phone)
    clean_ipps = str(ipps).strip() if ipps else None
    clean_region = str(region).strip().upper()
    clean_station = str(station).strip().upper()
    clean_role = str(role).strip().upper()
    clean_position = str(position).strip().upper()

    duplicate_filters = [
        func.trim(func.upper(models.Users.fnum)) == clean_fnum
    ]
    if clean_ipps:
        duplicate_filters.append(func.trim(func.upper(models.Users.ipps)) == clean_ipps)
    if clean_nin:
        duplicate_filters.append(func.trim(func.upper(models.Users.nin)) == clean_nin)

    existing_user = db.query(models.Users).filter(or_(*duplicate_filters)).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration Error: Force/File Number, IPPS, or NIN is already registered."
        )

    uploaded_photo_url = profile_photo_path
    if file and BUCKET_NAME:
        try:
            file_bytes = await file.read()
            ext = file.filename.split('.')[-1].lower() if '.' in file.filename else 'jpg'
            s3_key = f"user_profiles/{clean_fnum.replace('/', '_')}_{int(datetime.utcnow().timestamp())}.{ext}"
            s3_client.put_object(
                Bucket=BUCKET_NAME,
                Key=s3_key,
                Body=file_bytes,
                ContentType=file.content_type or 'image/jpeg'
            )
            uploaded_photo_url = f"https://{BUCKET_NAME}.s3.{os.getenv('AWS_REGION', 'eu-central-1')}.amazonaws.com/{s3_key}"
        except Exception as upload_err:
            print(f"S3 Direct Upload fallback notice: {upload_err}")

    hashed_password = security.get_password_hash(password)

    new_user = models.Users(
        fnum=clean_fnum,
        ipps=clean_ipps,
        nin=clean_nin,
        name=str(name).strip().upper(),
        rank=str(rank).strip().upper(),
        sex=str(sex).strip().upper(),
        region=clean_region,
        division=str(division or station).strip().upper(),
        station=clean_station,
        position=clean_position if clean_position else "GENERAL DUTIES",
        email=str(email).strip() if email else None,
        phone=clean_phone,
        role=clean_role if clean_role else "USER",
        hashed_password=hashed_password,
        profile_photo_path=uploaded_photo_url or "",
        is_approved=False,
        permissions={},
        comments=None,
        policy_accepted=True,
        policy_accepted_at=datetime.utcnow()
    )

    try:
        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        log_independent_activity(
            logs_db=logs_db,
            fnum=clean_fnum,
            action="USER_REGISTRATION",
            module="USER_ACCOUNTS",
            details=f"New officer account registered: {name} ({rank}) for station {clean_station}."
        )

        approvers = db.query(models.Users).filter(
            models.Users.is_approved == True,
            models.Users.email.isnot(None),
            or_(
                func.upper(models.Users.role).in_(["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]),
                and_(
                    func.upper(models.Users.region) == clean_region,
                    func.upper(models.Users.role).in_(["RPC", "SYSTEM_MANAGER", "REGIONAL_ADMIN", "DIVISION_ADMIN"])
                ),
                and_(
                    func.upper(models.Users.station) == clean_station,
                    func.upper(models.Users.role) == "STATION_ADMIN"
                )
            )
        ).all()

        approver_emails = [appr.email for appr in approvers if appr.email and "@" in appr.email]
        if approver_emails:
            subject = f"Pending User Approval Request: {rank} {name}".strip()
            html_body = f"""
            <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
                <h2 style="color: #b91c1c; margin-top: 0;">New User Account Awaiting Approval</h2>
                <p>An officer has signed up and is requesting clearance within your command jurisdiction:</p>
                <ul style="line-height: 1.6; background: #f8fafc; padding: 15px; border-radius: 6px;">
                    <li><strong>Name & Rank:</strong> {rank} {name}</li>
                    <li><strong>F-Number / IPPS:</strong> {clean_fnum}</li>
                    <li><strong>Requested Station:</strong> {clean_station}</li>
                    <li><strong>Requested Region:</strong> {clean_region}</li>
                </ul>
                <p>Please log in to the KMP Centralised Security Data Management System to review and authorize this request.</p>
            </div>
            """
            # 🟢 FIX: Run email via a thread to avoid BackgroundTasks asyncio conflicts
            def send_signup_email_thread(emails, sub, body):
                try:
                    asyncio.run(send_auth_notification(emails, sub, body))
                except Exception as e:
                    print(f"❌ Threaded signup email failed: {e}")

            threading.Thread(
                target=send_signup_email_thread,
                args=(list(set(approver_emails)), subject, html_body),
                daemon=True
            ).start()

        return {
            "status": "success",
            "message": "Access authorization request submitted. Awaiting Command approval."
        }
    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Registration database error: {str(e)}"
        )

# ====================================================================
# 3. USER APPROVAL ENDPOINT (WITH USER NOTIFICATION EMAIL)
# ====================================================================
@router.put("/users/{user_id}/approve")
@router.put("/api/v1/users/{user_id}/approve")
def approve_user_account(
    user_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    if str(current_user.role).strip().upper() not in ["SUPER_ADMIN", "ADMIN", "RPC", "SYSTEM_MANAGER"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Administrator rights required.")

    target_user = db.query(models.Users).filter(models.Users.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="User account not found.")

    target_user.is_approved = True
    db.commit()
    db.refresh(target_user)

    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="APPROVE_USER",
        module="USER_ACCOUNTS",
        details=f"User account approved for {target_user.fnum} ({target_user.name})."
    )

    if target_user.email and "@" in target_user.email:
        subject = "Account Approved: KMP Centralised Security System Clearance Granted"
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
            <h2 style="color: #16a34a; margin-top: 0;">✅ Account Approval Granted</h2>
            <p>Dear {target_user.rank or ''} {target_user.name},</p>
            <p>Your account request for the <strong>KMP Centralised Security Data Management System</strong> has been officially reviewed and approved by command authority.</p>
            <p>You can now log in using your registered credentials to access your designated modules:</p>
            <ul style="line-height: 1.6; background: #f8fafc; padding: 15px; border-radius: 6px;">
                <li><strong>Assigned Station:</strong> {target_user.station}</li>
                <li><strong>Assigned Region:</strong> {target_user.region}</li>
                <li><strong>F-Number / ID:</strong> {target_user.fnum}</li>
            </ul>
            <p style="margin-top: 20px;">Welcome aboard, officer.</p>
        </div>
        """
        # 🟢 FIX: Run email via a thread to avoid BackgroundTasks asyncio conflicts
        def send_approval_email_thread(email, sub, body):
            try:
                asyncio.run(send_auth_notification([email], sub, body))
            except Exception as e:
                print(f"❌ Threaded approval email failed: {e}")

        threading.Thread(
            target=send_approval_email_thread,
            args=(target_user.email, subject, html_body),
            daemon=True
        ).start()

    return {"status": "success", "message": f"User {target_user.name} has been successfully approved and notified."}

# ====================================================================
# 4. PROFILE PHOTO UPLOAD ENDPOINT
# ====================================================================
@router.post("/upload-profile")
@router.post("/api/v1/users/upload-profile")
async def upload_user_profile_photo(
    file: UploadFile = File(...),
    fnum: Optional[str] = Form("NEW_USER"),
    category: Optional[str] = Form("user_profile")
):
    try:
        contents = await file.read()
        clean_fnum = normalize_fnum(fnum).replace("/", "_")
        ext = file.filename.split('.')[-1].lower() if '.' in file.filename else 'jpg'
        s3_key = f"user_profiles/{clean_fnum}_{int(datetime.utcnow().timestamp())}.{ext}"

        if BUCKET_NAME:
            try:
                s3_client.put_object(
                    Bucket=BUCKET_NAME,
                    Key=s3_key,
                    Body=contents,
                    ContentType=file.content_type or 'image/jpeg'
                )
                s3_url = f"https://{BUCKET_NAME}.s3.{os.getenv('AWS_REGION', 'eu-central-1')}.amazonaws.com/{s3_key}"
                return {
                    "full_s3_url": s3_url,
                    "cloud_storage_path": s3_key
                }
            except Exception as s3_err:
                print(f"S3 Upload failed, saving locally: {s3_err}")

        os.makedirs("uploads/profiles", exist_ok=True)
        local_filename = f"{clean_fnum}_{int(datetime.utcnow().timestamp())}.{ext}"
        local_path = os.path.join("uploads/profiles", local_filename)
        with open(local_path, "wb") as f:
            f.write(contents)

        return {
            "full_s3_url": f"/uploads/profiles/{local_filename}",
            "cloud_storage_path": f"uploads/profiles/{local_filename}"
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Image upload failed: {str(e)}")

# ====================================================================
# 5. PASSWORD RESET REQUEST ENDPOINT
# ====================================================================
@router.post("/request-reset")
@router.post("/api/v1/auth/request-reset")
async def request_password_reset(
    fnum: str = Form(...),
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db)
):
    clean_fnum = normalize_fnum(fnum)
    user = (
        _find_charge_office_user(db, clean_fnum)
        if _is_charge_office_login_id(clean_fnum)
        else db.query(models.Users).filter(
            func.trim(func.upper(models.Users.fnum)) == clean_fnum
        ).first()
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Officer with Force/File number '{clean_fnum}' is not registered."
        )

    resolved_fnum = normalize_fnum(user.fnum)
    ResetModel = getattr(models, 'Password_Reset_Requests', getattr(models, 'PasswordResetRequests', None))
    if ResetModel:
        existing_req = db.query(ResetModel).filter(
            func.trim(func.upper(ResetModel.fnum)) == resolved_fnum,
            ResetModel.status == "PENDING"
        ).first()

        if not existing_req:
            new_req = ResetModel(
                fnum=resolved_fnum,
                name=user.name,
                rank=user.rank,
                station=user.station,
                region=user.region,
                status="PENDING"
            )
            db.add(new_req)
            db.commit()

            log_independent_activity(
                logs_db=logs_db,
                fnum=resolved_fnum,
                action="PASSWORD_RESET_REQUEST",
                module="PASSWORD_RESETS",
                details="Password recovery requested."
            )

    return {"status": "success", "message": "Password reset request submitted to Command."}

# ====================================================================
# 6. USER PASSWORD, PROFILE UPDATE, REVOCATION & PERMANENT DELETION
# ====================================================================
@router.put("/change-password")
@router.put("/api/v1/users/change-password")
def change_password(
    data: schemas.PasswordChangeReq,
    current_user: models.Users = Depends(get_current_user),
    logs_db: Session = Depends(get_logs_db),
    db: Session = Depends(database.get_db)
):
    if not security.verify_password(data.old_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password incorrect.")

    if data.old_password == data.new_password:
        raise HTTPException(
            status_code=400,
            detail="Security Error: Your new password cannot be the same as your current password. Please choose a unique key."
        )

    current_user.hashed_password = security.get_password_hash(data.new_password)

    try:
        db.commit()

        log_independent_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action="PASSWORD_CHANGE",
            module="SECURITY_VAULT",
            details="Security key (password) updated successfully."
        )

        return {"status": "success", "message": "Security Key successfully updated. Previous password has been invalidated."}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Database commit error: {str(e)}")

@router.put("/profile/update")
@router.put("/api/v1/users/profile/update")
def update_profile(
    data: schemas.UserUpdate,
    current_user: models.Users = Depends(get_current_user),
    logs_db: Session = Depends(get_logs_db),
    db: Session = Depends(database.get_db)
):
    if data.name: current_user.name = str(data.name).strip().upper()
    if data.rank: current_user.rank = str(data.rank).strip().upper()
    if data.region: current_user.region = str(data.region).strip().upper()
    if data.station: current_user.station = str(data.station).strip().upper()
    if data.email: current_user.email = str(data.email).strip()
    if data.phone:
        current_user.phone = validate_and_normalize_phone(data.phone)
    if getattr(data, 'nin', None):
        current_user.nin = validate_and_normalize_nin(data.nin)
    if getattr(data, 'sex', None):
        current_user.sex = str(data.sex).strip().upper()
    if data.profile_photo_path: current_user.profile_photo_path = data.profile_photo_path

    db.commit()
    db.refresh(current_user)

    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="PROFILE_UPDATE",
        module="USER_PROFILE",
        details="Officer profile metadata updated."
    )

    return {"status": "success", "message": "Profile updated successfully."}

@router.delete("/users/{fnum:path}/revoke")
@router.delete("/api/v1/users/{fnum:path}/revoke")
def revoke_user_access(
    fnum: str,
    reason: str = "Administrative Revocation",
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(require_admin)
):
    clean_fnum = normalize_fnum(fnum)
    target_user = db.query(models.Users).filter(
        func.trim(func.upper(models.Users.fnum)) == clean_fnum
    ).first()

    if not target_user:
        raise HTTPException(status_code=404, detail="User record not found.")

    target_user.role = "REVOKED"
    target_user.is_approved = False

    try:
        db.commit()

        log_independent_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action="REVOKE_USER_ACCESS",
            module="ACCESS_MATRIX",
            details=f"User access revoked for {clean_fnum}. Reason: {reason}"
        )

        return {"status": "success", "message": f"Access successfully revoked for {clean_fnum}."}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Database revocation error: {str(e)}")

@router.delete("/users/{fnum:path}/permanent-delete")
@router.delete("/api/v1/users/{fnum:path}/permanent-delete")
def permanent_delete_user(
    fnum: str,
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(require_admin)
):
    if current_user.role != "SUPER_ADMIN":
        raise HTTPException(status_code=403, detail="Clearance Denied: Only Super Admins can permanently delete accounts.")

    clean_fnum = normalize_fnum(fnum)
    target_user = db.query(models.Users).filter(
        func.trim(func.upper(models.Users.fnum)) == clean_fnum
    ).first()

    if not target_user:
        raise HTTPException(status_code=404, detail="Command user record not found.")

    try:
        db.delete(target_user)
        db.commit()

        log_independent_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action="PERMANENT_ACCOUNT_PURGE",
            module="SECURITY_VAULT",
            details=f"Account {clean_fnum} permanently purged from database."
        )

        return {"status": "success", "message": f"Account {clean_fnum} permanently deleted from database."}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Database deletion error: {str(e)}")

# ====================================================================
# 7. PUBLIC UNAUTHENTICATED FAULT / CRASH TELEMETRY ENDPOINT
# ====================================================================
class PublicGlitchTelemetryPayload(BaseModel):
    console_logs: Optional[List[str]] = []
    network_errors: Optional[List[str]] = []
    current_page: Optional[str] = "Login / Signup Portal"
    glitch_category: Optional[str] = "PUBLIC_PORTAL_FAILURE"
    element_point: Optional[str] = "Sign-In Form"
    description: Optional[str] = "Unauthenticated fault report"
    attempted_fnum: Optional[str] = ""

def process_public_crash_bg(payload: PublicGlitchTelemetryPayload, user_identity: str):
    db_gen = database.get_db()
    logs_db_gen = get_logs_db()
    db = next(db_gen)
    logs_db = next(logs_db_gen)

    try:
        captured_logs = payload.console_logs or []
        network_logs = payload.network_errors or []

        ai_diagnosis = "Autonomous diagnosis unavailable (AI bypass or timeout)."
        api_key = os.getenv("GEMINI_API_KEY")

        prompt_text = (
            f"Analyze this UI crash on page '{payload.current_page}'.\n"
            f"User Identity: {user_identity}\n"
            f"Console: {json.dumps(captured_logs)}\n"
            f"Network: {json.dumps(network_logs)}\n"
            f"User Description: {payload.description}\n\n"
            "Provide a clean, plain-text technical report addressing strictly these 4 points:\n"
            "1. The Glitch: What exactly failed?\n"
            "2. The Location: Where in the UI or codebase is it happening?\n"
            "3. The User: Who experienced this?\n"
            "4. The Remedy: Actionable fix for the development/admin team."
        )

        if api_key and (captured_logs or network_logs):
            try:
                client = genai.Client(api_key=api_key)
                response = client.models.generate_content(
                    model=os.getenv("GEMINI_MODEL", "gemini-helium"),
                    contents=prompt_text,
                    config=types.GenerateContentConfig(
                        system_instruction="You are a strict QA system debugger for law enforcement software. Return only the requested report concisely."
                    )
                )
                ai_diagnosis = response.text if hasattr(response, 'text') else str(response)
            except Exception as ai_err:
                print(f"AI Auto-Diagnosis skipped: {ai_err}")

        LogModel = getattr(models, 'AI_Command_Logs', getattr(models, 'AICommandLogs', None))
        if LogModel:
            new_ai_log = LogModel(
                fnum=user_identity,
                prompt=f"PUBLIC CRASH DIAGNOSTIC FOR {payload.current_page}: {payload.description} | CONSOLE: {json.dumps(captured_logs)}",
                response=ai_diagnosis,
                target_region="KMP HEADQUARTERS",
                target_station="PUBLIC_PORTAL"
            )
            db.add(new_ai_log)

        glitch_summary = (
            f"<div style='background-color: #fef2f2; border-left: 4px solid #b91c1c; padding: 15px; margin-bottom: 20px;'>"
            f"<h3 style='color: #991b1b; margin-top: 0;'>PUBLIC PORTAL FAULT TELEMETRY</h3>"
            f"<p><strong>Category:</strong> {payload.glitch_category}</p>"
            f"<p><strong>Portal Page:</strong> {payload.current_page}</p>"
            f"<p><strong>Attempted User ID:</strong> {user_identity}</p>"
            f"<p><strong>Description:</strong> {payload.description}</p>"
            f"</div>"
            f"<div style='background-color: #f8fafc; border: 1px solid #cbd5e1; padding: 15px; white-space: pre-wrap;'>"
            f"<h4 style='color: #1e293b; margin-top: 0;'>🤖 AI ROOT-CAUSE ANALYSIS</h4>"
            f"{ai_diagnosis}"
            f"</div>"
            f"<hr/><p style='font-size: 11px; color: #64748b;'><strong>Raw Console Trace:</strong><br/>{json.dumps(captured_logs)}</p>"
        )

        eat_tz = pytz.timezone("Africa/Nairobi")
        uganda_now = datetime.now(eat_tz).replace(tzinfo=None)

        CommModel = getattr(models, 'Admin_Communication', getattr(models, 'AdminCommunication', None))
        if CommModel:
            matched_sender = db.query(models.Users).filter(
                func.trim(func.upper(models.Users.fnum)) == user_identity
            ).first()
            if not matched_sender:
                matched_sender = db.query(models.Users).filter(
                    func.upper(models.Users.role) == "SUPER_ADMIN"
                ).first()

            if matched_sender:
                auto_dispatch = CommModel(
                    msg_ref=f"UPF/OPS/PUBLIC-FAULT/{datetime.now().strftime('%Y%m%d%H%M%S')}",
                    sender_fnum=matched_sender.fnum,
                    sender_name=f"Portal Safeguard ({user_identity})",
                    target_audience="ADMINS_ONLY",
                    target_region="KMP HEADQUARTERS",
                    target_fnum="ROLE:SUPER_ADMIN,ROLE:ADMIN",
                    message_type="TECHNICAL_GLITCH_ALERT",
                    subject=f"⚠️ SIGN-IN FAULT DETECTED: {payload.current_page} [{user_identity}]",
                    message=glitch_summary,
                    status="ACTIVE",
                    created_at=uganda_now
                )
                db.add(auto_dispatch)

        db.commit()

        log_independent_activity(
            logs_db=logs_db,
            fnum=user_identity,
            action="PUBLIC_PORTAL_FAULT",
            module="FRONTEND_TELEMETRY",
            details=f"Fault on {payload.current_page} by {user_identity}: {payload.description}"
        )

    except Exception as e:
        db.rollback()
        logs_db.rollback()
        print(f"🚨 Background Public Glitch Processor Failed: {str(e)}")
    finally:
        db.close()
        logs_db.close()

@router.post("/report-crash")
@router.post("/api/v1/ai/report-crash")
@router.post("/api/auth/report-crash")
async def report_public_client_crash(
    payload: PublicGlitchTelemetryPayload,
    background_tasks: BackgroundTasks
):
    try:
        user_identity = payload.attempted_fnum.strip().upper() if payload.attempted_fnum else "PUBLIC_VISITOR"
        background_tasks.add_task(process_public_crash_bg, payload=payload, user_identity=user_identity)

        return {"status": "success", "message": "Fault report securely transmitted to High Command IT Support."}
    except Exception as e:
        print(f"🚨 Public Telemetry Receiver Failed: {str(e)}")
        return {"status": "error", "message": "Failed to queue public crash telemetry."}

# ====================================================================
# 8. ADDITIONAL SYSTEM ENDPOINTS (Session Logging & User Roster)
# ====================================================================

@router.get("/users")
@router.get("/api/v1/users")
def get_all_active_users_auth(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        users = db.query(models.Users).filter(models.Users.is_approved == True).all()
        return [
            {
                "fnum": u.fnum, "name": u.name, "rank": u.rank, "role": u.role,
                "station": u.station, "region": u.region, "division": u.division,
                "position": u.position, "email": u.email, "phone": u.phone,
                "ipps": u.ipps, "sex": u.sex, "profile_photo_path": u.profile_photo_path,
                "permissions": u.permissions
            } for u in users
        ]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/users/recipients-list")
@router.get("/api/v1/users/recipients-list")
def get_recipients_list(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        users = db.query(models.Users).filter(models.Users.is_approved == True).all()
        return [
            {
                "fnum": u.fnum,
                "name": u.name,
                "rank": u.rank,
                "role": u.role,
                "station": u.station,
                "region": u.region,
                "division": u.division,
                "position": u.position,
                "email": u.email,
                "phone": u.phone,
                "ipps": u.ipps,
                "sex": u.sex,
                "profile_photo_path": getattr(u, 'profile_photo_path', '')
            } for u in users
        ]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class SessionLogPayload(BaseModel):
    fnum: Optional[str] = None
    action: Optional[str] = "LOGIN"
    module: Optional[str] = "SESSION_TELEMETRY"
    details: Optional[str] = "Session established"

@router.post("/system/log-session")
@router.post("/api/v1/system/log-session")
@router.post("/activity-logs")
@router.post("/api/v1/activity-logs")
def log_frontend_session_activity(
    request: Request,
    payload: Optional[SessionLogPayload] = Body(default=None),
    token: Optional[str] = Depends(oauth2_scheme),
):
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header.split(" ", 1)[1]
        elif request.cookies and "access_token" in request.cookies:
            token = request.cookies.get("access_token")

    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing session token")

    try:
        decoded = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
        token_fnum = normalize_fnum(decoded.get("sub") or "")
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")

    data = payload or SessionLogPayload()
    target_fnum = token_fnum or normalize_fnum(data.fnum or "")
    if not target_fnum:
        return {"status": "skipped", "message": "Missing Force Number."}

    logs_db_gen = None
    logs_db = None
    try:
        logs_db_gen = get_logs_db()
        logs_db = next(logs_db_gen)
        log_independent_activity(
            logs_db=logs_db,
            fnum=target_fnum,
            action=data.action or "LOGIN",
            module=data.module or "SESSION_TELEMETRY",
            details=data.details or "Session established",
        )
        return {"status": "success", "message": "Session telemetry recorded."}
    except Exception as e:
        print(f"⚠️ Non-fatal /system/log-session error for [{target_fnum}]: {e}")
        return {"status": "success", "message": "Telemetry received with minor notice."}
    finally:
        if logs_db_gen is not None:
            try:
                logs_db_gen.close()
            except Exception:
                pass
        elif logs_db is not None:
            try:
                logs_db.close()
            except Exception:
                pass


@router.post("/log-logout")
@router.post("/api/auth/log-logout")
@router.post("/api/v1/auth/log-logout")
def log_user_logout(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(database.get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    desk_sig = ""
    if is_charge_office_user(current_user):
        raw_token = token
        if not raw_token:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.startswith("Bearer "):
                raw_token = auth_header.split(" ", 1)[1]
            elif request.cookies and "access_token" in request.cookies:
                raw_token = request.cookies.get("access_token")

        co_jti = None
        if raw_token:
            try:
                co_jti = jwt.decode(raw_token, security.SECRET_KEY, algorithms=[security.ALGORITHM]).get("co_jti")
            except Exception:
                co_jti = None
        current_sess = getattr(current_user, "_charge_office_session", None)
        if current_sess and current_sess.get("officer_signature"):
            desk_sig = f" [{current_sess['officer_signature']}]"
        close_charge_office_session(current_user, co_jti, reason="LOGOUT")

    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="LOGOUT",
        module="USER_AUTHENTICATION",
        details=f"Officer {current_user.fnum}{desk_sig} {current_user.rank or ''} {current_user.name or ''} securely logged out.".strip()
    )
    return {"status": "success", "message": "Logout recorded."}

@router.post("/log-timeout")
@router.post("/api/auth/log-timeout")
@router.post("/api/v1/auth/log-timeout")
def log_user_timeout(
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="TIMEOUT",
        module="SESSION_TELEMETRY",
        details=f"Officer {current_user.fnum} {current_user.rank or ''} {current_user.name or ''} session timed out due to inactivity.".strip()
    )
    return {"status": "success", "message": "Session timeout recorded."}

@router.post("/heartbeat")
@router.post("/heartbeat/")
@router.post("/api/v1/users/heartbeat")
@router.post("/api/v1/users/heartbeat/")
def auth_heartbeat(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(get_current_user),
):
    db.query(models.Users).filter(models.Users.id == current_user.id).update(
        {"last_active_at": get_eat_datetime()},
        synchronize_session=False,
    )
    db.commit()

    token_data: Dict[str, Any] = {"sub": current_user.fnum}

    raw_token = token
    if not raw_token and request:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            raw_token = auth_header.split(" ", 1)[1].strip()
        elif request.cookies:
            raw_token = request.cookies.get("access_token")

    expires_delta = timedelta(minutes=security.ACCESS_TOKEN_EXPIRE_MINUTES)
    if raw_token:
        try:
            claims = jwt.decode(raw_token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
            if claims.get("account_type") == "CHARGE_OFFICE":
                for k in ("co_jti", "co_desk", "desk_number", "account_type"):
                    if k in claims:
                        token_data[k] = claims[k]
                expires_delta = timedelta(hours=CHARGE_OFFICE_SHIFT_HOURS)
        except JWTError:
            pass

    new_token = security.create_access_token(data=token_data, expires_delta=expires_delta)
    return {
        "status": "alive",
        "access_token": new_token,
        "new_token": new_token,
        "token_type": "bearer",
    }
