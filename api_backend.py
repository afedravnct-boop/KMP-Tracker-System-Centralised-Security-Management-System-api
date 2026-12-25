# api_backend.py
import io
import os
import gc
import re
import html
import uuid
import asyncio
import secrets
import string
import json
import base64
import hmac
from datetime import datetime, timedelta
from typing import Optional, List, Union

import pytz
import uvicorn
import pyzipper
import pandas as pd
import numpy as np

from services.storage import s3_client, BUCKET_NAME, build_s3_url
from botocore.exceptions import ClientError
from dotenv import load_dotenv

from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, Form, BackgroundTasks, Request, Query
from fastapi.responses import StreamingResponse, FileResponse, RedirectResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from fastapi_mail import ConnectionConfig, FastMail, MessageSchema
from app.core.security import decode_access_token, JWTError
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm.attributes import flag_modified
from passlib.context import CryptContext
import openpyxl
from openpyxl.styles import Alignment, PatternFill, Font

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Internal Imports
from app import models, schemas, database
from app.database import engine, get_db, get_logs_db, SQLALCHEMY_DATABASE_URL
from app.core import security
from auth import router as auth_router, get_current_user
from routers.activity_logger import record_neon_activity, SystemActivityMiddleware
from routers.weekly_briefing import run_weekly_tactical_briefing_job

# ==========================================
# 0. LOAD ENVIRONMENT VARIABLES & CONFIG
# ==========================================
load_dotenv()

ENABLE_API_DOCS = os.getenv("ENABLE_API_DOCS", "false").strip().lower() == "true"

app = FastAPI(
    title="KMP Centralised Security Data Management System",
    docs_url="/docs" if ENABLE_API_DOCS else None,
    redoc_url="/redoc" if ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if ENABLE_API_DOCS else None,
)

# Import all modular routers
from routers import (
    document_upload,
    general_documents,
    command_templates,
    agric_summary,
    nominal_roll,
    crime_registry,
    lockup_matrix,
    establishments,
    success_stories,
    admin_communication,
    ai_router,
    analytics_export,
    statistics,
    exhibits,
    hr_router,
    consolidated_ledger,
    admin_users,
    charge_office_handover,
    account_activity_history,
    eru_999,
    interop_router, 
    cold_archive,
    events_management,
    canine_operations,
    disciplinary_records, 
)

# ==========================================
# ROUTER INCLUSIONS
# ==========================================
app.include_router(analytics_export.router)
app.include_router(statistics.router)
app.include_router(document_upload.router)
app.include_router(general_documents.router)
app.include_router(command_templates.router)
app.include_router(agric_summary.router)
app.include_router(nominal_roll.router)
app.include_router(crime_registry.router)
app.include_router(lockup_matrix.router)
app.include_router(establishments.router)
app.include_router(success_stories.router)
app.include_router(admin_communication.router)
app.include_router(ai_router.router)
app.include_router(auth_router)
app.include_router(exhibits.router)
app.include_router(hr_router.router)
app.include_router(consolidated_ledger.router)
app.include_router(admin_users.router)
app.include_router(charge_office_handover.router)
app.include_router(account_activity_history.router)
app.include_router(eru_999.router)
app.include_router(interop_router.router)
app.include_router(cold_archive.router)
app.include_router(events_management.router)
app.include_router(canine_operations.router)
app.include_router(disciplinary_records.router)

# ==========================================
# GLOBAL EXCEPTION HANDLER
# ==========================================
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import traceback
    traceback.print_exc()

    origin = request.headers.get("origin", "*")

    return JSONResponse(
        status_code=500,
        content={"detail": f"Backend System Crash: {str(exc)}"},
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Methods": "*",
            "Access-Control-Allow-Headers": "*",
        }
    )

from services.hybrid_mailer import build_smtp_config

conf = build_smtp_config()

# ==========================================
# REGIONAL HIERARCHY & DUAL-EQUIVALENCE
# ==========================================
REGIONAL_HIERARCHY = {
    "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KMP NORTH", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
    "KMP EAST": ["KMP EAST HEADQUARTERS", "KMP EAST", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
    "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "KMP SOUTH", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
    "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
    "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
}

def format_crime_category(cat: str) -> str:
    """🟢 Normalizes raw database category phrases into clean English titles."""
    if not cat:
        return "GENERAL INCIDENT"
    c = str(cat).strip().upper()
    mapping = {
        "DEATH SUDDEN": "Sudden Death",
        "DEATH_SUDDEN": "Sudden Death",
        "FIREOUTBREAK": "Fire Outbreak",
        "FIRE OUTBREAK": "Fire Outbreak",
        "BY DEATH DROWNING": "Death by Drowning",
        "DEATH DROWNING": "Death by Drowning",
        "AGGRAVATED ROBBERY": "Aggravated Robbery",
        "MURDER SUSPECTED": "Suspected Murder",
        "ATTEMPTED MURDER": "Attempted Murder",
        "DEFILEMENT / RAPE": "Defilement / Rape"
    }
    return mapping.get(c, c.replace("_", " ").title())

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

def apply_opsec_scope(current_user, query, ModelClass):
    if not ModelClass or not current_user:
        return query.filter(text("1=0"))

    user_role = str(current_user.role).strip().upper() if current_user.role else ""
    user_pos = str(current_user.position).strip().upper() if current_user.position else ""
    user_reg = str(current_user.region).strip().upper() if current_user.region else ""
    user_stn = str(current_user.station).strip().upper() if current_user.station else ""

    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}

    is_absolute_global = (
        user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "DEPUTY COMMANDER"] or
        "KMP COMMANDER" in user_pos or
        "DEPUTY KMP COMMANDER" in user_pos or
        "KMP ADMIN" in user_pos or
        perms.get("view_global_roster") is True or
        perms.get("global_observer") is True
    )

    is_kmp_sys_mgr = (
        user_role == "SYSTEM_MANAGER" and
        user_reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"] and
        "KMP" in user_pos
    )

    is_regional_command = (
        user_role in ["RPC", "DEPUTY_RPC", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "DIVISION_ADMIN", "STATION_ADMIN"] or
        "HR" in user_pos
    )

    if is_absolute_global or is_kmp_sys_mgr:
        return query

    elif is_regional_command or user_reg in REGIONAL_HIERARCHY:
        conds = []
        if hasattr(ModelClass, 'region'):
            conds.append(func.upper(ModelClass.region) == user_reg)

        if hasattr(ModelClass, 'station') and user_reg in REGIONAL_HIERARCHY:
            expanded_stns = set()
            for s in REGIONAL_HIERARCHY[user_reg]:
                expanded_stns.add(s)
                expanded_stns.add(s.replace(' HEADQUARTERS', '').replace(' HQ', ''))
                expanded_stns.add(s + ' HEADQUARTERS')
                expanded_stns.add(s + ' HQ')

            conds.append(func.upper(ModelClass.station).in_(list(expanded_stns)))

        if conds:
            return query.filter(or_(*conds))
        return query.filter(text("1=0"))

    elif hasattr(ModelClass, 'station'):
        if perms.get("acc_documents") is True or perms.get("global_observer") is True:
            return query
        clean_stn = user_stn
        base_stn = clean_stn.replace(" HEADQUARTERS", "").replace(" HQ", "").strip()
        stn_variants = {v for v in (clean_stn, base_stn, f"{base_stn} HEADQUARTERS", f"{base_stn} HQ") if v}
        return query.filter(func.upper(ModelClass.station).in_(list(stn_variants)))

    return query.filter(text("1=0"))

