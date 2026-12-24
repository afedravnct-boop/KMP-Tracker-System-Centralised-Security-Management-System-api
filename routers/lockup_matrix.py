# routers/lockup_matrix.py
import json
import csv
import io
import re
import html  # NEW
import os
import tempfile
import zipfile
import pyzipper
import pandas as pd
import threading
import asyncio
from datetime import date, datetime, timedelta
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from fastapi.responses import StreamingResponse, FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, and_, text
from sqlalchemy.exc import IntegrityError

import pytz

from fastapi_mail import ConnectionConfig, FastMail, MessageSchema

from app import models, schemas
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1", tags=["Lockup Matrix & Operations"])

REGIONAL_HIERARCHY = {
    "KMP NORTH": ["KMP NORTH HEADQUARTERS", "KAWEMPE", "KAKIRI", "KASANGATI", "MATUGGA", "NANSANA", "OLD KAMPALA", "WAKISO", "WANDEGEYA"],
    "KMP EAST": ["KMP EAST HEADQUARTERS", "JINJA ROAD", "KIRA", "KIRA DIV", "KIRA ROAD", "MUKONO", "NAGGALAMA", "SEETA"],
    "KMP SOUTH": ["KMP SOUTH HEADQUARTERS", "NATEETE", "CPS KAMPALA", "PARLIAMENT", "ENTEBBE", "KABALAGALA", "KAJJANSI", "KASENYI", "KATWE", "KYENGERA", "NSANGI"],
    "KMP HEADQUARTERS": ["KMP HEADQUARTERS", "KMP CID", "KMP TRAFFIC", "KMP ICT", "KMP FLYING SQUAD", "KMP CRIME INTELLIGENCE"],
    "POLICE HEADQUARTERS": ["NAGURU", "OPERATIONS", "CRIME INTELLIGENCE", "CID", "LOGISTICS & ENGINEERING", "ICT", "CT", "FIRE & RESCUE"]
}

# Configure Mail for Compliance Alerts
conf = ConnectionConfig(
    MAIL_USERNAME=os.getenv("MAIL_USERNAME"),
    MAIL_PASSWORD=os.getenv("MAIL_PASSWORD"),
    MAIL_FROM=os.getenv("MAIL_FROM"),
    MAIL_PORT=465,                
    MAIL_SERVER="smtp.gmail.com",
    MAIL_STARTTLS=False,          
    MAIL_SSL_TLS=True              
)

async def send_compliance_email(email_to: List[str], subject: str, html_body: str):
    if not email_to or not conf.MAIL_USERNAME or not conf.MAIL_PASSWORD:
        return
    message = MessageSchema(
        subject=subject,
        recipients=email_to,
        body=html_body,
        subtype="html"
    )
    fm = FastMail(conf)
    try:
        await fm.send_message(message)
        print(f"✅ Compliance alert email successfully dispatched via SMTP to: {', '.join(email_to)}")
    except Exception as e:
        print(f"❌ Failed to dispatch compliance email via SMTP: {e}")

def get_officer_signature(user):
    if not user:
        return "UNKNOWN COMMANDER"
    co_sess = getattr(user, "_charge_office_session", None)
    if isinstance(co_sess, dict) and co_sess.get("officer_signature"):
        return str(co_sess["officer_signature"]).strip().upper()
    fnum = (user.fnum or "").strip()
    rank = (user.rank or "").strip()
    name = (user.name or "").strip()
    return f"{fnum} {rank} {name}".strip().upper()


def get_model_safe(*names):
    for name in names:
        if hasattr(models, name):
            return getattr(models, name)
    return None

def normalize_station_key(station_name: Optional[str]) -> str:
    raw = " ".join(str(station_name or "").strip().upper().split())
    if not raw:
        return ""
    if raw in ("HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS", "POLICE HEADQUARTERS"):
        return raw
    for suffix in (" CHARGE OFFICE", " POLICE STATION", " POL STN", " P/STN", " STATION"):
        if raw.endswith(suffix):
            raw = raw[:-len(suffix)].strip()
    if raw in ("KIRA", "KIRA DIV", "KIRA DIVISION"):
        return "KIRA DIV"
    return raw


# NEW: Plain-text sanitizer to strip HTML tags and decode entities
def _sanitize_plain_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = re.sub(r"<[^>]+>", " ", str(value))
    cleaned = html.unescape(cleaned)
    return " ".join(cleaned.split()).strip()


def _infer_station_from_co_fnum(fnum: Optional[str]) -> str:
    clean = str(fnum or "").strip().upper()
    if clean.startswith("CO-") or clean.startswith("CO_"):
        return normalize_station_key(clean[3:].replace("_", " "))
    return ""


def is_station_equivalent(stat_a: str, stat_b: str) -> bool:
    a = normalize_station_key(stat_a)
    b = normalize_station_key(stat_b)
    if not a or not b:
        return False
    if a == b:
        return True
    clean_a = a.replace(" HEADQUARTERS", "").replace(" HQ", "").strip()
    clean_b = b.replace(" HEADQUARTERS", "").replace(" HQ", "").strip()
    return clean_a == clean_b and len(clean_a) > 0


fn = lambda v: v.isoformat() if hasattr(v, 'isoformat') else v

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
    return d