# ==========================================
# UNIVERSAL EXPORT HELPERS
# ==========================================
def clean_html_for_export(raw_text):
    if not raw_text or not isinstance(raw_text, str):
        return raw_text
    text = html.unescape(raw_text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text

def serialize_model_row(row):
    if not row:
        return {}
    if isinstance(row, dict):
        d = row.copy()
    elif hasattr(row, '__dict__'):
        d = row.__dict__.copy()
        d.pop('_sa_instance_state', None)
    else:
        return {}
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.strftime("%Y-%m-%d %H:%M:%S")
        elif hasattr(v, 'isoformat'):
            d[k] = v.isoformat()
        elif hasattr(v, '__float__') and not isinstance(v, (int, float, str, bool)):
            d[k] = float(v)
        elif k in ['category', 'offence', 'type'] and isinstance(v, str):
            d[k] = format_crime_category(v)
    return d

def get_model_safe(*model_names):
    for name in model_names:
        if hasattr(models, name):
            return getattr(models, name)
    return None

def get_eat_time():
    eat_tz = pytz.timezone('Africa/Nairobi')
    return datetime.now(eat_tz).strftime('%Y-%m-%d %H:%M:%S')

def log_independent_activity(logs_db: Session, fnum: str, action: str, module: str, details: str):
    try:
        new_activity = models.Activity_Logs(
            fnum=str(fnum or "SYSTEM").strip().upper(),
            action=str(action or "ACTION").strip().upper(),
            module=str(module or "GENERAL").strip().upper(),
            details=details,
            created_at=get_eat_time()
        )
        logs_db.add(new_activity)
        logs_db.commit()
    except Exception as e:
        logs_db.rollback()
        print(f"⚠️ Neon Activity Log Failure [{action}]: {str(e)}")

def require_admin_or_observer(current_user: models.Users = Depends(get_current_user)):
    user_role = str(current_user.role or "").strip().upper()
    user_pos = str(current_user.position or "").strip().upper()

    if (
        "ADMIN" in user_role or
        "RPC" in user_role or
        user_role in ["SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER", "DEPUTY COMMANDER"] or
        any(k in user_pos for k in ["KMP COMMANDER", "DEPUTY KMP COMMANDER", "RPC", "SYSTEM MANAGER"])
    ):
        return current_user

    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}

    def has_perm(key: str) -> bool:
        val = perms.get(key)
        return val is True or str(val).strip().lower() == "true"

    if any(has_perm(k) for k in [
        "global_observer",
        "global_open",
        "bypass_jurisdiction",
        "view_global_roster",
        "acc_approvals",
        "system_admin",
        "can_approve"
    ]):
        return current_user

    raise HTTPException(
        status_code=403,
        detail="Clearance Denied: Admin or Global Observer privileges required."
    )

def require_export_privilege(current_user: models.Users = Depends(get_current_user)):
    user_role = str(current_user.role).strip().upper() if current_user.role else ""
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}

    if (
        user_role not in ["ADMIN", "SUPER_ADMIN", "RPC"] and
        not perms.get("export_data", False) and
        not perms.get("global_observer", False) and
        not perms.get("view_global_roster", False)
    ):
        raise HTTPException(status_code=403, detail="Clearance Denied: Data Export Privileges Required.")
    return current_user

# ==========================================
# 2. STARTUP & MIDDLEWARE
# ==========================================
@app.get("/")
@app.head("/")
def health_check():
    return {
        "status": "online",
        "message": "KMP Centralised Security API is running securely."
    }

RUN_STARTUP_DDL = os.getenv("RUN_STARTUP_DDL", "true").strip().lower() == "true"

if RUN_STARTUP_DDL:
    try:
        models.Base.metadata.create_all(bind=engine, checkfirst=True)
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS status VARCHAR(32) DEFAULT 'ACTIVE'"))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS charge_office_desk_sessions (
                    id SERIAL PRIMARY KEY,
                    jti VARCHAR(64) UNIQUE NOT NULL,
                    account_fnum VARCHAR(64) NOT NULL,
                    station VARCHAR(120) NOT NULL,
                    region VARCHAR(120) NOT NULL,
                    desk_number INTEGER NOT NULL,
                    desk_label VARCHAR(32) NOT NULL,
                    desk_officer_fnum VARCHAR(64),
                    desk_officer_rank VARCHAR(32),
                    desk_officer_name VARCHAR(160),
                    desk_officer_phone VARCHAR(32),
                    oc_station_json TEXT,
                    duty_officer_json TEXT,
                    sd_constable_json TEXT,
                    additional_personnel_json TEXT,
                    otp_code VARCHAR(12),
                    otp_expires_at TIMESTAMP,
                    is_verified BOOLEAN NOT NULL DEFAULT FALSE,
                    verified_at TIMESTAMP,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    shift_started_at TIMESTAMP NOT NULL,
                    shift_expires_at TIMESTAMP NOT NULL,
                    last_seen_at TIMESTAMP,
                    ended_at TIMESTAMP,
                    ended_reason VARCHAR(64)
                );
            """))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS idx_co_desk_sess_station_active "
                "ON charge_office_desk_sessions (station, active);"
            ))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS charge_office_shift_states (
                    id SERIAL PRIMARY KEY,
                    station_key VARCHAR(180) UNIQUE NOT NULL,
                    station VARCHAR(120) NOT NULL,
                    region VARCHAR(120) NOT NULL,
                    duty_officer_json TEXT,
                    sd_constable_json TEXT,
                    additional_personnel_json TEXT,
                    desk_officers_json TEXT,
                    updated_at TIMESTAMP NOT NULL
                );
            """))
            conn.execute(text("""
                DO $$
                BEGIN
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'charge_office_handovers' AND column_name = 'created_by_account'
                    ) THEN
                        ALTER TABLE charge_office_handovers ALTER COLUMN created_by_account TYPE VARCHAR(255);
                    END IF;
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'charge_office_shift_handovers' AND column_name = 'created_by_account'
                    ) THEN
                        ALTER TABLE charge_office_shift_handovers ALTER COLUMN created_by_account TYPE VARCHAR(255);
                    END IF;
                END $$;
            """))
            conn.execute(text("""
                ALTER TABLE charge_office_desk_sessions
                    ADD COLUMN IF NOT EXISTS oc_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS oc_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS oc_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS duty_officer_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS duty_officer_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS duty_officer_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS duty_cadence VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS sd_constable_1_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS sd_constable_1_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS sd_constable_1_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS sd_constable_2_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS sd_constable_2_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS sd_constable_2_name VARCHAR(160);
            """))
            conn.execute(text("""
                ALTER TABLE charge_office_shift_states
                    ADD COLUMN IF NOT EXISTS oc_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS oc_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS oc_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS duty_officer_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS duty_officer_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS duty_officer_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS duty_cadence VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS orderly_sgt_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS orderly_sgt_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS orderly_sgt_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS sd_constable_1_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS sd_constable_1_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS sd_constable_1_name VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS sd_constable_2_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS sd_constable_2_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS sd_constable_2_name VARCHAR(160);
            """))
            conn.execute(text("""
                ALTER TABLE charge_office_handovers
                    ADD COLUMN IF NOT EXISTS desk_label VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS officer_fnum VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS officer_rank VARCHAR(32),
                    ADD COLUMN IF NOT EXISTS officer_name VARCHAR(160);
            """))
            conn.execute(text("""
                ALTER TABLE IF EXISTS eru_999_incidents
                    ADD COLUMN IF NOT EXISTS category VARCHAR(100) DEFAULT 'CRIMINAL ACTIVITY',
                    ADD COLUMN IF NOT EXISTS entered_by VARCHAR(255),
                    ADD COLUMN IF NOT EXISTS last_updated_by VARCHAR(255),
                    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP;
            """))
            conn.execute(text("""
                ALTER TABLE IF EXISTS interop_case_links
                    ADD COLUMN IF NOT EXISTS crime_report_id INTEGER,
                    ADD COLUMN IF NOT EXISTS division VARCHAR(80),
                    ADD COLUMN IF NOT EXISTS origin_ref VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS current_ref VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS ref_type VARCHAR(20) NOT NULL DEFAULT 'SD',
                    ADD COLUMN IF NOT EXISTS ref_history JSONB NOT NULL DEFAULT '[]'::jsonb,
                    ADD COLUMN IF NOT EXISTS cid_status VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS assigned_io_ref VARCHAR(120),
                    ADD COLUMN IF NOT EXISTS cid_last_action_at TIMESTAMP,
                    ADD COLUMN IF NOT EXISTS odpp_decision VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS odpp_sanctioned_at TIMESTAMP,
                    ADD COLUMN IF NOT EXISTS prison_facility VARCHAR(120),
                    ADD COLUMN IF NOT EXISTS prison_remand_no VARCHAR(80),
                    ADD COLUMN IF NOT EXISTS prison_custody_status VARCHAR(64),
                    ADD COLUMN IF NOT EXISTS remand_expiry_date TIMESTAMP,
                    ADD COLUMN IF NOT EXISTS next_production_date TIMESTAMP,
                    ADD COLUMN IF NOT EXISTS disposal_order_type VARCHAR(48),
                    ADD COLUMN IF NOT EXISTS disposal_order_ref VARCHAR(100),
                    ADD COLUMN IF NOT EXISTS disposal_order_date TIMESTAMP,
                    ADD COLUMN IF NOT EXISTS exhibit_disposal_status VARCHAR(32) NOT NULL DEFAULT 'NONE',
                    ADD COLUMN IF NOT EXISTS disposal_proof_ref VARCHAR(160),
                    ADD COLUMN IF NOT EXISTS disposal_executed_by VARCHAR(120),
                    ADD COLUMN IF NOT EXISTS disposal_executed_at TIMESTAMP;
            """))
            conn.execute(text("""
                UPDATE interop_case_links
                SET origin_ref = COALESCE(origin_ref, kmp_sd_ref),
                    current_ref = COALESCE(current_ref, kmp_sd_ref)
                WHERE origin_ref IS NULL OR current_ref IS NULL;
            """))
            conn.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_interop_crime_report_id "
                "ON interop_case_links (crime_report_id) WHERE crime_report_id IS NOT NULL;"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_interop_current_ref ON interop_case_links (current_ref);"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_interop_origin_ref ON interop_case_links (origin_ref);"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_interop_ref_type ON interop_case_links (ref_type);"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_interop_disposal_status ON interop_case_links (exhibit_disposal_status);"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_interop_prison_status ON interop_case_links (prison_custody_status);"
            ))

    except Exception as e:
        print(f"Startup metadata notice: {e}")