def apply_opsec_scope(current_user, query, ModelClass):
    if not ModelClass or not current_user:
        return query.filter(text("1=0"))
    
    user_role = str(current_user.role or "").strip().upper()
    user_pos = str(current_user.position or "").strip().upper()
    user_reg = str(current_user.region or "").strip().upper()
    user_stn = str(current_user.station or "").strip().upper()
    
    # 🟢 Safe pre-initialization of clean_stn to prevent NameError crash
    clean_stn = user_stn.replace(' HEADQUARTERS', '').replace(' HQ', '')

    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}

    kmp_command_positions = [
        "KMP COMMANDER", "KMP COMD", "KMP COMDR", "COMMANDER KMP", "COMD KMP", "COMDR KMP",
        "DEPUTY KMP COMMANDER", "DEPUTY KMP COMD", "DEPUTY KMP COMDR",
        "KMP ADMIN", "KMP ADMIN OFFICER", "ADMIN. KMP",
        "KMP CID COMMANDER", "KMP CID COMD"
    ]

    is_absolute_global = (
        user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN"] or
        any(p in user_pos for p in kmp_command_positions) or
        perms.get("view_global_roster") is True or
        perms.get("global_observer") is True
    )

    is_kmp_sys_mgr = (
        user_role == "SYSTEM_MANAGER" and
        user_reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"] and
        "KMP" in user_pos
    )

    is_kmp_specialist = (
        user_role == "ASSISTANT_SYSTEM_MANAGER" and
        user_reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"] and
        "KMP" in user_pos
    )

    # UPDATED: RPCs / Regional Command only (DPCs / DIVISION_ADMIN stay scoped to their own division/station)
    is_regional_command = (
        (
            user_role in ["RPC", "DEPUTY_RPC", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER"] or
            "RPC" in user_pos
        ) and
        user_role != "DIVISION_ADMIN" and
        "DPC" not in user_pos and
        not is_kmp_sys_mgr and
        not is_kmp_specialist
    )

    if is_absolute_global or is_kmp_sys_mgr:
        return query
        
    elif is_kmp_specialist and hasattr(ModelClass, 'region'):
        return query.filter(
            or_(
                func.upper(ModelClass.region) == user_reg,
                func.upper(ModelClass.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
            )
        )
        
    elif is_regional_command:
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
            
            expanded_stns.add("HEADQUARTERS GENERAL TOTAL")
            expanded_stns.add("KMP HEADQUARTERS")
            
            conds.append(func.upper(ModelClass.station).in_(list(expanded_stns)))
            
        if conds:
            return query.filter(or_(*conds))
        return query.filter(func.upper(ModelClass.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]))
        
    elif hasattr(ModelClass, 'station') and hasattr(ModelClass, 'region'):
        return query.filter(
            or_(
                func.upper(ModelClass.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]),
                and_(
                    func.upper(ModelClass.region) == user_reg,
                    or_(
                        func.upper(ModelClass.station) == user_stn,
                        func.upper(ModelClass.station) == clean_stn,
                        func.upper(ModelClass.station) == f"{clean_stn} HEADQUARTERS"
                    )
                )
            )
        )
    elif hasattr(ModelClass, 'station'):
        return query.filter(
            or_(
                func.upper(ModelClass.station) == user_stn,
                func.upper(ModelClass.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
            )
        )
        
    return query.filter(text("1=0"))

# ==========================================================
# A. THE DUTY: CORE AUTONOMOUS COMPLIANCE ENGINE
# ==========================================================
_COMPLIANCE_SWEEP_LOCK = threading.Lock()


def run_core_compliance_sweep(db: Session):
    """
    Core engine that scans all expected stations, logs defaulters idempotently,
    and dispatches UI/SMTP alerts without colliding on concurrent triggers.
    """
    if not _COMPLIANCE_SWEEP_LOCK.acquire(blocking=False):
        return {
            "status": "skipped",
            "message": "Compliance sweep is already running in another thread.",
            "count": 0,
        }

    try:
        LockupModel = get_model_safe('Lockup_Matrix', 'LockupMatrix')
        TrackerModel = get_model_safe('Daily_Compliance_Tracker', 'DailyComplianceTracker')
        AdminCommsModel = get_model_safe('Admin_Communication', 'AdminCommunication', 'AdminCommunications')

        now_eat = datetime.now(pytz.timezone("Africa/Nairobi"))
        today_str = now_eat.date().isoformat()
        today_dmy = now_eat.strftime("%d/%m/%Y")

        submitted_logs = db.query(LockupModel.station).filter(
            LockupModel.date.in_([today_str, today_dmy])
        ).all()

        submitted_stations = {
            normalize_station_key(log[0])
            for log in submitted_logs
            if log and log[0]
        }

        # Pre-load stations already flagged today to avoid redundant queries/inserts
        already_flagged = {
            normalize_station_key(row[0])
            for row in db.query(TrackerModel.station)
            .filter(TrackerModel.date == today_str)
            .all()
            if row and row[0]
        }

        # Pre-load all approved non-revoked users (including Charge Office desks, Data Officers, OCs)
        approved_users = db.query(
            models.Users.fnum,
            models.Users.station,
            models.Users.email,
            models.Users.role,
        ).filter(
            models.Users.is_approved == True,
            or_(models.Users.role.is_(None), func.upper(models.Users.role) != "REVOKED"),
        ).all()

        defaulting_stations = []
        seen_expected = set()
        for region, stations in REGIONAL_HIERARCHY.items():
            if region in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"]:
                continue

            for stn in stations:
                stn_norm = normalize_station_key(stn)
                if not stn_norm or stn_norm in seen_expected:
                    continue
                seen_expected.add(stn_norm)
                if stn_norm not in submitted_stations:
                    defaulting_stations.append({"region": region, "station": stn_norm})

        if not defaulting_stations:
            return {"status": "success", "message": "100% System Compliance. No alerts dispatched.", "count": 0}

        newly_flagged_count = 0
        pending_emails = []

        for defaulter in defaulting_stations:
            stn_name = defaulter["station"]
            if stn_name in already_flagged:
                continue

            # Savepoint per station: if another process inserted simultaneously, skip cleanly instead of aborting
            try:
                with db.begin_nested():
                    new_default = TrackerModel(
                        date=today_str,
                        region=defaulter["region"],
                        station=stn_name,
                        status="DEFAULTED",
                    )
                    db.add(new_default)
                    db.flush()
            except IntegrityError:
                already_flagged.add(stn_name)
                continue

            already_flagged.add(stn_name)
            newly_flagged_count += 1

            # Collect Charge Office terminal + Data Officers + all authorized users for this station
            station_fnums = []
            defaulter_emails = []
            for u_fnum, u_stn, u_email, _u_role in approved_users:
                u_stn_norm = normalize_station_key(u_stn)
                co_stn_norm = _infer_station_from_co_fnum(u_fnum)
                if is_station_equivalent(u_stn_norm, stn_name) or (co_stn_norm and is_station_equivalent(co_stn_norm, stn_name)):
                    if u_fnum:
                        station_fnums.append(str(u_fnum).strip().upper())
                    if u_email and "@" in str(u_email):
                        defaulter_emails.append(str(u_email).strip())

            # Target both the station tag AND explicit station/Charge Office FNUMs
            targets_list = [f"STATION:{stn_name}"] + sorted(set(station_fnums))
            target_fnum_val = json.dumps(targets_list)

            alert_html = (
                f"<p><strong>COMMAND COMPLIANCE ALERT:</strong> Your station <strong>({stn_name})</strong> "
                f"has failed to submit the Daily Suspect Lock-up Matrix by the 1100Hrs deadline for {today_str}. "
                f"You have been officially recorded in the Headquarters Defaulters Ledger.</p>"
                f"<p>Please submit your census immediately (via either the Charge Office Desk or Station Data Officer) to clear the active violation.</p>"
            )

            alert = AdminCommsModel(
                msg_ref=f"WARN-{today_str.replace('-', '')}-{stn_name[:3]}",
                sender_fnum="SYSTEM_AUTO",
                sender_name="KMP COMPLIANCE ENGINE",
                target_audience="SPECIFIC_REGION",
                target_region=defaulter["region"],
                target_fnum=target_fnum_val,
                message_type="COMPLIANCE_ALERT",
                subject="🚨 URGENT: OVERDUE DAILY CENSUS SUBMISSION",
                message=alert_html,
                status="ACTIVE",
            )
            db.add(alert)

            unique_emails = sorted(set(defaulter_emails))
            if unique_emails:
                pending_emails.append((unique_emails, stn_name, alert_html))

        db.commit()


        # Dispatch emails only after DB commit succeeds
        for emails, stn, msg in pending_emails:
            def run_email_thread(target_emails, target_stn, target_msg):
                try:
                    asyncio.run(
                        send_compliance_email(
                            target_emails,
                            f"🚨 OVERDUE CENSUS WARNING: {target_stn}",
                            target_msg,
                        )
                    )
                except Exception as exc:
                    print(f"❌ Threaded compliance email failed for {target_stn}: {exc}")

            threading.Thread(
                target=run_email_thread,
                args=(emails, stn, msg),
                daemon=True,
            ).start()

        if newly_flagged_count == 0:
            return {
                "status": "success",
                "message": f"All {len(defaulting_stations)} defaulting stations were already logged and notified for {today_str}.",
                "count": 0,
            }

        return {
            "status": "success",
            "message": f"Compliance sweep completed. {newly_flagged_count} newly defaulting stations logged and notified ({len(defaulting_stations)} total overdue).",
            "count": newly_flagged_count,
        }

    except Exception as e:
        db.rollback()
        print(f"🚨 Compliance Sweep Failed: {str(e)}")
        raise
    finally:
        _COMPLIANCE_SWEEP_LOCK.release()


# ==========================================================
# B. THE MANUAL OVERRIDE ROUTE (For Dashboard Buttons)
# ==========================================================
@router.post("/compliance/trigger-1100hrs-sweep")
def execute_daily_compliance_sweep(background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Manual execution endpoint to trigger the compliance sweep on demand.
    """
    try:
        result = run_core_compliance_sweep(db)
        if result.get("count", 0) == 0:
            return {"status": "success", "message": result["message"]}

        return {
            "status": "success",
            "action": result["message"],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Compliance sweep aborted: {str(e)}")


# ==========================================================
# C. AUTONOMOUS CRON JOB (SCHEDULED CENTRALLY IN api_backend.py)
# ==========================================================
def automated_daily_compliance_job():
    """Callable entry point for the 1100Hrs compliance sweep (scheduled once in api_backend.py)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        print("🕒 Executing Autonomous 1100Hrs Compliance Sweep...")
        result = run_core_compliance_sweep(db)
        print(f"✅ Compliance Sweep Finished: {result['message']}")
    except Exception as e:
        print(f"❌ Automated Compliance Sweep Failed: {e}")
    finally:
        db.close()


# 🟢 Initialize the background duty scheduler
try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    
    # We initialize the scheduler only if it hasn't been instantiated elsewhere
    if 'scheduler' not in globals():
        scheduler = BackgroundScheduler()
        scheduler.start()
        
    # Runs the duty autonomously every day at 11:00 AM EAT
    scheduler.add_job(
        automated_daily_compliance_job, 
        CronTrigger(day_of_week='mon-sun', hour=11, minute=0, timezone='Africa/Nairobi')
    )
    print("✅ Autonomous 1100Hrs Compliance Sweep Duty initialized and active.")
except Exception as e:
    print(f"❌ Failed to initialize Autonomous Compliance Duty: {e}")

# ====================================================================
# 1. LOCKUP MATRIX ENDPOINTS
# ====================================================================
@router.post("/lockup-matrix")
def create_lockup_entry(
    data: dict, 
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        raw_station = data.get('station') or current_user.station or ''
        station_val = normalize_station_key(raw_station)
        raw_date = str(data.get('date') or date.today().isoformat()).strip()
        date_val = raw_date.split("T")[0].split(" ")[0]
        req_region = (data.get('region') or current_user.region or '').strip().upper()

        user_reg = str(current_user.region or "").strip().upper()
        user_role = str(current_user.role or "").strip().upper()
        user_pos = str(current_user.position or "").strip().upper()

        if user_reg == "POLICE HEADQUARTERS" and user_role not in ["SUPER_ADMIN", "ADMIN"]:
            if req_region == "KMP HEADQUARTERS" or station_val in REGIONAL_HIERARCHY.get("KMP HEADQUARTERS", []) + ["KMP HEADQUARTERS", "HEADQUARTERS GENERAL TOTAL"]:
                raise HTTPException(status_code=403, detail="Clearance Denied: Police Headquarters personnel cannot log records on behalf of KMP Headquarters.")

        if station_val in ["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]:
            valid_master_roles = ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "ADMIN"]
            valid_master_positions = [
                "KMP COMMANDER", "KMP COMD", "KMP COMDR", "COMMANDER KMP", "COMD KMP", "COMDR KMP", 
                "DEPUTY KMP COMMANDER", "DEPUTY KMP COMD", "DEPUTY KMP COMDR", "DEPUTY COMMANDER KMP", 
                "DEPUTY COMD KMP", "DEPUTY COMDR KMP", "KMP ADMIN OFFICER", "KMP ADMIN", "ADMIN. KMP", "ADMIN", "KMP CID COMMANDER", "KMP CID COMD"
            ]
            has_master_clearance = user_role in valid_master_roles or any(p in user_pos for p in valid_master_positions) or user_role in valid_master_positions
            
            if not has_master_clearance:
                raise HTTPException(status_code=403, detail="Clearance Denied: Only the Office of the Commander KMP can log the Master Lockup.")

        is_regional_command = (
            user_role in ["RPC", "DEPUTY_RPC", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "DIVISION_ADMIN"] and
            user_role not in ["SUPER_ADMIN", "ADMIN"]
        )
        
        now_eat = datetime.now(pytz.timezone("Africa/Nairobi"))
        if is_regional_command and station_val != str(current_user.station).strip().upper() and req_region != "KMP HEADQUARTERS":
            if now_eat.hour < 11:
                raise HTTPException(status_code=403, detail="Clearance Denied: Regional Commanders can only log on behalf of defaulting stations after the 1100Hrs compliance deadline.")
                
        # ==========================================================
        # 🟢 NEW: STRICT SEQUENTIAL COMPLIANCE LOCK
        # ==========================================================
        if station_val not in ["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]:
            try:
                # Safely parse the incoming date string
                current_log_date = datetime.strptime(date_val, "%Y-%m-%d").date() if isinstance(date_val, str) else date_val
                yesterday_date = current_log_date - timedelta(days=1)
                yesterday_str = yesterday_date.isoformat()
                
                # Verify if this station has ANY historical records (prevents locking out brand-new stations on day 1)
                has_history = db.query(models.LockupMatrix.sn).filter(
                    func.upper(models.LockupMatrix.station) == station_val,
                    func.date(models.LockupMatrix.date) < date_val
                ).first()
                
                if has_history:
                    # If they have history, they MUST have a log for the exact previous day
                    yesterday_log = db.query(models.LockupMatrix.sn).filter(
                        func.upper(models.LockupMatrix.station) == station_val,
                        func.date(models.LockupMatrix.date) == yesterday_str
                    ).first()
                    
                    if not yesterday_log:
                        raise HTTPException(
                            status_code=403, 
                            detail=f"COMPLIANCE LOCK: Access Denied. The lockup census for the previous day ({yesterday_str}) is missing. You must sequentially log the missing census for {yesterday_str} before the system will accept an entry for {date_val} (Enter zeroes if cells were empty)."
                        )
            except ValueError:
                pass # Ignore date parsing failure here; the database will catch invalid formats below
        # ==========================================================

        # Watertight cross-user duplicate check (catches Charge Office vs. Data Officer variants)
        same_day_rows = db.query(models.LockupMatrix).filter(
            func.date(models.LockupMatrix.date) == date_val
        ).all()
        for rec in same_day_rows:
            if is_station_equivalent(getattr(rec, "station", ""), station_val):
                submitter = getattr(rec, "last_updated_by", None) or "another station officer/desk"
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Duplicate Blocked: Daily Lock-up Census for {station_val} on {date_val} "
                        f"was already submitted by {submitter}. Do not repeat—edit the existing entry if a correction is needed."
                    ),
                )

        new_entry = models.LockupMatrix(
            sd_ref=data.get('sd_ref', f"POP-{station_val[:3]}-{int(datetime.now().timestamp())}"),
            region=req_region,
            station=station_val,
            date=date_val,
            time=data.get('time', datetime.now().strftime("%H%M") + "Hrs"),
            suspects=data.get('suspects', 0),
            male_count=data.get('male_count', 0),
            male_juvenile_count=data.get('male_juvenile_count', 0),
            female_count=data.get('female_count', 0),
            female_juvenile_count=data.get('female_juvenile_count', 0),
            detention_1day=data.get('detention_1day', 0),
            detention_2days=data.get('detention_2days', 0),
            detention_3days_over=data.get('detention_3days_over', 0),
            last_updated_by=data.get('last_updated_by', get_officer_signature(current_user))
        )

        db.add(new_entry)
        db.commit()
        db.refresh(new_entry)

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="REGISTER",
            module="LOCKUP_MATRIX",
            target_id=str(new_entry.sn),
            changes_summary=f"{current_user.fnum} {current_user.rank} {current_user.name} logged cell population for station [{new_entry.station}] on [{new_entry.date}] (Total Suspects: {new_entry.suspects})."
        )

        return serialize_model_row(new_entry)
    except HTTPException as he:
        db.rollback()
        raise he
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Blocked: Daily Lock-up Census for {station_val} on {date_val} already exists.",
        )
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to log cell population: {str(e)}")