else:
    print("ℹ️ Startup DDL skipped (RUN_STARTUP_DDL=false — least-privilege runtime mode).")


os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

app.add_middleware(SystemActivityMiddleware)
from routers.universal_forensic_hooks import install_universal_forensic_hooks

install_universal_forensic_hooks()

_extra_origins = [
    o.strip() for o in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://kmp-tracker-system-csdms.vercel.app",
        "https://kmp-tracker-system-centralised-secu.vercel.app",
        "https://kmp-tracker-system-centralised-security-management-adj4h23x4.vercel.app",
        "https://kmp-tracker-system-centralised-security-management-od0odfzxy.vercel.app",
        "https://kmp-tracker-system-centr-aip-afedra-vincent-uganda-police-force.vercel.app",
        *_extra_origins,
    ],
    allow_origin_regex=r"https://kmp-tracker.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"]
)

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

# ==========================================
# 🟢 STRICT SYSTEM LOCKDOWN ENFORCER
# ==========================================
def is_lockdown_exempt(user: models.Users) -> bool:
    if not user:
        return False

    role = str(user.role or "").strip().upper()
    pos = str(user.position or "").strip().upper()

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

def enforce_system_lockdown(db: Session, current_user: models.Users):
    if is_lockdown_exempt(current_user):
        return

    ConfigModel = getattr(models, 'SystemConfig', None)
    if not ConfigModel:
        return

    user_reg = (current_user.region or "").strip().upper()
    user_stn = (current_user.station or "").strip().upper()

    active_locks = db.query(ConfigModel).filter(
        ConfigModel.config_value == 'ACTIVE',
        or_(
            ConfigModel.config_key == 'LOCKDOWN_SYSTEM',
            ConfigModel.config_key == f"LOCKDOWN_REGION_{user_reg}",
            ConfigModel.config_key == f"LOCKDOWN_STATION_{user_stn}"
        )
    ).all()

    if active_locks:
        highest_lock = active_locks[0].config_key
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"🚨 SECURITY LOCKDOWN ACTIVE: System operations for your jurisdiction are currently frozen by High Command [{highest_lock}]. Access is restricted to Supreme Command."
        )


def get_secure_current_user(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_system_lockdown(db, current_user)
    return current_user

# ==========================================
# 3. CORE SYSTEM ENDPOINTS (Users, Heartbeat, Audit Logs)
# ==========================================
@app.get("/api/v1/audit-logs")
def get_audit_logs(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(require_admin_or_observer)
):
    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="VIEW_AUDIT_LOGS",
        module="AUDIT_LOGS",
        details=f"Officer {current_user.name} ({current_user.fnum}) accessed the secure System Audit Logs tab."
    )
    try:
        ActivityModel = getattr(models, 'Activity_Logs', getattr(models, 'ActivityLogs', None))
        if not ActivityModel:
            return []

        admin_auth_modules = [
            "USER_AUTHENTICATION",
            "SESSION",
            "SESSION_TELEMETRY",
            "USER_ACCOUNTS",
            "PASSWORD_RESETS",
            "SECURITY_VAULT",
            "ACCESS_MATRIX",
            "CHARGE_OFFICE_HANDOVER"
        ]

        try:
            from services.interop_access import resolve_interop_access
            resolve_interop_access(current_user)
            admin_auth_modules.append("INTEROP_GATEWAY")
        except HTTPException:
            pass


        logs = logs_db.query(ActivityModel).filter(
            ActivityModel.module.in_(admin_auth_modules)
        ).order_by(ActivityModel.id.desc()).limit(100).all()

        return [
            {
                "id": log.id,
                "event_type": getattr(log, 'action', 'ACTION'),
                "target_user": getattr(log, 'module', ''),
                "status": "SUCCESS",
                "details": getattr(log, 'details', ''),
                "user_fnum": getattr(log, 'fnum', ''),
                "user_name": "",
                "created_at": str(getattr(log, 'created_at', ''))
            } for log in logs
        ]
    except Exception as e:
        print(f"Audit log fetch error: {e}")
        return []