@router.get("/lockup-matrix/master-history")
def get_master_lockup_history(
    period: str = Query("WEEK", description="Filter period: TODAY, WEEK, MONTH, YEAR, ALL"),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user)
):
    today = date.today()
    days_to_generate = 7

    if period == "TODAY":
        days_to_generate = 1
    elif period == "WEEK":
        days_to_generate = 7
    elif period == "MONTH":
        days_to_generate = 30
    elif period == "YEAR":
        days_to_generate = 365
    else: 
        days_to_generate = 365 
        
    start_date = today - timedelta(days=days_to_generate - 1)
    
    if period == "ALL":
        earliest_record = db.query(func.min(models.LockupMatrix.date)).filter(
            func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
        ).scalar()
        if earliest_record:
            try:
                earliest_date = datetime.strptime(earliest_record, "%Y-%m-%d").date() if isinstance(earliest_record, str) else earliest_record
                start_date = earliest_date
                days_to_generate = (today - start_date).days + 1
            except Exception:
                pass

    records = db.query(models.LockupMatrix).filter(
        func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]),
        func.date(models.LockupMatrix.date) >= start_date.isoformat(),
        func.date(models.LockupMatrix.date) <= today.isoformat()
    ).order_by(models.LockupMatrix.date.desc(), models.LockupMatrix.sn.desc()).all()
    
    entries_by_date = {}
    for r in records:
        d_str = r.date if isinstance(r.date, str) else r.date.isoformat()
        if d_str not in entries_by_date:
            entries_by_date[d_str] = r
            
    results = []
    for i in range(days_to_generate):
        current_date = (today - timedelta(days=i)).isoformat()
        entry = entries_by_date.get(current_date)
        
        if entry:
            row = serialize_model_row(entry)
            row["is_nil"] = False
            results.append(row)
        else:
            results.append({
                "is_nil": True,
                "date": current_date,
                "time": "-",
                "station": "HEADQUARTERS GENERAL TOTAL",
                "sn": "-",
                "suspects": "NIL",
                "male_count": "-",
                "male_juvenile_count": "-",
                "female_count": "-",
                "female_juvenile_count": "-",
                "detention_1day": "-",
                "detention_2days": "-",
                "detention_3days_over": "-",
                "last_updated_by": "-",
                "marginStr": "0",
                "variation": 0
            })
            
    return results

@router.get("/lockup-matrix/station-summary")
def get_station_lockup_summary(
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user)
):
    target_station = (station or current_user.station or "").strip().upper()
    clean_stn = target_station.replace(' HEADQUARTERS', '').replace(' HQ', '')
    today_str = date.today().isoformat()

    query = db.query(models.LockupMatrix)
    query = apply_opsec_scope(current_user, query, models.LockupMatrix)
    
    target_query = query.filter(
        or_(
            func.upper(models.LockupMatrix.station) == target_station,
            func.upper(models.LockupMatrix.station) == clean_stn,
            func.upper(models.LockupMatrix.station) == f"{clean_stn} HEADQUARTERS"
        )
    )

    latest_log = target_query.order_by(models.LockupMatrix.date.desc(), models.LockupMatrix.sn.desc()).first()
    todays_log = target_query.filter(func.date(models.LockupMatrix.date) == today_str).first()
    todays_total = todays_log.suspects if todays_log else None

    sum_query = db.query(func.sum(models.LockupMatrix.suspects)).filter(
        func.date(models.LockupMatrix.date) == today_str,
        ~func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
    )
    sum_query = apply_opsec_scope(current_user, sum_query, models.LockupMatrix)
    computed_sum = sum_query.scalar() or 0

    master_log = db.query(models.LockupMatrix.suspects).filter(
        func.date(models.LockupMatrix.date) == today_str,
        func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
    ).order_by(models.LockupMatrix.sn.desc()).first()
    master_total = master_log[0] if master_log else None

    return {
        "station": target_station,
        "todays_total": todays_total,
        "last_logged_date": latest_log.date if latest_log else "Never",
        "last_logged_time": latest_log.time if latest_log else "N/A",
        "last_logged_suspects": latest_log.suspects if latest_log else 0,
        "computed_sum_today": int(computed_sum),
        "master_total_today": int(master_total) if master_total is not None else None
    }

@router.get("/lockup-matrix")
def get_lockup_entries(
    search: Optional[str] = Query(None, description="Search term for station, region, or update signature"),
    todays_only: bool = Query(False, description="Filter strictly for current 24-hour cycle"),
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    query = db.query(models.LockupMatrix)
    query = apply_opsec_scope(current_user, query, models.LockupMatrix)

    user_role = str(current_user.role or "").strip().upper()
    user_pos = str(current_user.position or "").strip().upper()
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    kmp_command_positions = [
        "KMP COMMANDER", "KMP COMD", "KMP COMDR", "COMMANDER KMP", "COMD KMP", "COMDR KMP",
        "DEPUTY KMP COMMANDER", "DEPUTY KMP COMD", "DEPUTY KMP COMDR",
        "KMP ADMIN", "KMP ADMIN OFFICER", "ADMIN. KMP",
        "KMP CID COMMANDER", "KMP CID COMD"
    ]
    is_absolute_global = (
        user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN"] or
        any(p in user_pos for p in kmp_command_positions) or
        perms.get("view_global_roster") is True
    )

    is_regional_command = (
        (user_role in ["RPC", "DEPUTY_RPC", "REGIONAL_ADMIN"] or "RPC" in user_pos) and
        "DPC" not in user_pos
    )


    if not is_absolute_global and not is_regional_command:
        user_stn = str(current_user.station or "").strip().upper()
        clean_stn = user_stn.replace(' HEADQUARTERS', '').replace(' HQ', '')
        query = query.filter(
            or_(
                func.upper(models.LockupMatrix.station) == user_stn,
                func.upper(models.LockupMatrix.station) == clean_stn,
                func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
            )
        )
    else:
        if region and region.upper() not in ["ALL REGIONS", "ALL"]:
            query = query.filter(
                or_(
                    func.upper(models.LockupMatrix.region) == region.upper(),
                    func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
                )
            )
        if station and station.upper() not in ["ALL STATIONS", "ALL"]:
            clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
            query = query.filter(
                or_(
                    func.upper(models.LockupMatrix.station) == station.upper(),
                    func.upper(models.LockupMatrix.station) == clean_stn,
                    func.upper(models.LockupMatrix.station).in_(["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"])
                )
            )

    if todays_only:
        today_str = date.today().isoformat()
        query = query.filter(func.date(models.LockupMatrix.date) == today_str)

    if search:
        search_term = f"%{search.strip().upper()}%"
        query = query.filter(
            or_(
                func.upper(models.LockupMatrix.station).like(search_term),
                func.upper(models.LockupMatrix.region).like(search_term),
                func.upper(models.LockupMatrix.last_updated_by).like(search_term)
            )
        )

    entries = query.order_by(models.LockupMatrix.date.desc(), models.LockupMatrix.sn.desc()).all()
    return [serialize_model_row(r) for r in entries]

@router.put("/lockup-matrix/{sn}")
def update_lockup_entry(
    sn: int,
    data: dict,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    existing_entry = db.query(models.LockupMatrix).filter(models.LockupMatrix.sn == sn).first()
    if not existing_entry:
        raise HTTPException(status_code=404, detail="Lockup matrix entry not found.")
    
    user_role = (current_user.role or "").strip().upper()
    user_pos = (current_user.position or "").strip().upper()
    user_station = (current_user.station or "").strip().upper()
    user_reg = str(current_user.region or "").strip().upper()
    perms = current_user.permissions or {}
    # NEW: Safely parse string-serialized JSON permissions
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}

    valid_master_roles = ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "ADMIN"]
    valid_master_positions = [
        "KMP COMMANDER", "KMP COMD", "KMP COMDR", "COMMANDER KMP", "COMD KMP", "COMDR KMP", 
        "DEPUTY KMP COMMANDER", "DEPUTY KMP COMD", "DEPUTY KMP COMDR", "DEPUTY COMMANDER KMP", 
        "DEPUTY COMD KMP", "DEPUTY COMDR KMP", "KMP ADMIN OFFICER", "KMP ADMIN", "ADMIN. KMP", "ADMIN", "KMP CID COMMANDER", "KMP CID COMD"
    ]
    has_master_clearance = user_role in valid_master_roles or any(p in user_pos for p in valid_master_positions) or user_role in valid_master_positions

    entry_date = existing_entry.date
    if isinstance(entry_date, str):
        try:
            entry_date = datetime.strptime(entry_date, "%Y-%m-%d").date()
        except Exception:
            entry_date = None
            
    if entry_date:
        days_difference = (date.today() - entry_date).days
        if days_difference >= 1 and not has_master_clearance:
            raise HTTPException(status_code=403, detail="Clearance Denied: Cannot modify lockup records of the previous day without Command Level authorization.")
            
    entry_station = (data.get('station') or existing_entry.station or "").strip().upper()

    if user_reg == "POLICE HEADQUARTERS" and user_role not in ["SUPER_ADMIN", "ADMIN"]:
        if "KMP" in existing_entry.region.upper() or entry_station in REGIONAL_HIERARCHY.get("KMP HEADQUARTERS", []) + ["KMP HEADQUARTERS", "HEADQUARTERS GENERAL TOTAL"]:
            raise HTTPException(status_code=403, detail="Clearance Denied: Police Headquarters personnel are restricted from modifying KMP jurisdictional data.")

    if entry_station in ["HEADQUARTERS GENERAL TOTAL", "KMP HEADQUARTERS"]:
        if not has_master_clearance:
            raise HTTPException(status_code=403, detail="Clearance Denied: Only the Office of the Commander KMP can edit the Master Lockup.")
            
    else:
        is_global = (
            user_role in ["SUPER_ADMIN", "ADMIN", "RPC", "DEPUTY COMMANDER"] or
            perms.get("global_observer", False) is True or 
            perms.get("global_open", False) is True or
            user_reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"]
        )
        if not is_global and not is_station_equivalent(entry_station, user_station):
            raise HTTPException(status_code=403, detail="Clearance Denied: You can only update lockup records for your own station.")

    try:
        data.pop('sn', None)
        updated_by = data.pop('last_updated_by', f"{get_officer_signature(current_user)} [EDITED]")
        
        for key, value in data.items():
            if hasattr(existing_entry, key):
                setattr(existing_entry, key, value)

        existing_entry.last_updated_by = updated_by
        
        db.commit()
        db.refresh(existing_entry)

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="LOCKUP_MATRIX",
            target_id=str(sn),
            changes_summary=f"{current_user.fnum} {current_user.rank} {current_user.name} updated cell lockup record ID [{sn}] for station [{existing_entry.station}]."
        )

        return serialize_model_row(existing_entry)
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to update entry: {str(e)}")