@app.get("/api/v1/audit-logs/export")
def export_audit_logs_excel(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(require_export_privilege)
):
    try:
        log_independent_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action="AUDIT_LOGS_EXPORT",
            module="EXCEL_EXPORTS",
            details=f"Officer {current_user.name} ({current_user.fnum}) downloaded the encrypted audit logs vault archive."
        )

        ActivityModel = getattr(models, 'Activity_Logs', getattr(models, 'ActivityLogs', None))
        if not ActivityModel:
            raise HTTPException(status_code=500, detail="Activity Logs model not configured.")

        logs = logs_db.query(ActivityModel).order_by(ActivityModel.id.desc()).all()

        # Map FNUM -> Officer Name from main db so the User Name column is populated
        users_map = {}
        try:
            all_users = db.query(models.Users.fnum, models.Users.name).all()
            users_map = {str(u[0]).strip().upper(): str(u[1]).strip().upper() for u in all_users if u[0]}
        except Exception:
            pass

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Command Audit Logs"
        ws.append(["ID", "Event Type", "Module / Target", "Status", "Details", "Created At", "User FNUM", "User Name"])

        header_fill = PatternFill(start_color="002060", end_color="002060", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for log in logs:
            details_clean = clean_html_for_export(getattr(log, 'details', ''))

            raw_time = getattr(log, 'created_at', '')
            if hasattr(raw_time, 'strftime'):
                formatted_time = raw_time.strftime("%Y-%m-%d %H:%M:%S")
            else:
                formatted_time = str(raw_time).replace("+00:00", "").replace("T", " ")

            user_fnum = str(getattr(log, 'fnum', '') or '').strip().upper()
            user_name = users_map.get(user_fnum, "SYSTEM" if user_fnum in ("", "SYSTEM", "SYSTEM_CRON") else "N/A")

            ws.append([
                getattr(log, 'id', ''),
                getattr(log, 'action', 'ACTION'),
                getattr(log, 'module', 'SYSTEM'),
                "SUCCESS",
                details_clean,
                formatted_time,
                user_fnum or "SYSTEM",
                user_name
            ])

        for col in ws.columns:
            col_letter = col[0].column_letter
            max_len = max([len(str(cell.value or '')) for cell in col], default=0)
            if col[0].value == "Details":
                ws.column_dimensions[col_letter].width = 50
                for cell in col:
                    if cell.row > 1:
                        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            else:
                ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 35)
                for cell in col:
                    if cell.row > 1:
                        cell.alignment = Alignment(horizontal="center", vertical="center")

        excel_stream = io.BytesIO()
        wb.save(excel_stream)
        excel_stream.seek(0)

        zip_stream = io.BytesIO()
        eat_time = datetime.now(pytz.timezone("Africa/Nairobi")).replace(tzinfo=None)
        stamp = eat_time.strftime("%Y%m%d_%H%M")
        inner_audit_xlsx = f"KMP_Command_Audit_Logs_{stamp}.xlsx"
        zip_audit_name = f"KMP_Command_Audit_Logs_{stamp}.zip"

        with pyzipper.AESZipFile(
            zip_stream, 'w', compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES
        ) as zf:
            zf.setpassword(str(current_user.fnum).strip().encode('utf-8'))
            zf.setencryption(pyzipper.WZ_AES, nbits=256)
            zf.writestr(inner_audit_xlsx, excel_stream.getvalue())

        zip_stream.seek(0)
        return StreamingResponse(
            zip_stream,
            media_type="application/zip",
            headers={
                'Content-Disposition': f'attachment; filename="{zip_audit_name}"',
                'Access-Control-Expose-Headers': 'Content-Disposition'
            }
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to export audit logs: {str(e)}")


@app.get("/api/v1/requests")
def get_global_hr_requests_fallback(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    from routers.admin_users import get_admin_transfer_requests
    return get_admin_transfer_requests(db=db, logs_db=logs_db, current_user=current_user)


class HeartbeatPayload(BaseModel):
    fnum: Optional[str] = None
    user_active: Optional[bool] = None  # None/True = active user (renew token), False = idle tab (do not renew)


@app.get("/api/v1/users/heartbeat")
@app.get("/api/v1/users/heartbeat/")
@app.post("/api/v1/users/heartbeat")
@app.post("/api/v1/users/heartbeat/")
def heartbeat(
    request: Request,
    payload: Optional[HeartbeatPayload] = None,
    db: Session = Depends(database.get_db)
):
    token = None
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
    if not token:
        token = request.cookies.get("access_token") or request.cookies.get("kmp_authToken")

    user = None
    jwt_data = {}
    if token:
        try:
            jwt_data = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
            token_fnum = jwt_data.get("sub")
            if token_fnum:
                user = db.query(models.Users).filter(
                    func.trim(func.upper(models.Users.fnum)) == str(token_fnum).strip().upper()
                ).first()
        except JWTError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session token expired or invalid. Please sign in again."
            )

    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session credentials")

    user_role = (user.role or "").strip().upper()
    user_status = (getattr(user, "status", "") or "").strip().upper()
    if not user.is_approved or user_role == "REVOKED" or user_status == "BLOCKED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account access has been blocked or revoked by Command."
        )

    is_user_active = True if (payload is None or payload.user_active is None) else bool(payload.user_active)

    try:
        eat_tz = pytz.timezone('Africa/Nairobi')
        now_eat = datetime.now(eat_tz).replace(tzinfo=None)

        co_jti = jwt_data.get("co_jti")
        if co_jti and hasattr(models, "ChargeOfficeDeskSession"):
            desk_sess = (
                db.query(models.ChargeOfficeDeskSession)
                .filter(models.ChargeOfficeDeskSession.jti == co_jti)
                .first()
            )
            if not desk_sess or not desk_sess.active or (desk_sess.shift_expires_at and now_eat >= desk_sess.shift_expires_at):
                if desk_sess and desk_sess.active and desk_sess.shift_expires_at and now_eat >= desk_sess.shift_expires_at:
                    desk_sess.active = False
                    desk_sess.ended_at = now_eat
                    desk_sess.ended_reason = "12_HOUR_SHIFT_COMPLETED"
                    db.commit()
                if desk_sess and desk_sess.ended_reason == "SESSION_INACTIVITY_TIMEOUT" and desk_sess.shift_expires_at and now_eat < desk_sess.shift_expires_at:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Session timed out due to inactivity. Sign in and use Regain Access OTP to reclaim your locked desk.",
                    )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Charge Office shift ended or handed over. Please sign in again.",
                )
            if is_user_active:
                desk_sess.last_seen_at = now_eat


        user.last_active_at = now_eat
        db.commit()

        if not is_user_active:
            return {"status": "idle", "user": user.fnum}

        token_claims = {"sub": str(user.fnum).strip().upper()}
        for claim_key in ("co_jti", "co_desk", "desk_number", "account_type"):
            if jwt_data.get(claim_key) is not None:
                token_claims[claim_key] = jwt_data[claim_key]

        new_token = security.create_access_token(
            data=token_claims,
            expires_delta=timedelta(hours=12) if co_jti else None,
        )
        return {"status": "alive", "user": user.fnum, "new_token": new_token}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/users/online")
def get_online_users(
    db: Session = Depends(database.get_db),
    current_user: models.Users = Depends(get_current_user)
):
    eat_tz = pytz.timezone('Africa/Nairobi')
    now_eat = datetime.now(eat_tz).replace(tzinfo=None)
    threshold = now_eat - timedelta(minutes=2)

    active_users = db.query(models.Users).filter(
        models.Users.is_approved == True,
        models.Users.last_active_at >= threshold
    ).all()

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
            "profile_photo_path": u.profile_photo_path,
            "permissions": u.permissions
        } for u in active_users
    ]


# ====================================================================
# 6. FULLY DYNAMIC INTELLIGENCE & EVENT-DRIVEN SCHEDULER
# ====================================================================
eat_tz = pytz.timezone('Africa/Nairobi')
scheduler = BackgroundScheduler(timezone=eat_tz)

# --- 1. MONDAY TACTICAL BRIEFING ---
def trigger_scheduled_briefing():
    print("⏰ Executing 06:00 AM Weekly Tactical Briefing...")
    try:
        run_weekly_tactical_briefing_job(conf=conf, manual_dispatcher=None, brief_type="ALL")
        print("✅ Weekly Tactical Briefing Dispatched.")
    except Exception as e:
        print(f"🚨 Scheduled Tactical Briefing Failed: {e}")

scheduler.add_job(
    trigger_scheduled_briefing,
    CronTrigger(day_of_week='mon', hour=6, minute=0, timezone=eat_tz),
    id='monday_tactical_briefing',
    replace_existing=True,
    misfire_grace_time=3600
)

# ==========================================
# 🟢 SINGLE-QUERY DUAL-SHEET MASTER DOWNLOAD (MEMORY-SAFE STREAMING)
# ==========================================
@app.get("/api/v1/export-master")
@app.get("/api/v1/export-master-database")
@app.get("/api/v1/database/export")
def export_master_database(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(require_export_privilege)
):
    import tempfile
    from routers.nominal_roll import hierarchical_sort_key, is_invalid_roster_entry
    from services.charge_office_handover import (
        _format_entered_by_particulars,
        build_charge_office_ledger_bytes,
    )

    xlsx_path = None
    zip_path = None

    def cleanup_file(path: str):
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    # Explicit UI-aligned column order (only keys present in the model are included)
    NOMINAL_COL_ORDER = [
        "sn", "f_num", "fnum", "rank", "name", "sex", "position", "contact", "email",
        "ipps", "nin", "tin", "dob", "doe", "do_post", "dopost", "do_pro", "dopro",
        "educ_level", "educlevel", "home_dist", "homedist", "tribe",
        "bank_branch", "bankbranch", "acc_no", "accno",
        "section", "dir", "station", "district", "region", "status",
        "archive_reason", "archive_date", "last_updated_by"
    ]

    CRIME_COL_ORDER = [
        "sn", "sd_ref", "date", "time", "region", "station", "category", "offence",
        "narrative", "suspects", "status", "court_hearing_date",
        "complainant_name", "client_phone", "client_email",
        "initial_notification_text", "last_updated_by"
    ]

    # Internal technical & sensitive OTP columns excluded from all sheets
    ALWAYS_DROP_COLS = {
        "id", "profile_photo_path", "fingerprints", "created_at", "updated_at",
        "otp_code", "otp_expires_at",
    }

    def build_ordered_headers(available_keys: list[str], preferred_order: Optional[list[str]] = None) -> list[str]:
        avail_lower_map = {k.lower(): k for k in available_keys}
        ordered = []
        seen = set()

        # 1. Always start with SN
        if "sn" in avail_lower_map:
            ordered.append(avail_lower_map["sn"])
            seen.add("sn")
        else:
            ordered.append("sn")
            seen.add("sn")

        # 2. Add preferred columns in exact UI order (saving last_updated_by for the very end)
        if preferred_order:
            for col in preferred_order:
                cl = col.lower()
                if cl in ("sn", "last_updated_by") or cl in seen or cl in ALWAYS_DROP_COLS:
                    continue
                if cl in avail_lower_map:
                    ordered.append(avail_lower_map[cl])
                    seen.add(cl)

        # 3. Append any remaining non-internal columns before last_updated_by
        for k in available_keys:
            kl = k.lower()
            if kl not in seen and kl != "last_updated_by" and kl not in ALWAYS_DROP_COLS:
                ordered.append(k)
                seen.add(kl)

        # 4. Always place last_updated_by as the final column (if present in model)
        if "last_updated_by" in avail_lower_map:
            ordered.append(avail_lower_map["last_updated_by"])

        return ordered

    def format_cell_val(val):
        if val is None:
            return ""
        s = clean_html_for_export(str(val))
        return "" if s.lower() in ("none", "nan", "nat") else s

    try:
        log_independent_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action="MASTER_DATABASE_EXPORT",
            module="EXCEL_EXPORTS",
            details=f"Officer {current_user.name} ({current_user.fnum}) downloaded the fully encrypted multi-sheet master database."
        )

        # write_only=True streams rows directly to XML without holding cell objects in RAM
        wb = openpyxl.Workbook(write_only=True)

        eat_time = datetime.now(pytz.timezone("Africa/Nairobi")).replace(tzinfo=None)
        export_user_meta = {
            "system": "KMP Centralised Security Data Management System (UPF)",
            "export_type": "MASTER_DATABASE_EXPORT",
            "exported_at_eat": eat_time.strftime("%Y-%m-%d %H:%M:%S"),
            "exported_by_fnum": str(current_user.fnum or "").strip().upper(),
            "exported_by_rank": str(getattr(current_user, "rank", "") or "").strip().upper(),
            "exported_by_name": str(getattr(current_user, "name", "") or "").strip().upper(),
            "exported_by_role": str(getattr(current_user, "role", "") or "").strip().upper(),
            "exported_by_position": str(getattr(current_user, "position", "") or "").strip().upper(),
            "exported_by_station": str(getattr(current_user, "station", "") or "").strip().upper(),
            "exported_by_region": str(getattr(current_user, "region", "") or "").strip().upper(),
            "encryption": "AES-256 ZIP (Password: Exporting Officer Force Number)",
        }
        officer_sig = (
            f"{export_user_meta['exported_by_fnum']} "
            f"{export_user_meta['exported_by_rank']} "
            f"{export_user_meta['exported_by_name']}"
        ).strip()

        wb.properties.creator = officer_sig
        wb.properties.lastModifiedBy = (
            f"KMP-CSDMS [{export_user_meta['exported_by_station']} | {export_user_meta['exported_by_region']}]"
        )
        wb.properties.title = "KMP Master Security Database Export"
        wb.properties.subject = (
            f"Exported by {officer_sig} ({export_user_meta['exported_by_role']} - "
            f"{export_user_meta['exported_by_position']}) | "
            f"{export_user_meta['exported_by_station']}, {export_user_meta['exported_by_region']} | "
            f"{export_user_meta['exported_at_eat']} EAT"
        )
        wb.properties.category = "RESTRICTED LAW ENFORCEMENT RECORD"
        wb.properties.keywords = (
            f"KMP-CSDMS, UPF, {export_user_meta['exported_by_fnum']}, "
            f"{export_user_meta['exported_by_station']}, {export_user_meta['exported_by_region']}"
        )
        wb.properties.identifier = f"{export_user_meta['exported_by_fnum']}|{export_user_meta['exported_at_eat']}"
        wb.properties.description = json.dumps(export_user_meta, ensure_ascii=False)

        header_fill = PatternFill(start_color="002060", end_color="002060", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        header_align = Alignment(horizontal="center", vertical="center")

        def make_header_cells(ws, cols):
            cells = []
            for h in cols:
                cell = openpyxl.cell.WriteOnlyCell(ws, value=h.upper())
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = header_align
                cells.append(cell)
            return cells

        def create_sheets(
            full_title,
            *model_names,
            print_title=None,
            print_exclude_cols=None,
            preferred_cols=None,
            is_nominal_roll=False,
            unlimited=False
        ):
            ModelClass = get_model_safe(*model_names)
            if not ModelClass:
                return

            ws_print = wb.create_sheet(title=print_title) if print_title else None
            ws_full = wb.create_sheet(title=full_title)

            query = apply_opsec_scope(current_user, db.query(ModelClass), ModelClass)

            # Nominal Roll & Archives: filter invalid/corrupt rows & sort with exact UI hierarchy
            if is_nominal_roll:
                raw_records = [r for r in query.all() if not is_invalid_roster_entry(r)]
                records_iter = sorted(raw_records, key=hierarchical_sort_key)
            else:
                if not unlimited and hasattr(ModelClass, 'id'):
                    query = query.order_by(ModelClass.id.desc()).limit(3000)
                records_iter = query.yield_per(500)

            # Always strip last_updated_by from every (Print) sheet
            exclude_set = {"last_updated_by", "created_at", "updated_at", "id"}
            exclude_set.update(c.lower() for c in (print_exclude_cols or []))

            full_headers = None
            print_headers = None
            row_seq = 0

            for record in records_iter:
                row_data = serialize_model_row(record)
                row_seq += 1

                if full_headers is None:
                    full_headers = build_ordered_headers(list(row_data.keys()), preferred_cols)
                    ws_full.append(make_header_cells(ws_full, full_headers))

                    if ws_print is not None:
                        print_headers = [h for h in full_headers if h.lower() not in exclude_set]
                        ws_print.append(make_header_cells(ws_print, print_headers))

                cleaned_row = {}
                for h in full_headers:
                    if h.lower() == "sn" and (is_nominal_roll or row_data.get(h) is None):
                        cleaned_row[h] = row_seq
                    else:
                        cleaned_row[h] = format_cell_val(row_data.get(h))

                if ws_print is not None:
                    ws_print.append([cleaned_row[h] for h in print_headers])

                ws_full.append([cleaned_row[h] for h in full_headers])

            if full_headers is None:
                empty_msg = ["No Records Found in Your Authorized Jurisdiction."]
                if ws_print is not None:
                    ws_print.append(empty_msg)
                ws_full.append(empty_msg)

            gc.collect()

        # Paired sheets (1 query -> 2 sheets)
        create_sheets(
            "Crime Registry", "Crime_Reports",
            print_title="Crime Registry (Print)",
            print_exclude_cols=["narrative", "daily_lock_up", "initial_notification_text"],
            preferred_cols=CRIME_COL_ORDER
        )

        create_sheets(
            "Documents & Reports", "General_Documents", "GeneralDocuments", "Documents",
            print_title="Documents & Reports (Print)",
            print_exclude_cols=["file_path"]
        )

        user_role = str(current_user.role).strip().upper() if current_user.role else ""
        if user_role == "SUPER_ADMIN":
            create_sheets(
                "AI Command", "AI_Logs", "AILogs", "AICommandLogs", "AI_Command_Logs",
                print_title="AI Command (Print)"
            )

        # Single sheets
        create_sheets("Success Stories", "Success_Stories", "SuccessStories")

        # Nominal Roll paired sheets (sorted by Region -> RPC/Dep RPC -> Rank -> Position -> F/No)
        create_sheets(
            "Nominal Roll", "Nominal_Roll", "NominalRoll",
            print_title="Nominal Roll (Print)",
            print_exclude_cols=["migration_flag", "reminder_sent_at"],
            preferred_cols=NOMINAL_COL_ORDER,
            is_nominal_roll=True,
            unlimited=True
        )

        create_sheets(
            "Archived Personnel",
            "NominalRollArchive", "Nominal_Roll_Archives", "NominalRollArchives", "Archived_Personnel",
            preferred_cols=NOMINAL_COL_ORDER,
            is_nominal_roll=True,
            unlimited=True
        )

        create_sheets("Impounded Exhibits", "Exhibits", "Impounded_Exhibits", "ImpoundedExhibits")

        # Charge Office Station Diary sheets (aligned to official SD export columns)
        COHandoverModel = get_model_safe(
            "ChargeOfficeShiftHandover", "ChargeOfficeHandovers", "ChargeOfficeHandover"
        )
        if COHandoverModel:
            ws_co_print = wb.create_sheet(title="Charge Office Handovers (Print)")
            ws_co_full = wb.create_sheet(title="Charge Office Handovers")

            co_print_cols = [
                "SN",
                "DATE",
                "TIME",
                "SD REF",
                "ACTION/NATURE OF REPORT",
                "ENTERED BY (DESK NUMBER & FULL PARTICULARS OF SD CONSTABLE)",
                "STATION",
                "REGION",
            ]
            co_full_cols = [
                "SN",
                "DATE",
                "TIME",
                "SD REF",
                "ACTION/NATURE OF REPORT",
                "ENTERED BY (DESK NUMBER & FULL PARTICULARS OF SD CONSTABLE)",
                "DETAILED FACTS / SD REMARKS",
                "STATION",
                "REGION",
            ]

            ws_co_print.append(make_header_cells(ws_co_print, co_print_cols))
            ws_co_full.append(make_header_cells(ws_co_full, co_full_cols))

            red_bold_font = Font(color="DC2626", bold=True)
            red_font = Font(color="DC2626")

            co_query = apply_opsec_scope(current_user, db.query(COHandoverModel), COHandoverModel)
            if hasattr(COHandoverModel, "id"):
                co_query = co_query.order_by(COHandoverModel.id.desc())

            co_seq = 0
            for rec in co_query.yield_per(500):
                co_seq += 1
                action_lbl = str(getattr(rec, "shift_label", "DUTY HANDOVER") or "DUTY HANDOVER").strip().upper()
                is_red = ("DUTY HANDOVER" in action_lbl) or ("EXHIBIT" in action_lbl)
                is_duty_ho = "DUTY HANDOVER" in action_lbl
                narrative = format_cell_val(getattr(rec, "handover_narrative", ""))
                if is_duty_ho:
                    narrative = narrative.upper()

                date_val = format_cell_val(getattr(rec, "date_recorded", ""))
                time_val = format_cell_val(getattr(rec, "time_recorded", ""))
                sd_ref_val = format_cell_val(getattr(rec, "sd_ref", ""))
                entered_by_val = _format_entered_by_particulars(rec)
                stn_val = format_cell_val(getattr(rec, "station", ""))
                reg_val = format_cell_val(getattr(rec, "region", ""))

                p_action_cell = openpyxl.cell.WriteOnlyCell(ws_co_print, value=action_lbl)
                if is_red:
                    p_action_cell.font = red_bold_font if is_duty_ho else red_font
                ws_co_print.append([
                    co_seq, date_val, time_val, sd_ref_val, p_action_cell,
                    entered_by_val, stn_val, reg_val
                ])

                f_action_cell = openpyxl.cell.WriteOnlyCell(ws_co_full, value=action_lbl)
                f_narr_cell = openpyxl.cell.WriteOnlyCell(ws_co_full, value=narrative)
                if is_red:
                    f_action_cell.font = red_bold_font if is_duty_ho else red_font
                    f_narr_cell.font = red_bold_font if is_duty_ho else red_font
                ws_co_full.append([
                    co_seq, date_val, time_val, sd_ref_val, f_action_cell,
                    entered_by_val, f_narr_cell, stn_val, reg_val
                ])

            if co_seq == 0:
                empty_msg = ["No Charge Office Entries Found in Your Authorized Jurisdiction."]
                ws_co_print.append(empty_msg)
                ws_co_full.append(empty_msg)

            gc.collect()

        create_sheets(
            "Charge Office Desks",
            "ChargeOfficeDeskSession", "ChargeOfficeDeskSessions",
            print_exclude_cols=["otp_code", "otp_expires_at", "oc_station_json", "duty_officer_json", "sd_constable_json", "additional_personnel_json"]
        )

        create_sheets(
            "Charge Office Shift States",
            "ChargeOfficeShiftState", "ChargeOfficeShiftStates",
            print_exclude_cols=["duty_officer_json", "sd_constable_json", "additional_personnel_json", "desk_officers_json"]
        )

        # Prisoner Property APP sheets (aligned to PrisonerPropertyAPP model columns)
        PrisonerPropModel = get_model_safe("PrisonerPropertyAPP", "Prisoner_Property_APP", "PrisonerProperty")
        if PrisonerPropModel:
            ws_pp_print = wb.create_sheet(title="Prisoner Property (Print)")
            ws_pp_full = wb.create_sheet(title="Prisoner Property APP")

            pp_print_cols = [
                "SN",
                "SD REF",
                "SUSPECT NAME",
                "SEX",
                "AGE",
                "RESIDENCE",
                "NATIONALITY",
                "PROPERTY TAGS",
                "RELEASE STATUS",
                "STATION",
                "REGION",
                "CREATED AT",
            ]
            pp_full_cols = [
                "SN",
                "SD REF",
                "REPORT ID",
                "SUSPECT ID",
                "SUSPECT NAME",
                "SEX",
                "AGE",
                "RESIDENCE",
                "NATIONALITY",
                "PROPERTY TAGS",
                "PROPERTY DETAILS",
                "SUSPECT SIGN",
                "OFFICER SIGN",
                "RELEASE SIGN",
                "RELEASE STATUS",
                "ENTERED BY",
                "STATION",
                "REGION",
                "CREATED AT",
            ]

            ws_pp_print.append(make_header_cells(ws_pp_print, pp_print_cols))
            ws_pp_full.append(make_header_cells(ws_pp_full, pp_full_cols))

            pp_query = apply_opsec_scope(current_user, db.query(PrisonerPropModel), PrisonerPropModel)
            if hasattr(PrisonerPropModel, "id"):
                pp_query = pp_query.order_by(PrisonerPropModel.id.desc())

            pp_seq = 0
            for rec in pp_query.yield_per(500):
                pp_seq += 1
                raw_tags = getattr(rec, "property_tags", "")
                if isinstance(raw_tags, (list, tuple)):
                    tags_str = ", ".join(str(t).strip().upper() for t in raw_tags if str(t).strip())
                else:
                    tags_txt = str(raw_tags or "").strip()
                    if tags_txt.startswith("["):
                        try:
                            parsed_tags = json.loads(tags_txt)
                            tags_str = (
                                ", ".join(str(t).strip().upper() for t in parsed_tags if str(t).strip())
                                if isinstance(parsed_tags, list)
                                else format_cell_val(tags_txt)
                            )
                        except Exception:
                            tags_str = format_cell_val(tags_txt)
                    else:
                        tags_str = format_cell_val(tags_txt)

                sd_ref_val = format_cell_val(getattr(rec, "sd_ref", ""))
                report_id_val = format_cell_val(getattr(rec, "report_id", ""))
                suspect_id_val = format_cell_val(getattr(rec, "suspect_id", ""))
                suspect_name_val = format_cell_val(getattr(rec, "suspect_name", ""))
                sex_val = format_cell_val(getattr(rec, "sex", ""))
                age_val = format_cell_val(getattr(rec, "age", ""))
                residence_val = format_cell_val(getattr(rec, "residence", ""))
                nationality_val = format_cell_val(getattr(rec, "nationality", ""))
                details_val = format_cell_val(getattr(rec, "property_details", ""))
                suspect_sign_val = format_cell_val(getattr(rec, "suspect_sign", ""))
                officer_sign_val = format_cell_val(getattr(rec, "officer_sign", ""))
                release_sign_val = format_cell_val(getattr(rec, "release_sign", ""))
                release_status_val = format_cell_val(getattr(rec, "release_status", ""))
                entered_by_val = format_cell_val(getattr(rec, "entered_by", ""))
                stn_val = format_cell_val(getattr(rec, "station", ""))
                reg_val = format_cell_val(getattr(rec, "region", ""))
                created_at_val = format_cell_val(getattr(rec, "created_at", ""))

                ws_pp_print.append([
                    pp_seq, sd_ref_val, suspect_name_val, sex_val, age_val,
                    residence_val, nationality_val, tags_str, release_status_val,
                    stn_val, reg_val, created_at_val,
                ])

                ws_pp_full.append([
                    pp_seq, sd_ref_val, report_id_val, suspect_id_val, suspect_name_val,
                    sex_val, age_val, residence_val, nationality_val, tags_str,
                    details_val, suspect_sign_val, officer_sign_val, release_sign_val,
                    release_status_val, entered_by_val, stn_val, reg_val, created_at_val,
                ])

            if pp_seq == 0:
                empty_msg = ["No Prisoner Property Records Found in Your Authorized Jurisdiction."]
                ws_pp_print.append(empty_msg)
                ws_pp_full.append(empty_msg)

            gc.collect()

        # Inter-Agency Interop sheet (ONLY for cleared Interop tiers, locked to REGION/DIVISION/STATION/KMP_ALL)
        InteropModel = get_model_safe("InteropCaseLink")
        if InteropModel:
            try:
                from services.interop_access import resolve_interop_access, apply_interop_scope
                interop_access = resolve_interop_access(current_user)
                ws_interop = wb.create_sheet(title="Inter-Agency Interop")
                interop_cols = [
                    "SN", "ORIGIN REF", "CURRENT REF", "REF TYPE", "REGION", "DIVISION", "STATION",
                    "OFFENCE CATEGORY", "STAGE", "CID CRB NO", "CID STATUS", "ASSIGNED IO",
                    "PROCAMIS ID", "ODPP DECISION", "ECCMIS NO", "COURT NAME", "NEXT HEARING",
                    "CUSTODY OUTCOME", "PRISON FACILITY", "PRISON STATUS", "NEXT PRODUCTION",
                    "DISPOSAL ORDER TYPE", "DISPOSAL ORDER REF", "DISPOSAL STATUS",
                    "DISPOSAL PROOF REF", "DISPOSAL EXECUTED BY", "DISPOSAL EXECUTED AT",
                ]
                ws_interop.append(make_header_cells(ws_interop, interop_cols))

                iq = apply_interop_scope(db, current_user, interop_access, db.query(InteropModel), InteropModel)
                iq = iq.order_by(InteropModel.updated_at.desc())
                i_seq = 0
                for link in iq.yield_per(500):
                    i_seq += 1
                    ws_interop.append([
                        i_seq,
                        format_cell_val(getattr(link, "origin_ref", None) or getattr(link, "kmp_sd_ref", "")),
                        format_cell_val(getattr(link, "current_ref", None) or getattr(link, "kmp_sd_ref", "")),
                        format_cell_val(getattr(link, "ref_type", "SD")),
                        format_cell_val(getattr(link, "region", "")),
                        format_cell_val(getattr(link, "division", "")),
                        format_cell_val(getattr(link, "station_name", "")),
                        format_cell_val(getattr(link, "offence_category", "")),
                        format_cell_val(getattr(link, "current_stage", "")),
                        format_cell_val(getattr(link, "cid_crb_no", "")),
                        format_cell_val(getattr(link, "cid_status", "")),
                        format_cell_val(getattr(link, "assigned_io_ref", "")),
                        format_cell_val(getattr(link, "procamis_case_id", "")),
                        format_cell_val(getattr(link, "odpp_decision", "")),
                        format_cell_val(getattr(link, "eccmis_file_no", "")),
                        format_cell_val(getattr(link, "court_name", "")),
                        format_cell_val(getattr(link, "next_hearing_date", "")),
                        format_cell_val(getattr(link, "custody_outcome", "")),
                        format_cell_val(getattr(link, "prison_facility", "")),
                        format_cell_val(getattr(link, "prison_custody_status", "")),
                        format_cell_val(getattr(link, "next_production_date", "")),
                        format_cell_val(getattr(link, "disposal_order_type", "")),
                        format_cell_val(getattr(link, "disposal_order_ref", "")),
                        format_cell_val(getattr(link, "exhibit_disposal_status", "NONE")),
                        format_cell_val(getattr(link, "disposal_proof_ref", "")),
                        format_cell_val(getattr(link, "disposal_executed_by", "")),
                        format_cell_val(getattr(link, "disposal_executed_at", "")),
                    ])
                if i_seq == 0:
                    ws_interop.append(["No Inter-Agency Interop Records Found in Your Authorized Jurisdiction."])
                gc.collect()
            except HTTPException:
                pass


        from services.export_forensics import seal_and_lock_xlsx, _get_write_lock_password

        export_name = "KMP_Master_Database_Export"

        # Lock workbook structure so sheets cannot be added, hidden, or deleted in Excel
        wb.security.workbookPassword = _get_write_lock_password()
        wb.security.lockStructure = True

        # Stream workbook to temp disk file instead of RAM
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp_xlsx:
            xlsx_path = tmp_xlsx.name
        wb.save(xlsx_path)
        del wb
        gc.collect()

        # Stamp tamper-evident File Info metadata + Excel Read-Only Write-Reservation Lock
        export_id, content_sha256, seal_hmac = seal_and_lock_xlsx(
            xlsx_path=xlsx_path,
            export_name=export_name,
            export_user_meta=export_user_meta,
        )

        # Log cryptographic seal in NeonDB Activity Logs for verification
        log_independent_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action="EXPORT_SEALED",
            module="EXCEL_EXPORTS",
            details=(
                f"Export={export_name} | ExportID={export_id} | "
                f"Downloader={export_user_meta['exported_by_fnum']} {export_user_meta['exported_by_rank']} "
                f"{export_user_meta['exported_by_name']} ({export_user_meta['exported_by_station']}) | "
                f"ContentSHA256={content_sha256[:16]} | SealHMAC={seal_hmac[:16]}"
            ),
        )

        stamp = eat_time.strftime("%Y%m%d_%H%M")
        inner_xlsx_name = f"{export_name}_{stamp}.xlsx"
        zip_filename = f"{export_name}_{stamp}.zip"

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp_zip:
            zip_path = tmp_zip.name

        with pyzipper.AESZipFile(
            zip_path, 'w', compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES
        ) as zf:
            zf.setpassword(str(current_user.fnum).strip().encode('utf-8'))
            zf.setencryption(pyzipper.WZ_AES, nbits=256)
            zf.write(xlsx_path, arcname=inner_xlsx_name)

            # Bundle standalone formatted Charge Office Station Diary (.xlsx) via shared service helper
            try:
                co_xlsx_bytes, co_xlsx_filename, _ = build_charge_office_ledger_bytes(
                    db=db,
                    current_user=current_user,
                    period="ALL",
                )
                zf.writestr(f"Charge_Office_Station_Diary/{co_xlsx_filename}", co_xlsx_bytes)
            except Exception as co_exc:
                print(f"⚠️ Master Export Charge Office standalone workbook warning: {co_exc}")

        # Remove raw .xlsx immediately; schedule .zip deletion after download completes
        cleanup_file(xlsx_path)
        xlsx_path = None
        gc.collect()

        background_tasks.add_task(cleanup_file, zip_path)
        return FileResponse(
            path=zip_path,
            media_type="application/zip",
            filename=zip_filename,
            headers={
                'Content-Disposition': f'attachment; filename="{zip_filename}"',
                'Access-Control-Expose-Headers': 'Content-Disposition'
            }
        )
    except Exception as e:
        cleanup_file(xlsx_path)
        cleanup_file(zip_path)
        raise HTTPException(status_code=500, detail=f"Failed to generate master export: {str(e)}")