@router.get("/suspect-register/by-reference")
def get_suspects_by_station_and_reference(
    station: str = Query(...),
    reference: str = Query(...),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Looks up pre-existing suspects at the SAME station whose reference matches
    the incoming Crime Incident Registry report reference.
    """
    target_stn = normalize_station_key(station)
    target_ref = _normalize_suspect_ref(reference)

    if not target_stn or not _has_valid_suspect_reference(target_ref):
        return []

    SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
    if not SuspectRegModel:
        return []

    query = db.query(SuspectRegModel)
    query = apply_opsec_scope(current_user, query, SuspectRegModel)

    seen_keys = set()
    matches = []

    for rec in query.all():
        rec_stn = normalize_station_key(getattr(rec, "station", ""))
        if not is_station_equivalent(rec_stn, target_stn):
            continue

        rec_ref = _normalize_suspect_ref(
            getattr(rec, "reference", None) or getattr(rec, "sd_ref", None) or ""
        )
        if rec_ref != target_ref:
            continue

        rec_name = _normalize_suspect_name(getattr(rec, "name", ""))
        if not rec_name:
            continue

        comp_key = f"{rec_stn}::{rec_ref}::{rec_name}"
        if comp_key in seen_keys:
            continue
        seen_keys.add(comp_key)

        row = serialize_model_row(rec)
        row["name"] = rec_name
        row["reference"] = rec_ref
        row["sd_ref"] = rec_ref
        row["station"] = rec_stn
        row["composite_key"] = comp_key
        # NEW: Ensure plain-text detention reason on lookup
        if "reason_for_detention" in row:
            row["reason_for_detention"] = _sanitize_plain_text(row.get("reason_for_detention")) or ""
        matches.append(row)

    return matches


# ====================================================================
# 2. REAL DAILY SUSPECT REGISTER
# ====================================================================
@router.get("/suspect-register")
def get_suspect_register(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
    records = []

    if SuspectRegModel:
        query = db.query(SuspectRegModel)
        query = apply_opsec_scope(current_user, query, SuspectRegModel)

        if region and region.upper() not in ["ALL REGIONS", "ALL"]:
            if hasattr(SuspectRegModel, 'region'):
                query = query.filter(func.upper(SuspectRegModel.region) == region.upper())

        if station and station.upper() not in ["ALL STATIONS", "ALL"]:
            if hasattr(SuspectRegModel, 'station'):
                clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
                query = query.filter(
                    or_(
                        func.upper(SuspectRegModel.station) == station.upper(),
                        func.upper(SuspectRegModel.station) == clean_stn,
                        func.upper(SuspectRegModel.station) == f"{clean_stn} HEADQUARTERS"
                    )
                )

        if status and status.upper() not in ["ALL"]:
            if hasattr(SuspectRegModel, 'status'):
                query = query.filter(func.upper(SuspectRegModel.status) == status.upper())

        pk_col = getattr(SuspectRegModel, 'id', getattr(SuspectRegModel, 'sn', None))
        records = query.order_by(pk_col.desc()).all() if pk_col is not None else query.all()

    seen_keys = set()
    merged_records = []

    # 1. Manual / book-station suspect entries (strictly require valid reference)
    for r in records:
        row_dict = serialize_model_row(r)
        row_stn = normalize_station_key(row_dict.get("station") or "")
        row_ref = _normalize_suspect_ref(row_dict.get("reference") or row_dict.get("sd_ref") or "")
        row_name = _normalize_suspect_name(row_dict.get("name") or "")

        if not _has_valid_suspect_reference(row_ref) or not row_name:
            continue

        comp_key = f"{row_stn}::{row_ref}::{row_name}"
        if comp_key in seen_keys:
            continue
        seen_keys.add(comp_key)

        row_dict["name"] = row_name
        row_dict["reference"] = row_ref
        row_dict["sd_ref"] = row_ref
        row_dict["station"] = row_stn
        row_dict["composite_key"] = comp_key
        # UPDATED: Strip any legacy HTML tags from reason_for_detention
        row_dict["reason_for_detention"] = _sanitize_plain_text(row_dict.get("reason_for_detention")) or ""
        row_dict.setdefault("source", "BOOK_MANUAL")
        merged_records.append(row_dict)

    # 2. Crime Incident Registry suspects (same station + valid reference, deduplicated)
    ReportModel = get_model_safe('CrimeReport', 'Crime_Report', 'IncidentReport', 'Incident_Report')
    if ReportModel:
        rep_query = db.query(ReportModel)
        rep_query = apply_opsec_scope(current_user, rep_query, ReportModel)

        for rep in rep_query.all():
            rep_stn = normalize_station_key(getattr(rep, "station", "") or "")
            rep_reg = str(getattr(rep, "region", "") or "").strip().upper()

            if region and region.upper() not in ["ALL REGIONS", "ALL"]:
                if rep_reg != region.strip().upper():
                    continue

            if station and station.upper() not in ["ALL STATIONS", "ALL"]:
                if not is_station_equivalent(rep_stn, station):
                    continue

            rep_status = str(getattr(rep, "status", "") or "").strip().upper()
            if status and status.upper() not in ["ALL"]:
                if rep_status != status.strip().upper():
                    continue

            rep_ref = _normalize_suspect_ref(getattr(rep, "sd_ref", None) or getattr(rep, "sdRef", None) or "")
            raw_suspects = (
                getattr(rep, "suspect_details", None)
                or getattr(rep, "suspectDetails", None)
                or []
            )
            if isinstance(raw_suspects, str):
                try:
                    raw_suspects = json.loads(raw_suspects)
                except Exception:
                    raw_suspects = []

            if not isinstance(raw_suspects, list):
                continue

            for s in raw_suspects:
                if not isinstance(s, dict):
                    continue
                s_ref = _normalize_suspect_ref(s.get("sd_ref") or s.get("sdRef") or rep_ref)
                s_name = _normalize_suspect_name(s.get("name") or s.get("suspect_name") or "")

                if not _has_valid_suspect_reference(s_ref) or not s_name:
                    continue

                comp_key = f"{rep_stn}::{s_ref}::{s_name}"
                if comp_key in seen_keys:
                    continue
                seen_keys.add(comp_key)

                s_status = str(s.get("status") or getattr(rep, "status", "") or "IN CUSTODY").strip().upper()
                if status and status.upper() not in ["ALL"] and s_status != status.strip().upper():
                    continue

                # NEW: Plain-text detention reason / offence fallback from CrimeReport
                raw_reason = (
                    s.get("reason_for_detention")
                    or getattr(rep, "offence", None)
                    or getattr(rep, "crime_type", None)
                    or getattr(rep, "summary", None)
                    or ""
                )

                merged_records.append({
                    "id": s.get("id") or f"cr-{getattr(rep, 'sn', getattr(rep, 'id', ''))}-{s_name}",
                    "name": s_name,
                    "sex": s.get("sex", "MALE"),
                    "age": s.get("age", ""),
                    "tribe": s.get("tribe", ""),
                    "nationality": s.get("nationality", ""),
                    "residence": s.get("residence", ""),
                    "contact": s.get("contact", ""),
                    "next_of_kin": s.get("next_of_kin", ""),
                    "reason_for_detention": _sanitize_plain_text(raw_reason) or "",
                    "mental_health_status": s.get("mental_health_status", "NORMAL"),
                    "reference": s_ref,
                    "sd_ref": s_ref,
                    "date_in": getattr(rep, "date", ""),
                    "status": s_status,
                    "station": rep_stn,
                    "region": rep_reg,
                    "entered_by": getattr(rep, "last_updated_by", "") or "CRIME_INCIDENT_REGISTRY",
                    "source": "CRIME_REGISTRY",
                    "composite_key": comp_key,
                    "app": s.get("app"),
                })

    if search:
        term = search.strip().upper()
        merged_records = [
            item for item in merged_records
            if term in str(item.get("name", "")).upper()
            or term in str(item.get("reference", "")).upper()
            or term in str(item.get("station", "")).upper()
            or term in str(item.get("reason_for_detention", "")).upper()
        ]

    return merged_records

INVALID_SUSPECT_REFS = {"", "N/A", "NA", "NONE", "NULL", "NIL", "PENDING", "PENDING SD REF"}


def _normalize_suspect_name(val: Optional[str]) -> str:
    return " ".join(str(val or "").strip().upper().split())


def _normalize_suspect_ref(val: Optional[str]) -> str:
    cleaned = re.sub(r":\s*", ": ", str(val or "").strip().upper())
    return " ".join(cleaned.split())


def _canonical_suspect_ref(val: Optional[str]) -> str:
    return " ".join(_normalize_suspect_ref(val).replace(":", "").split())


def _has_valid_suspect_reference(val: Optional[str]) -> bool:
    norm = _normalize_suspect_ref(val)
    if not norm or norm in INVALID_SUSPECT_REFS:
        return False
    # Accepts SD Ref, CRB, CRR, DEF, GEF, TAR, CID, OB, or book refs as long as a number is present
    return bool(re.search(r"\d", norm))

KMP_MATCH_REGIONS = {"KMP NORTH", "KMP EAST", "KMP SOUTH", "KMP HEADQUARTERS"}

# Offence gravity scale (higher = graver charge -> preferred station for custody consolidation)
OFFENCE_GRAVITY_RULES = [
    (100, ["MURDER", "HOMICIDE", "MANSLAUGHTER", "TERRORISM", "TREASON"]),
    (90, ["AGGRAVATED ROBBERY", "ARMED ROBBERY", "KIDNAP", "ABDUCTION", "AGGRAVATED DEFILEMENT", "RAPE"]),
    (80, ["DEFILEMENT", "FIREARM", "ILLEGAL GUN", "ARSON", "HUMAN TRAFFICKING", "ROBBERY"]),
    (65, ["BURGLARY", "HOUSE BREAKING", "MOTOR VEHICLE THEFT", "CATTLE THEFT", "DRUG", "NARCOTIC", "FRAUD", "FORGERY", "EMBEZZLEMENT"]),
    (50, ["ASSAULT", "GRIEVOUS HARM", "MALICIOUS DAMAGE", "THEFT", "STOLEN"]),
]


def _score_offence_gravity(offence_text: Optional[str]) -> int:
    txt = " ".join(str(offence_text or "").strip().upper().split())
    if not txt:
        return 10
    for score, keywords in OFFENCE_GRAVITY_RULES:
        if any(kw in txt for kw in keywords):
            return score
    return 30


def _name_tokens(val: Optional[str]) -> List[str]:
    clean = re.sub(r"[^A-Z0-9\s]", " ", _normalize_suspect_name(val))
    return sorted([t for t in clean.split() if len(t) >= 2])


def _digits_tail(val: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(val or ""))
    return digits[-9:] if len(digits) >= 9 else digits


def _parse_int_age(val) -> Optional[int]:
    digits = re.sub(r"\D", "", str(val or ""))
    return int(digits) if digits else None


@router.post("/suspect-register/match-identity")
def match_suspect_identity_kmp_wide(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Scans the ENTIRE KMP Suspect Register across all active/trackable statuses
    (IN CUSTODY, RELEASED ON BOND, ESCAPED, TRANSFERRED, TO COURT) to detect if
    a suspect being entered in Crime Registry is already known under another case/station.
    """
    in_name = _normalize_suspect_name(payload.get("name"))
    in_tokens = _name_tokens(in_name)
    if len(in_tokens) < 2:
        return {"matches": []}

    in_sex = _normalize_suspect_name(payload.get("sex"))
    in_age = _parse_int_age(payload.get("age"))
    in_tribe = _normalize_suspect_name(payload.get("tribe"))
    in_nat = _normalize_suspect_name(payload.get("nationality"))
    in_res = _normalize_suspect_name(payload.get("residence"))
    in_contact = _digits_tail(payload.get("contact"))
    in_nok = _normalize_suspect_name(payload.get("next_of_kin"))
    in_ref = _canonical_suspect_ref(payload.get("current_reference") or "")
    in_station = normalize_station_key(payload.get("current_station") or "")
    in_offence = _normalize_suspect_name(_sanitize_plain_text(payload.get("current_offence") or ""))
    in_gravity = _score_offence_gravity(in_offence)

    SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
    if not SuspectRegModel:
        return {"matches": []}

    # Intentionally KMP-wide (ignores single-station OPSEC lock so cross-division suspects are caught)
    all_rows = db.query(SuspectRegModel).order_by(
        getattr(SuspectRegModel, "id", getattr(SuspectRegModel, "sn")).desc()
    ).all()

    allowed_statuses = {"IN CUSTODY", "RELEASED ON BOND", "ESCAPED", "TRANSFERRED", "TO COURT"}
    status_priority = {
        "ESCAPED": 1,
        "IN CUSTODY": 2,
        "TRANSFERRED": 3,
        "RELEASED ON BOND": 4,
        "TO COURT": 5,
    }

    matches = []
    for rec in all_rows:
        rec_region = _normalize_suspect_name(getattr(rec, "region", ""))
        rec_station = normalize_station_key(getattr(rec, "station", ""))
        if rec_region and rec_region not in KMP_MATCH_REGIONS and "KMP" not in rec_region:
            continue

        rec_status = _normalize_suspect_name(getattr(rec, "status", "") or "IN CUSTODY")
        if rec_status == "DIED IN CUSTODY" or (rec_status and rec_status not in allowed_statuses):
            continue

        rec_ref = _normalize_suspect_ref(getattr(rec, "reference", None) or getattr(rec, "sd_ref", None) or "")
        if not _has_valid_suspect_reference(rec_ref):
            continue

        # Skip if this is already the exact same (station + reference) being entered
        if in_ref and _canonical_suspect_ref(rec_ref) == in_ref and is_station_equivalent(rec_station, in_station):
            continue

        rec_name = _normalize_suspect_name(getattr(rec, "name", ""))
        rec_tokens = _name_tokens(rec_name)
        if not rec_tokens:
            continue

        # Name match: exact token set match (handles "OPIO JOHN" vs "JOHN OPIO") or >=2 shared tokens
        exact_name_match = (rec_name == in_name) or (rec_tokens == in_tokens)
        shared_tokens = set(in_tokens).intersection(set(rec_tokens))
        if not exact_name_match and len(shared_tokens) < 2:
            continue

        matched_fields = ["FULL NAME"]
        score = 50 if exact_name_match else 35

        rec_sex = _normalize_suspect_name(getattr(rec, "sex", ""))
        if in_sex and rec_sex and in_sex[0] == rec_sex[0]:
            matched_fields.append("SEX")
            score += 5

        rec_age = _parse_int_age(getattr(rec, "age", None))
        if in_age is not None and rec_age is not None and abs(in_age - rec_age) <= 1:
            matched_fields.append("AGE")
            score += 12

        rec_tribe = _normalize_suspect_name(getattr(rec, "tribe", ""))
        if in_tribe and rec_tribe and (in_tribe == rec_tribe or in_tribe in rec_tribe or rec_tribe in in_tribe):
            matched_fields.append("TRIBE")
            score += 12

        rec_nat = _normalize_suspect_name(getattr(rec, "nationality", ""))
        if in_nat and rec_nat and in_nat == rec_nat:
            matched_fields.append("NATIONALITY")
            score += 5

        rec_res = _normalize_suspect_name(getattr(rec, "residence", ""))
        if in_res and rec_res and (in_res in rec_res or rec_res in in_res):
            matched_fields.append("RESIDENCE")
            score += 15

        rec_contact = _digits_tail(getattr(rec, "contact", ""))
        rec_nok = _normalize_suspect_name(getattr(rec, "next_of_kin", ""))
        rec_nok_digits = _digits_tail(rec_nok)
        if in_contact and len(in_contact) >= 9 and (in_contact == rec_contact or in_contact == rec_nok_digits):
            matched_fields.append("CONTACT / NEXT OF KIN")
            score += 25
        elif in_nok and rec_nok and (in_nok in rec_nok or rec_nok in in_nok):
            matched_fields.append("NEXT OF KIN")
            score += 18

        # Require Name + at least 2 corroborating fields (or Name + exact phone match)
        corroborating = [f for f in matched_fields if f not in ("FULL NAME", "SEX", "NATIONALITY")]
        if len(corroborating) < 1 and len(matched_fields) < 3:
            continue

        # UPDATED: Strip any HTML tags from existing offence before scoring
        existing_offence = _normalize_suspect_name(_sanitize_plain_text(getattr(rec, "reason_for_detention", "")))
        existing_gravity = _score_offence_gravity(existing_offence)

        if is_station_equivalent(rec_station, in_station):
            transfer_recommendation = f"SAME STATION ({rec_station}): Consolidate both case files under one custody record."
        elif in_gravity > existing_gravity:
            transfer_recommendation = (
                f"GRAVER CHARGE AT {in_station or 'NEW STATION'} ({in_offence or 'NEW CASE'}): "
                f"Recommend transferring suspect from {rec_station} to {in_station or 'NEW STATION'}."
            )
        elif existing_gravity > in_gravity:
            transfer_recommendation = (
                f"GRAVER CHARGE AT {rec_station} ({existing_offence or 'EARLIER CASE'}): "
                f"Keep/return suspect at {rec_station} and coordinate second file."
            )
        else:
            transfer_recommendation = (
                f"EQUAL GRAVITY ({rec_station} & {in_station or 'NEW STATION'}): "
                f"Coordinate with Regional/KMP CID for custody consolidation."
            )

        matches.append({
            "suspect_register_id": getattr(rec, "id", getattr(rec, "sn", None)),
            "name": rec_name,
            "sex": rec_sex,
            "age": rec_age,
            "tribe": rec_tribe,
            "nationality": rec_nat,
            "residence": rec_res,
            "contact": getattr(rec, "contact", "") or "",
            "next_of_kin": getattr(rec, "next_of_kin", "") or "",
            "reference": rec_ref,
            "reason_for_detention": existing_offence,
            "date_in": str(getattr(rec, "date_in", "") or ""),
            "date_out": str(getattr(rec, "date_out", "") or ""),
            "status": rec_status,
            "station": rec_station,
            "region": rec_region,
            "matched_fields": matched_fields,
            "match_score": min(score, 100),
            "existing_gravity": existing_gravity,
            "incoming_gravity": in_gravity,
            "transfer_recommendation": transfer_recommendation,
        })

    matches.sort(key=lambda m: (status_priority.get(m["status"], 9), -m["match_score"]))
    return {"matches": matches[:5]}


@router.post("/suspect-register")
def create_suspect_register_entry(
    data: dict,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
    if not SuspectRegModel:
        raise HTTPException(status_code=500, detail="Daily Suspect Register model not initialized in database.")

    try:
        data.pop('id', None)
        data.pop('sn', None)

        user_role = str(current_user.role or "").strip().upper()
        user_pos = str(current_user.position or "").strip().upper()
        kmp_cmd_positions = [
            "KMP COMMANDER", "KMP COMD", "KMP COMDR", "COMMANDER KMP", "COMD KMP", "COMDR KMP",
            "DEPUTY KMP COMMANDER", "DEPUTY KMP COMD", "DEPUTY KMP COMDR",
            "KMP ADMIN", "KMP ADMIN OFFICER", "ADMIN. KMP",
            "KMP CID COMMANDER", "KMP CID COMD"
        ]
        can_set_any_station = (
            user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "DEPUTY_RPC"] or
            any(p in user_pos for p in kmp_cmd_positions)
        )
        if not can_set_any_station:
            data["region"] = current_user.region
            data["station"] = current_user.station

        norm_stn = normalize_station_key(data.get("station") or current_user.station)
        data["station"] = norm_stn

        clean_name = _normalize_suspect_name(data.get("name"))
        clean_ref = _normalize_suspect_ref(data.get("reference") or data.get("sd_ref"))
        clean_date_in = str(data.get("date_in") or "").strip().split("T")[0]

        if not clean_name:
            raise HTTPException(
                status_code=400,
                detail="Rejected: Suspect name is mandatory before entering the register."
            )

        # Hard Reference Gate: reject any entry without a valid SD/book reference
        if not _has_valid_suspect_reference(clean_ref):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Rejected suspect '{clean_name}': A valid SD reference or book entry reference "
                    f"is mandatory. Entries without a reference are not permitted."
                ),
            )

        data["name"] = clean_name
        data["reference"] = clean_ref
        if hasattr(SuspectRegModel, "sd_ref"):
            data["sd_ref"] = clean_ref

        # NEW: Strip HTML tags and entities from reason_for_detention before saving
        if "reason_for_detention" in data:
            data["reason_for_detention"] = _sanitize_plain_text(data.get("reason_for_detention"))

        # Composite-key deduplication: station + reference + suspect_name
        incoming_composite = f"{norm_stn}::{clean_ref}::{clean_name}"

        dup_q = db.query(SuspectRegModel).filter(
            func.upper(func.trim(SuspectRegModel.name)) == clean_name
        )
        for rec in dup_q.all():
            rec_stn = normalize_station_key(getattr(rec, "station", ""))
            if not is_station_equivalent(rec_stn, norm_stn):
                continue

            rec_ref = _normalize_suspect_ref(
                getattr(rec, "reference", None) or getattr(rec, "sd_ref", None) or ""
            )
            rec_composite = f"{rec_stn}::{rec_ref}::{clean_name}"

            if rec_composite == incoming_composite:
                entered_by = getattr(rec, "entered_by", None) or "another station officer/desk"
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Duplicate Blocked: Suspect '{clean_name}' (Ref: {clean_ref}) at {norm_stn} "
                        f"was already registered by {entered_by}."
                    ),
                )

        data["entered_by"] = get_officer_signature(current_user)
        data["created_at"] = datetime.now().isoformat()

        if hasattr(SuspectRegModel, "sn"):
            max_sn = db.query(func.max(SuspectRegModel.sn)).scalar() or 0
            data["sn"] = int(max_sn) + 1

        valid_cols = [c.key for c in SuspectRegModel.__table__.columns]
        safe_data = {k: v for k, v in data.items() if k in valid_cols}

        new_record = SuspectRegModel(**safe_data)
        db.add(new_record)
        db.commit()
        db.refresh(new_record)

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="REGISTER",
            module="SUSPECT_REGISTER",
            target_id=str(getattr(new_record, 'id', getattr(new_record, 'sn', 1))),
            changes_summary=f"Registered detailed suspect {clean_name} (Ref: {clean_ref}) for station {norm_stn}."
        )
        return serialize_model_row(new_record)
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Duplicate Blocked: This suspect record already exists for your station.",
        )
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/suspect-register/{record_id}")
def update_suspect_register_entry(
    record_id: int,
    data: dict,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
    if not SuspectRegModel:
        raise HTTPException(status_code=500, detail="Model not initialized.")

    pk_col = getattr(SuspectRegModel, 'id', getattr(SuspectRegModel, 'sn', None))
    record = db.query(SuspectRegModel).filter(pk_col == record_id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Suspect record not found.")

    try:
        data.pop('id', None)
        data.pop('sn', None)
        
        user_role = str(current_user.role or "").strip().upper()
        user_pos = str(current_user.position or "").strip().upper()
        kmp_cmd_positions = [
            "KMP COMMANDER", "KMP COMD", "KMP COMDR", "COMMANDER KMP", "COMD KMP", "COMDR KMP",
            "DEPUTY KMP COMMANDER", "DEPUTY KMP COMD", "DEPUTY KMP COMDR",
            "KMP ADMIN", "KMP ADMIN OFFICER", "ADMIN. KMP",
            "KMP CID COMMANDER", "KMP CID COMD"
        ]
        can_set_any_station = (
            user_role in ["SUPER_ADMIN", "ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "DEPUTY_RPC"] or
            any(p in user_pos for p in kmp_cmd_positions)
        )
        if not can_set_any_station:
            data.pop("region", None)
            data.pop("station", None)

        # UPDATED: Keep reference and sd_ref synchronized on edit
        if "reference" in data and data.get("reference") is not None:
            clean_ref = _normalize_suspect_ref(data.get("reference"))
            data["reference"] = clean_ref
            if hasattr(record, "sd_ref"):
                data["sd_ref"] = clean_ref

        # Strip HTML tags and entities from reason_for_detention before saving
        if "reason_for_detention" in data:
            data["reason_for_detention"] = _sanitize_plain_text(data.get("reason_for_detention"))


        for key, value in data.items():
            if hasattr(record, key):
                setattr(record, key, value)

        if hasattr(record, 'last_updated_by'):
            record.last_updated_by = get_officer_signature(current_user)

        db.commit()
        db.refresh(record)

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="SUSPECT_REGISTER",
            target_id=str(record_id),
            changes_summary=f"Updated suspect register record ID {record_id}."
        )
        return serialize_model_row(record)
    except Exception as e:
        db.rollback()
        logs_db.rollback()
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/suspect-register/export")
def export_suspect_register_secure(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    SuspectRegModel = get_model_safe('Daily_Suspect_Register', 'DailySuspectRegister', 'suspect_register')
    if not SuspectRegModel:
        raise HTTPException(status_code=500, detail="Model not found")

    query = db.query(SuspectRegModel)
    query = apply_opsec_scope(current_user, query, SuspectRegModel)

    if region and region.upper() not in ["ALL REGIONS", "ALL"]:
        if hasattr(SuspectRegModel, 'region'):
            query = query.filter(func.upper(SuspectRegModel.region) == region.upper())
            
    if station and station.upper() not in ["ALL STATIONS", "ALL"]:
        if hasattr(SuspectRegModel, 'station'):
            clean_stn = station.upper().replace(' HEADQUARTERS', '').replace(' HQ', '')
            query = query.filter(
                or_(
                    func.upper(SuspectRegModel.station) == station.upper(),
                    func.upper(SuspectRegModel.station) == clean_stn,
                    func.upper(SuspectRegModel.station) == f"{clean_stn} HEADQUARTERS"
                )
            )

    pk_col = getattr(SuspectRegModel, 'id', getattr(SuspectRegModel, 'sn', None))
    records = query.order_by(pk_col.desc()).all() if pk_col is not None else query.all()

    data_rows = []
    for idx, r in enumerate(records, start=1):
        data_rows.append({
            "S/N": getattr(r, 'sn', None) or idx,
            "Name": getattr(r, 'name', ''),
            "Sex": getattr(r, 'sex', ''),
            "Age": getattr(r, 'age', ''),
            "Tribe": getattr(r, 'tribe', ''),
            "Nationality": getattr(r, 'nationality', ''),
            "Residence": getattr(r, 'residence', ''),
            "Contact": getattr(r, 'contact', ''),
            "Next of Kin": getattr(r, 'next_of_kin', ''),
            "Mental Health Status": getattr(r, 'mental_health_status', 'NORMAL') or 'NORMAL',
            "Reason for Detention": _sanitize_plain_text(getattr(r, 'reason_for_detention', '')) or '',
            "Reference": getattr(r, 'reference', '') or getattr(r, 'sd_ref', ''),
            "Date In": getattr(r, 'date_in', ''),
            "Date Out": getattr(r, 'date_out', ''),
            "Status": getattr(r, 'status', ''),
            "Region": getattr(r, 'region', ''),
            "Station": getattr(r, 'station', ''),
            "Entered By": getattr(r, 'entered_by', ''),
            "Last Updated By": getattr(r, 'last_updated_by', '') or ''
        })

    df = pd.DataFrame(data_rows) if data_rows else pd.DataFrame(columns=[
        "S/N", "Name", "Sex", "Age", "Tribe", "Nationality", "Residence", "Contact",
        "Next of Kin", "Mental Health Status", "Reason for Detention", "Reference",
        "Date In", "Date Out", "Status", "Region", "Station", "Entered By", "Last Updated By"
    ])

    excel_buffer = io.BytesIO()
    with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name="Print Copy", index=False)
        df.to_excel(writer, sheet_name="Full NeonDB Copy", index=False)
        
        workbook = writer.book
        workbook.properties.creator = f"{current_user.fnum} - {current_user.rank} {current_user.name}".strip()
        workbook.properties.lastModifiedBy = f"KMP-CSDMS Audit Engine (F/No: {current_user.fnum})"
        workbook.properties.title = "KMP Secure Suspect Register Export"
        workbook.properties.subject = f"Restricted Law Enforcement Extract for Region: {current_user.region}"
        workbook.properties.category = "RESTRICTED / LAW ENFORCEMENT"
        workbook.properties.description = f"Generated via KMP-CSDMS Centralised Security System. Cryptographic Trace ID: {current_user.fnum}"

        for sheet in workbook.worksheets:
            for col in sheet.columns:
                max_length = 0
                column = col[0].column_letter
                for cell in col:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = (max_length + 2)
                sheet.column_dimensions[column].width = min(adjusted_width, 50)

    excel_buffer.seek(0)

    officer_fnum = str(current_user.fnum).strip()
    fnum_clean = officer_fnum.replace('/', '_').upper()
    zip_password = officer_fnum.encode('utf-8')
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    zip_filename = f"SECURE_SUSPECT_REGISTER_{timestamp}.zip"
    excel_filename = f"{fnum_clean}_Suspect_Register_{timestamp}.xlsx"

    zip_buffer = io.BytesIO()
    with pyzipper.AESZipFile(zip_buffer, 'w', compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zf:
        zf.setpassword(zip_password)
        zf.writestr(excel_filename, excel_buffer.getvalue())

    zip_buffer.seek(0)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="EXPORT",
        module="SUSPECT_REGISTER",
        target_id="SECURE_ZIP_EXPORT",
        changes_summary=f"Officer {current_user.fnum} {current_user.rank} {current_user.name} securely exported AES-256 encrypted Suspect Register archive."
    )

    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={
            'Content-Disposition': f'attachment; filename="{zip_filename}"',
            'Access-Control-Expose-Headers': 'Content-Disposition'
        }
    )

# ==========================================
# 3. OPS STATISTICS
# ==========================================
@router.get("/stats")
def get_stats(
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    query = db.query(models.Operational_Statistics)
    query = apply_opsec_scope(current_user, query, models.Operational_Statistics)
        
    if search:
        term = f"%{search.strip().upper()}%"
        query = query.filter(
            or_(
                func.upper(models.Operational_Statistics.station).like(term),
                func.upper(models.Operational_Statistics.region).like(term),
                func.upper(models.Operational_Statistics.last_updated_by).like(term)
            )
        )
    records = query.order_by(models.Operational_Statistics.sn.desc()).all()
    return records

@router.post("/stats")
def create_stat(
    data: dict, 
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        data.pop('sn', None)
        data.pop('id', None)
        if str(current_user.role or "").strip().upper() not in ["SUPER_ADMIN", "RPC"]:
            data["region"] = current_user.region
            data["station"] = current_user.station

        valid_cols = [c.key for c in models.Operational_Statistics.__table__.columns]
        safe_data = {k: v for k, v in data.items() if k in valid_cols}

        new_record = models.Operational_Statistics(**safe_data)
        new_record.last_updated_by = get_officer_signature(current_user)
        db.add(new_record)
        db.commit()
        db.refresh(new_record)
        return {"status": "success"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/stats/{stat_id}")
def update_stat(
    stat_id: int, 
    data: dict, 
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        existing_stat = db.query(models.Operational_Statistics).filter(
            or_(models.Operational_Statistics.id == stat_id, models.Operational_Statistics.sn == stat_id)
        ).first()
        
        if not existing_stat:
            raise HTTPException(status_code=404, detail="Operational Statistics record not found.")

        data.pop('sn', None)
        data.pop('id', None)

        # UPDATED: Normalize role casing/whitespace consistently with create_stat
        if str(current_user.role or "").strip().upper() not in ["SUPER_ADMIN", "RPC"]:
            data.pop("region", None)
            data.pop("station", None)

        for key, value in data.items():
            if hasattr(existing_stat, key):
                setattr(existing_stat, key, value)

        existing_stat.last_updated_by = get_officer_signature(current_user)
        db.commit()
        db.refresh(existing_stat)
        
        return {"status": "success", "message": f"Statistics record {stat_id} updated successfully."}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