MAX_FORENSIC_BYTES = 75 * 1024 * 1024  # 75 MB

@app.post("/api/v1/exports/verify-integrity")
async def verify_exported_workbook_integrity(
    file: UploadFile = File(...),
    archive_password: Optional[str] = Form(default=""),
    password: Optional[str] = Form(default=""),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):

    resolved_zip_password = (archive_password or password or "").strip()

    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="Please upload a valid document or ZIP archive.")

    raw_bytes = await file.read(MAX_FORENSIC_BYTES + 1)
    if len(raw_bytes) > MAX_FORENSIC_BYTES:
        raise HTTPException(
            status_code=413,
            detail="File exceeds the 75 MB forensic inspection limit.",
        )

    from services.export_forensics import verify_document_integrity

    report = verify_document_integrity(
        file_bytes=raw_bytes,
        filename=file.filename or "",
        declared_mime=file.content_type or "",
        zip_password=resolved_zip_password,
        db=db,
        logs_db=logs_db,
    )

    log_independent_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action="VERIFY_EXPORT_INTEGRITY",
        module="SECURITY_VAULT",
        details=(
            f"Verified '{file.filename}' -> Verdict={report.get('verdict')} | "
            f"Detected={report.get('detected_format')} | "
            f"Spoofed={report.get('spoofing_detected')} | "
            f"ExportID={report.get('export_id') or 'NONE'} | "
            f"MetadataEdited={report.get('metadata_edited')}"
        ),
    )
    return report

# ====================================================================
# 7. EXTERNAL CRON TRIGGERS (DISABLED ON ALWAYS-ON NATIONAL SERVERS)
# ====================================================================
ENABLE_CRON_ENDPOINTS = os.getenv("ENABLE_CRON_ENDPOINTS", "true").strip().lower() == "true"
CRON_SECRET = (os.getenv("CRON_SECRET_KEY") or "").strip()

def _verify_cron_access(request: Request, key: Optional[str]):
    if not ENABLE_CRON_ENDPOINTS:
        raise HTTPException(status_code=404, detail="External cron endpoints are disabled.")
    provided = (request.headers.get("X-Cron-Secret") or key or "").strip()
    if not CRON_SECRET or not provided or not hmac.compare_digest(provided, CRON_SECRET):
        raise HTTPException(status_code=403, detail="Unauthorized Cron Trigger")

@app.post("/api/v1/cron/trigger-compliance")
def external_trigger_compliance(
    request: Request,
    db: Session = Depends(get_db),
    key: Optional[str] = Query(None),
):
    _verify_cron_access(request, key)
    try:
        from routers.lockup_matrix import run_core_compliance_sweep
        result = run_core_compliance_sweep(db)
        return {"status": "success", "message": "Compliance sweep executed successfully.", "details": result}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Compliance sweep failed: {str(e)}")

@app.post("/api/v1/cron/trigger-briefing")
def external_trigger_briefing(
    request: Request,
    key: Optional[str] = Query(None),
):
    _verify_cron_access(request, key)
    try:
        run_weekly_tactical_briefing_job(conf=conf, manual_dispatcher=None, brief_type="ALL")
        return {"status": "success", "message": "Weekly tactical briefing generated and dispatched."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Briefing generation failed: {str(e)}")
