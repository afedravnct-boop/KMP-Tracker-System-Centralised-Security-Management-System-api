# routers/admin_users.py
import re
import os
import asyncio
from urllib.parse import unquote
from typing import Optional, Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, status, Query, Body, BackgroundTasks
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy import func, or_, and_
from datetime import datetime, timedelta
import pytz
import json

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app import models, database
from app.database import get_db, get_logs_db
from auth import get_current_user  
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1/admin", tags=["Admin Users"])

from services.hybrid_mailer import build_smtp_config, send_email_async, send_email_background

conf = build_smtp_config()


async def send_email_notification(email_to: List[str], subject: str, html_body: str):
    await send_email_async(email_to, subject, html_body)


async def notify_admins_of_signup(user_data, db: Session):
    admins = db.query(models.Users.email).filter(
        models.Users.email.isnot(None),
        models.Users.is_approved == True,
        or_(
            models.Users.role.in_(['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN']),
            and_(
                func.upper(models.Users.region) == str(user_data.get('region', '')).strip().upper(),
                models.Users.role.in_(['REGIONAL_ADMIN', 'STATION_ADMIN', 'SYSTEM_MANAGER'])
            )
        )
    ).all()
    
    admin_emails = [a[0] for a in admins if a[0] and '@' in a[0]]
    if not admin_emails:
        return

    subject = f"🚨 NEW SIGNUP PENDING APPROVAL: {user_data.get('rank')} {user_data.get('name')} ({user_data.get('fnum')})"
    html_body = f"""
    <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #cbd5e1; border-radius: 8px;">
        <h2 style="color: #2563eb; margin-top: 0;">New Officer Registration Request</h2>
        <p>A new user has submitted a signup request requiring your review and command authorization:</p>
        <ul style="line-height: 1.6;">
            <li><strong>Force Number (F/No):</strong> {user_data.get('fnum')}</li>
            <li><strong>Rank & Name:</strong> {user_data.get('rank')} {user_data.get('name')}</li>
            <li><strong>Station / Region:</strong> {user_data.get('station')} / {user_data.get('region')}</li>
            <li><strong>Position:</strong> {user_data.get('position')}</li>
            <li><strong>Email:</strong> {user_data.get('email')}</li>
        </ul>
        <p>Please log in to the <strong>KMP Centralised Security Data Management System</strong> under <em>Access & Command Approvals</em> to approve or reject this request.</p>
    </div>
    """
    await send_email_notification(admin_emails, subject, html_body)


async def notify_user_approval_status(user_email, user_name, is_approved: bool, reason: str = ""):
    if not user_email or '@' not in user_email:
        return
    
    if is_approved:
        subject = "✅ UPF System Access Approved"
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #cbd5e1; border-radius: 8px;">
            <h2 style="color: #16a34a; margin-top: 0;">Access Authorized</h2>
            <p>Dear {user_name},</p>
            <p>Your registration request for the <strong>KMP Centralised Security Data Management System</strong> has been <strong>APPROVED</strong> by command.</p>
            <p>You can now log in securely using your credentials.</p>
        </div>
        """
    else:
        subject = "⛔ UPF System Access Request Declined"
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #cbd5e1; border-radius: 8px;">
            <h2 style="color: #dc2626; margin-top: 0;">Access Request Declined</h2>
            <p>Dear {user_name},</p>
            <p>Your registration request for the <strong>KMP Centralised Security Data Management System</strong> was reviewed and <strong>DECLINED</strong>.</p>
            <p><strong>Reason / Remarks:</strong> {reason}</p>
        </div>
        """
    await send_email_notification([user_email], subject, html_body)

PERMISSION_LABELS: Dict[str, str] = {
    "acc_home": "Home Dashboard",
    "acc_comms": "Command Communications page",
    "acc_crime": "Crime/Incident Registry page",
    "acc_eru_999": "999 ERU page",
    "acc_lockup": "Daily Lock-up Matrix page",
    "acc_ops": "Disruptive OPS Statistics page",
    "acc_stats": "OPS Statistics page",
    "acc_stories": "Success Stories page",
    "acc_est": "Establishments page",
    "acc_exhibits": "Impounded Exhibits page",
    "acc_analytics": "Analytics & Reports page",
    "acc_hr": "Nominal Roll page",
    "acc_documents": "Documents & Reports page",
    "acc_ai": "AI Command Console page",
    "acc_interop": "Interoperability page",
    "acc_approvals": "Access & Command Approvals page",
    "acc_consolidated": "Consolidated Entries ledger",
    "acc_ledgers": "Reports & Ledgers panel",
    "acc_online": "Active Online Roster",
    "acc_profile": "Officer Profile page",
    "acc_cold_archive": "Cold Archive Vault (Admin Approvals)",
    "interop_revoked": "Interoperability page (hard-lock)",
    "interop_access": "Interoperability Hub access",
    "interop_dispatch": "Interoperability dispatch privilege",
    "interop_execute_disposal": "Exhibit disposal execution privilege",
    "interop_portfolio_all": "Interoperability global portfolio",
    "export_data": "Database Export privilege",
    "export_logs": "Audit Logs Export privilege",
    "view_nominal_roll": "Nominal Roll view privilege",
    "view_global_roster": "Global Roster visibility",
    "global_observer": "Global Observer (Read-Only) clearance",
    "global_open": "Global Open Jurisdiction clearance",
    "bypass_jurisdiction": "Jurisdiction Bypass clearance",
    "ai_hr_access": "AI Nominal Roll query access",
    "ai_hr_confidential": "AI Confidential HR query access",
    "can_approve": "Delegated Command Approval power",
    "system_admin": "System Administrator clearance",
}

def _perm_label(perm_key: str) -> str:
    return PERMISSION_LABELS.get(perm_key, perm_key.replace("_", " "))


# 🟢 HELPER: APPEND AUDIT TIMELINE EVENT TO USER PROFILE
def append_user_audit_event(target_user: models.Users, action_type: str, actor_fnum: str, details: str):
    eat_tz = pytz.timezone('Africa/Nairobi')
    now_str = datetime.now(eat_tz).strftime("%A, %d %b %Y @ %H:%M:%S EAT")
    
    current_perms = target_user.permissions or {}
    if isinstance(current_perms, str):
        try: current_perms = json.loads(current_perms)
        except: current_perms = {}
        
    audit_history = current_perms.get("_audit_history", [])
    if not isinstance(audit_history, list):
        audit_history = []
        
    audit_history.insert(0, {
        "timestamp": now_str,
        "action": action_type,
        "actor": actor_fnum,
        "details": details
    })
    
    current_perms["_audit_history"] = audit_history
    target_user.permissions = current_perms

# 🟢 STRICT HIGH COMMAND CLEARANCE CHECK FOR MASTER BYPASS / GLOBAL OPEN
def check_master_clearance(current_user: models.Users) -> bool:
    if not current_user:
        return False
    role = (current_user.role or "").strip().upper()
    pos = (current_user.position or "").strip().upper()

    allowed_roles = ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
    allowed_position_keywords = [
        "PRINCIPAL SUPER ADMIN",
        "SUPER ADMIN",
        "ASSISTANT SUPER ADMIN",
        "KMP COMMANDER",
        "DEPUTY KMP COMMANDER",
        "KMP ADMIN OFFICER"
    ]

    if role in allowed_roles:
        return True

    for keyword in allowed_position_keywords:
        if keyword in pos:
            return True

    return False

# 🟢 REFINED TWO-AXIS AUTHORITY MODEL (DOWNWARD CUTOFF)
SYSTEM_TIER_MAP = {
    "PRINCIPAL_SUPER_ADMIN": 1,
    "SUPER_ADMIN": 2,
    "ASSISTANT_SUPER_ADMIN": 3,
    "DATA_OFFICER": 4,
    "DATA_ASSISTANT_OFFICER": 5,
    "REGIONAL_ADMIN": 6,
    "REGIONAL_ADMIN_USER": 6,
    "DIVISIONAL_ADMIN": 7,
    "DIVISIONAL_ADMIN_USER": 7,
    "DIVISION_ADMIN": 7,
    "STATION_ADMIN": 8,
    "STATION_ADMIN_USER": 8,
    "REGIONAL_USER": 9,
    "DIVISIONAL_USER": 10,
    "STATION_USER": 11,
}


def is_principal_super_admin(user: models.Users) -> bool:
    if not user:
        return False
    fnum = (user.fnum or "").strip().upper()
    role = (user.role or "").strip().upper()
    pos = (user.position or "").strip().upper()
    return (
        "A/2408" in fnum
        or role == "PRINCIPAL_SUPER_ADMIN"
        or "PRINCIPAL SUPER ADMIN" in pos
    )


def get_formal_command_rank(user: models.Users) -> int:
    """Formal command rank: 1 = KMP Commander (highest), 99 = non-command."""
    if not user:
        return 99
    role = (user.role or "").strip().upper()
    pos = (user.position or "").strip().upper()

    if role == "COMD_KMP" or ("KMP COMMANDER" in pos and "DEPUTY" not in pos):
        return 1
    if role == "DEPUTY_COMD_KMP" or "DEPUTY KMP COMMANDER" in pos:
        return 2
    if role in ("KMP_ADMIN", "ADMIN_KMP") or any(
        k in pos for k in ("KMP ADMIN", "ADMIN KMP", "STAFF OFFICER ADMIN KMP")
    ):
        return 3
    if "KMP OPERATIONS" in pos or "KMP OPS" in pos:
        return 4
    if "KMP CID" in pos or ("KMP" in pos and "CID" in pos and "COMMANDER" in pos):
        return 5
    if "KMP CI " in pos or pos.endswith("KMP CI") or ("KMP" in pos and "CI COMMANDER" in pos):
        return 6
    if role in ("RPC", "DEPUTY_RPC") or "RPC" in pos:
        return 7
    if role == "DPC" or "DPC" in pos or "DIVISION COMMANDER" in pos:
        return 8
    if role == "OC" or any(k in pos for k in ("OC STATION", "O/C STATION", "OC/STATION")):
        return 9
    return 99


def get_system_management_tier(user: models.Users) -> int:
    """Effective System Management Tier (1 = supreme, 11 = lowest)."""
    if not user:
        return 11
    if is_principal_super_admin(user):
        return 1

    role = (user.role or "").strip().upper()
    cmd_rank = get_formal_command_rank(user)

    if cmd_rank in (1, 2):
        return 2
    if cmd_rank in (3, 4, 5, 6, 7, 8, 9):
        return min(SYSTEM_TIER_MAP.get(role, 11), 3)

    return SYSTEM_TIER_MAP.get(role, 11)


def get_effective_command_scope(user: models.Users) -> str:
    if is_principal_super_admin(user):
        return "GLOBAL"
    tier = get_system_management_tier(user)
    cmd_rank = get_formal_command_rank(user)
    role = (user.role or "").strip().upper()

    if tier <= 2 or cmd_rank in (3, 4, 5, 6):
        return "GLOBAL"
    if cmd_rank == 7 or role in ("REGIONAL_ADMIN", "REGIONAL_ADMIN_USER", "REGIONAL_USER"):
        return "REGIONAL"
    if cmd_rank == 8 or role in ("DIVISIONAL_ADMIN", "DIVISIONAL_ADMIN_USER", "DIVISION_ADMIN", "DIVISIONAL_USER"):
        return "DIVISIONAL"
    if cmd_rank == 9 or role in ("STATION_ADMIN", "STATION_ADMIN_USER", "STATION_USER"):
        return "STATION"
    if tier == 3 and (user.region or "").strip().upper() in ("KMP HEADQUARTERS", "POLICE HEADQUARTERS"):
        return "GLOBAL"
    return "STATION"


def get_command_tier(user: models.Users) -> int:
    """Higher number = higher authority (11 = Principal, 10 = Tier 2 SA, 9 = Tier 3 ASA, ...)."""
    if not user:
        return 0
    return 12 - get_system_management_tier(user)


def enforce_downward_authority_cutoff(
    actor: models.Users,
    target_user: models.Users,
    db: Session,
    action_desc: str = "modify clearances",
):
    if is_principal_super_admin(actor):
        return

    if (actor.fnum or "").strip().upper() == (target_user.fnum or "").strip().upper():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Security Violation: You cannot modify your own system clearances.",
        )

    actor_tier = get_system_management_tier(actor)
    target_tier = get_system_management_tier(target_user)
    actor_cmd_rank = get_formal_command_rank(actor)
    target_cmd_rank = get_formal_command_rank(target_user)

    if target_tier == 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Security Violation: Only the Principal Super Admin can manage the Principal Super Admin account.",
        )
    if target_cmd_rank == 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Security Violation: KMP Commander clearances can only be modified by the Principal Super Admin.",
        )

    if actor_tier == 2 and target_tier == 2:
        if actor_cmd_rank != 1:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Security Violation: Super Admins cannot modify or revoke each other's clearances.",
            )
    elif actor_tier >= target_tier:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Security Violation: Downward cutoff enforced. You cannot {action_desc} for a peer or superior tier.",
        )

    actor_scope = get_effective_command_scope(actor)
    if actor_scope == "REGIONAL":
        if not actor.region or not target_user.region or actor.region.strip().upper() != target_user.region.strip().upper():
            raise HTTPException(status_code=403, detail="Scope Denied: Target officer is outside your Regional command.")
    elif actor_scope == "DIVISIONAL":
        actor_div = (actor.division or actor.station or "").strip().upper()
        target_div = (target_user.division or target_user.station or "").strip().upper()
        if not actor_div or actor_div != target_div:
            raise HTTPException(status_code=403, detail="Scope Denied: Target officer is outside your Divisional command.")
    elif actor_scope == "STATION":
        allowed_units = get_station_and_subordinate_posts(db, actor.station, actor.region)
        target_stn = (target_user.station or "").strip().upper()
        if not target_stn or target_stn not in allowed_units:
            raise HTTPException(status_code=403, detail="Scope Denied: Target officer is outside your Station command.")



# 🟢 THE FIX: STRICT MUTATION GUARD FOR READ-ONLY GLOBAL OBSERVERS
def enforce_mutation_clearance(current_user: models.Users):
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required.")
    
    user_role = (current_user.role or "").strip().upper()
    is_super_admin = user_role == "SUPER_ADMIN"
    
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except: perms = {}
        
    # If they are flagged as global_observer AND NOT global_open AND NOT Super Admin
    is_readonly_observer = perms.get("global_observer") is True and perms.get("global_open") is not True and not is_super_admin
    
    if is_readonly_observer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Security Violation: Read-only global observer clearance strictly prohibits data mutation or administrative edits."
        )


# 🟢 DELEGATION, JURISDICTION & INTELLIGENT FAILOVER CHECKER
def verify_admin_delegation(current_user: models.Users, db: Session):
    if not current_user:
        return {"is_global": False, "is_admin": False, "scope_level": "NONE", "region": None}
        
    user_role = (current_user.role or "").strip().upper()
    user_position = (current_user.position or "").strip().upper()
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}

    is_global = (
        user_role in ["SUPER_ADMIN", "SYSTEM_ADMIN", "ASSISTANT_SUPER_ADMIN"] or
        "SYSTEM MANAGER" in user_position or
        perms.get("view_global_roster") is True or
        perms.get("global_observer") is True or
        perms.get("global_open") is True or
        current_user.region in ["POLICE HEADQUARTERS", "KMP HEADQUARTERS"]
    )

    is_native_admin = (
        is_global or
        user_role in ["ADMIN", "REGIONAL_ADMIN", "STATION_ADMIN", "RPC", "OC", "DIVISION_ADMIN"] or
        "RPC" in user_position or
        "OC" in user_position or
        perms.get("can_approve") is True or
        perms.get("view_regional_roster") is True or
        perms.get("manage_station_users") is True
    )

    inherited_delegation = False
    active_scope = "STATION"
    
    if not is_global and not is_native_admin:
        eat_tz = pytz.timezone('Africa/Nairobi')
        now_eat = datetime.now(eat_tz).replace(tzinfo=None)
        one_hour_ago = now_eat - timedelta(hours=1)

        superiors = db.query(models.Users).filter(
            models.Users.is_approved == True,
            models.Users.fnum != current_user.fnum
        )
        if current_user.region:
            superiors = superiors.filter(func.upper(models.Users.region) == func.upper(current_user.region))

        for sup in superiors.all():
            sup_role = (sup.role or "").upper()
            if sup_role in ["RPC", "REGIONAL_ADMIN", "SYSTEM_MANAGER"] or "RPC" in (sup.position or "").upper():
                sup_perms = sup.permissions or {}
                if isinstance(sup_perms, str):
                    try: sup_perms = json.loads(sup_perms)
                    except: sup_perms = {}

                is_sup_offline = not sup.last_active_at or sup.last_active_at < one_hour_ago
                is_sup_manually_delegating = sup_perms.get("manual_delegation") is True

                if is_sup_offline or is_sup_manually_delegating:
                    inherited_delegation = True
                    active_scope = "REGIONAL" 
                    break

    is_delegated_admin = is_native_admin or inherited_delegation

    return {
        "is_global": is_global,
        "is_admin": is_delegated_admin,
        "scope_level": "GLOBAL" if is_global else (active_scope if inherited_delegation else ("REGIONAL" if is_native_admin else "STATION")),
        "region": current_user.region
    }

def _parse_perms_dict(user: models.Users) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def is_charge_office_account(user: models.Users) -> bool:
    role = (getattr(user, "role", None) or "").strip().upper()
    pos = (getattr(user, "position", None) or "").strip().upper()
    fnum = (getattr(user, "fnum", None) or "").strip().upper()
    return (
        role in ("CHARGE_OFFICE", "STATION_CHARGE_OFFICE", "CO_DESK")
        or "CHARGE OFFICE" in pos
        or fnum.startswith("CO-")
        or fnum.startswith("CO_")
    )


def is_rpc_or_deputy_rpc(user: models.Users) -> bool:
    role = (getattr(user, "role", None) or "").strip().upper()
    pos = (getattr(user, "position", None) or "").strip().upper()
    return (
        role in ("RPC", "DEPUTY_RPC", "DEPUTY COMMANDER")
        or "RPC" in pos
    )


def is_established_by_super_admin(target_user: models.Users, db: Session) -> bool:
    """Checks if an account or Charge Office desk was created/established by a Super Admin."""
    perms = _parse_perms_dict(target_user)
    if perms.get("_established_by_super_admin") is True:
        return True
    if str(perms.get("created_by_role", "")).strip().upper() == "SUPER_ADMIN":
        return True
    if "A/2408" in str(perms.get("created_by", "")).strip().upper():
        return True

    # Check created_by column if present on model
    created_by_col = str(getattr(target_user, "created_by", "") or "").strip().upper()
    if created_by_col:
        if "A/2408" in created_by_col:
            return True
        creator = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == created_by_col).first()
        if creator and (creator.role or "").strip().upper() == "SUPER_ADMIN":
            return True

    # Check audit history for creation/approval by Super Admin
    audit_history = perms.get("_audit_history", [])
    if isinstance(audit_history, list):
        for entry in audit_history:
            if str(entry.get("action", "")).upper() in ("ACCOUNT_CREATED", "ACCOUNT_APPROVED", "DESK_CREATED", "REGISTER"):
                actor = str(entry.get("actor", "")).strip().upper()
                if "A/2408" in actor:
                    return True
                actor_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == actor).first()
                if actor_user and (actor_user.role or "").strip().upper() == "SUPER_ADMIN":
                    return True

    # Charge Office terminals are system-established under Super Admin authority by default
    if is_charge_office_account(target_user):
        return True

    return False


def _enforce_target_jurisdiction(current_user: models.Users, target_user: models.Users, delegation: dict):
    """Ensures non-global admins only act within their region (regional admins) or station (station admins)."""
    if delegation["is_global"]:
        return

    user_role = (current_user.role or "").strip().upper()
    user_pos = (current_user.position or "").strip().upper()
    is_regional = (
        user_role in ("RPC", "DEPUTY_RPC", "DEPUTY COMMANDER", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER")
        or "RPC" in user_pos
        or delegation.get("scope_level") == "REGIONAL"
    )

    if is_regional:
        if not current_user.region or not target_user.region or target_user.region.strip().upper() != current_user.region.strip().upper():
            raise HTTPException(status_code=403, detail="Delegation Denied: Officer/desk belongs outside your regional command scope.")
    else:
        if not current_user.station or not target_user.station or target_user.station.strip().upper() != current_user.station.strip().upper():
            raise HTTPException(status_code=403, detail="Delegation Denied: Officer/desk belongs outside your station jurisdiction.")


def get_revocation_review_recipients(db: Session, target_region: Optional[str]) -> Dict[str, List[str]]:
    """
    Fetches FNums and Emails for:
    RPC, Deputy RPC (of target region), KMP Commander, Deputy KMP Commander,
    KMP Admin, Assistant Super Admin, and Super Admin.
    """
    clean_region = (target_region or "").strip().upper()
    active_users = db.query(models.Users).filter(
        models.Users.is_approved == True,
        models.Users.role != "REVOKED"
    ).all()

    fnums = set()
    emails = set()

    for u in active_users:
        u_fnum = (u.fnum or "").strip().upper()
        u_role = (u.role or "").strip().upper()
        u_pos = (u.position or "").strip().upper()
        u_reg = (u.region or "").strip().upper()

        is_hq_reviewer = (
            u_role in ("SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "KMP_ADMIN", "ADMIN_KMP", "COMD_KMP", "DEPUTY_COMD_KMP")
            or "A/2408" in u_fnum
            or "SUPER ADMIN" in u_pos
            or "ASSISTANT SUPER ADMIN" in u_pos
            or "KMP COMMANDER" in u_pos
            or "DEPUTY KMP COMMANDER" in u_pos
            or "KMP ADMIN" in u_pos
            or "ADMIN KMP" in u_pos
        )

        is_regional_rpc = (
            (u_role in ("RPC", "DEPUTY_RPC", "DEPUTY COMMANDER") or "RPC" in u_pos)
            and (not clean_region or u_reg == clean_region)
        )

        if is_hq_reviewer or is_regional_rpc:
            if u_fnum:
                fnums.add(u_fnum)
            if u.email and "@" in u.email:
                emails.add(u.email.strip())

    return {"fnums": sorted(fnums), "emails": sorted(emails)}


def dispatch_revocation_recommendation_alert(
    db: Session,
    background_tasks: BackgroundTasks,
    actor: models.Users,
    target_user: models.Users,
    reason: str,
    action_label: str = "ACCESS BLOCKED & RECOMMENDED FOR REVOCATION"
):
    """Sends in-app Command Communication + SMTP Email to RPC, Deputy RPC, KMP Command, Asst. Super Admin, and Super Admin."""
    recipients = get_revocation_review_recipients(db, target_user.region)
    eat_tz = pytz.timezone("Africa/Nairobi")
    now_eat = datetime.now(eat_tz).replace(tzinfo=None)
    now_str = datetime.now(eat_tz).strftime("%A, %d %b %Y @ %H:%M:%S EAT")

    subject = f"🚨 {action_label}: {target_user.fnum} ({target_user.name})"
    html_body = f"""
    <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #fecaca; border-left: 5px solid #dc2626; border-radius: 8px; background: #fff;">
        <h2 style="color: #b91c1c; margin-top: 0;">{action_label}</h2>
        <p><strong>{actor.rank or ''} {actor.name} ({actor.fnum})</strong> [{actor.role} — {actor.station}, {actor.region}] has placed an access block and submitted a formal recommendation for revocation:</p>
        <ul style="line-height: 1.7; background: #f8fafc; padding: 14px 28px; border-radius: 6px; border: 1px solid #e2e8f0;">
            <li><strong>Target Account:</strong> {target_user.fnum} — {target_user.rank or ''} {target_user.name}</li>
            <li><strong>Account Type / Role:</strong> {target_user.role} ({'Charge Office Terminal' if is_charge_office_account(target_user) else 'Officer Account'})</li>
            <li><strong>Station / Region:</strong> {target_user.station} / {target_user.region}</li>
            <li><strong>Stated Reason / Intention:</strong> {reason}</li>
            <li><strong>Timestamp:</strong> {now_str}</li>
        </ul>
        <p style="font-size: 12px; color: #334155;">
            <strong>Governance Rule:</strong> Accounts established by the Super Admin (including Charge Office terminals) cannot be revoked or deleted directly by regional users.
            The account is currently <strong>BLOCKED</strong> pending <strong>Super Admin acknowledgment</strong> before any permanent revocation or deletion can occur.
        </p>
    </div>
    """

    CommModel = getattr(models, "Admin_Communication", getattr(models, "AdminCommunication", None))
    if CommModel and recipients["fnums"]:
        comm_entry = CommModel(
            msg_ref=f"UPF/SEC/REV-REC/{now_eat.strftime('%Y%m%d%H%M%S')}",
            sender_fnum=actor.fnum,
            sender_name=f"{actor.fnum}, {actor.rank or ''}, {actor.name} ({actor.station})",
            target_audience="SPECIFIC_USER",
            target_region=target_user.region or "KMP HEADQUARTERS",
            target_fnum=",".join(recipients["fnums"]),
            message_type="CRITICAL_ALERT",
            subject=subject,
            message=html_body,
            created_at=now_eat
        )
        db.add(comm_entry)

    if recipients["emails"]:
        background_tasks.add_task(send_email_notification, recipients["emails"], subject, html_body)


def apply_regional_access_block(
    db: Session,
    logs_db: Session,
    background_tasks: BackgroundTasks,
    current_user: models.Users,
    target_user: models.Users,
    reason: str
):
    """Blocks access without deleting or permanently revoking, and notifies Super Admin + Command Chain."""
    eat_tz = pytz.timezone("Africa/Nairobi")
    now_iso = datetime.now(eat_tz).isoformat()

    perms = _parse_perms_dict(target_user)
    perms["_access_block"] = {
        "is_blocked": True,
        "blocked_by_fnum": (current_user.fnum or "").strip().upper(),
        "blocked_by_name": current_user.name,
        "blocked_by_role": current_user.role,
        "reason": reason,
        "blocked_at": now_iso
    }
    perms["_revocation_recommendation"] = {
        "status": "PENDING_SUPER_ADMIN_ACK",
        "recommended_by_fnum": (current_user.fnum or "").strip().upper(),
        "recommended_by_name": current_user.name,
        "recommended_by_role": current_user.role,
        "recommended_by_region": current_user.region,
        "reason": reason,
        "recommended_at": now_iso,
        "acknowledged_by": None,
        "acknowledged_at": None
    }

    target_user.permissions = perms
    target_user.is_approved = False
    if hasattr(target_user, "status"):
        target_user.status = "BLOCKED"
    if hasattr(target_user, "is_active"):
        target_user.is_active = False

    append_user_audit_event(
        target_user,
        "ACCESS_BLOCKED_REVOCATION_RECOMMENDED",
        current_user.fnum,
        f"Access blocked by {current_user.fnum} ({current_user.role}). Recommended for revocation to Super Admin & Command Chain. Reason: {reason}"
    )
    flag_modified(target_user, "permissions")

    dispatch_revocation_recommendation_alert(db, background_tasks, current_user, target_user, reason)
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="BLOCK",
        module="USER_ACCOUNTS",
        target_id=target_user.fnum,
        changes_summary=f"{current_user.fnum} blocked {target_user.fnum} and sent revocation recommendation to Super Admin & Command Chain. Reason: {reason}"
    )

# 1. PENDING USERS ROSTER
@router.get("/pending-users")
@router.get("/users/pending")
def get_pending_users(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)  
):
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Clearance Denied: You lack administrative delegation to view pending authorizations."
        )

    query = db.query(models.Users).filter(models.Users.is_approved == False)

    if not delegation["is_global"]:
        user_role = (current_user.role or "").upper()
        user_pos = (current_user.position or "").upper()
        is_regional = user_role in ["REGIONAL_ADMIN", "RPC"] or "RPC" in user_pos

        if is_regional and current_user.region:
            query = query.filter(func.upper(models.Users.region) == func.upper(current_user.region))
        elif current_user.station:
            query = query.filter(func.upper(models.Users.station) == func.upper(current_user.station))

    pending_users = query.order_by(models.Users.id.desc()).all()

    return pending_users


# 2. APPROVE PENDING USER
@router.patch("/approve-user/{fnum:path}")
@router.put("/users/{fnum:path}/approve")
def approve_pending_user(
    fnum: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)  
):
    enforce_mutation_clearance(current_user) # 🟢 GUARANTEES NO READ-ONLY OBSERVERS SNEAK PAST
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Clearance Denied: You lack administrative delegation to approve command accounts."
        )

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(
        func.trim(func.upper(models.Users.fnum)) == clean_fnum,
        models.Users.is_approved == False
    ).first()
    
    if not target_user:
        raise HTTPException(
            status_code=404, 
            detail=f"Officer '{clean_fnum}' was not found in system pending records."
        )

    if not delegation["is_global"]:
        user_role = (current_user.role or "").upper()
        user_pos = (current_user.position or "").upper()
        is_regional = user_role in ["REGIONAL_ADMIN", "RPC"] or "RPC" in user_pos
        
        if is_regional:
            if not current_user.region or not target_user.region or target_user.region.upper() != current_user.region.upper():
                raise HTTPException(status_code=403, detail="Delegation Denied: Officer belongs outside your regional command scope.")
        else:
            if not current_user.station or not target_user.station or target_user.station.upper() != current_user.station.upper():
                raise HTTPException(status_code=403, detail="Delegation Denied: Officer belongs outside your station jurisdiction.")

    target_user.is_approved = True
    if hasattr(target_user, 'status'):
        target_user.status = "ACTIVE"
    if hasattr(target_user, 'is_active'):
        target_user.is_active = True

    if (current_user.role or "").strip().upper() == "SUPER_ADMIN" or "A/2408" in (current_user.fnum or "").upper():
        u_perms = _parse_perms_dict(target_user)
        u_perms["_established_by_super_admin"] = True
        u_perms["created_by"] = (current_user.fnum or "").strip().upper()
        u_perms["created_by_role"] = "SUPER_ADMIN"
        target_user.permissions = u_perms

    append_user_audit_event(target_user, "ACCOUNT_APPROVED", current_user.fnum, f"Account successfully approved and authorized by {current_user.fnum}")
    flag_modified(target_user, "permissions")


    db.commit()

    if target_user.email:
        # NATIVE FASTAPI ASYNC QUEUE - SAFE
        background_tasks.add_task(notify_user_approval_status, target_user.email, target_user.name, True)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="REGISTER",
        module="USER_ACCOUNTS",
        target_id=clean_fnum,
        changes_summary=f"{current_user.fnum} authorized command account for officer {clean_fnum}."
    )

    return {"status": "success", "message": f"Officer {clean_fnum} successfully authorized."}


# 3. GET ALL ACTIVE USERS (DIRECTORY ROSTER / MATRIX)
@router.get("/users")
def get_all_active_users(
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    try:
        if hasattr(models.Users, "status"):
            query = db.query(models.Users).filter(
                or_(
                    models.Users.is_approved == True,
                    func.upper(models.Users.status) == "BLOCKED"
                )
            )
        else:
            query = db.query(models.Users).filter(models.Users.is_approved == True)


        delegation = verify_admin_delegation(current_user, db)
        
        if not delegation["is_global"]:
            user_role = (current_user.role or "").upper()
            user_position = (current_user.position or "").upper()
            is_regional = (user_role == "RPC" or "RPC" in user_position or (current_user.permissions or {}).get("view_regional_roster", False))
            
            if is_regional and current_user.region:
                query = query.filter(func.upper(models.Users.region) == func.upper(current_user.region))
            elif current_user.station:
                allowed_units = list(get_station_and_subordinate_posts(db, current_user.station, current_user.region))
                query = query.filter(func.upper(models.Users.station).in_(allowed_units))

                
        if search:
            term = f"%{search.strip().upper()}%"
            query = query.filter(or_(
                models.Users.name.ilike(term),
                models.Users.fnum.ilike(term),
                models.Users.rank.ilike(term),
                models.Users.station.ilike(term),
                models.Users.ipps.ilike(term)
            ))

        users = query.all()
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


# 4. UPDATE USER ACCESS, ROLES & PERMISSIONS
@router.put("/users/{fnum:path}/access")
def update_user_access(
    fnum: str,
    background_tasks: BackgroundTasks,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user)
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Unauthorized to modify user clearances.")

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {clean_fnum} not found.")

    _enforce_target_jurisdiction(current_user, target_user, delegation)

    actor_role = (current_user.role or "").strip().upper()
    is_super_admin = actor_role == "SUPER_ADMIN" or "A/2408" in (current_user.fnum or "").upper()
    is_protected_account = is_charge_office_account(target_user) or is_established_by_super_admin(target_user, db)
    exempt_regional_commander = is_super_admin or is_rpc_or_deputy_rpc(current_user)

    attempting_revocation_or_block = (
        str(payload.get("role", "")).strip().upper() == "REVOKED"
        or payload.get("is_approved") is False
    )
    if attempting_revocation_or_block and is_protected_account and not exempt_regional_commander:
        block_reason = str(payload.get("reason") or "Access blocked via access matrix; recommended for revocation.").strip()
        apply_regional_access_block(db, logs_db, background_tasks, current_user, target_user, block_reason)
        return {
            "status": "blocked_pending_acknowledgment",
            "requires_super_admin_ack": True,
            "message": f"Account {clean_fnum} is protected (established by Super Admin / Charge Office). Access has been BLOCKED and a revocation recommendation was sent to RPC, Deputy RPC, KMP Command, Assistant Super Admin, and Super Admin."
        }

    surgical_changes: List[str] = []
    target_label = f"user {clean_fnum} ({target_user.name or 'UNKNOWN'})"

    if "role" in payload:
        if is_charge_office_account(target_user) and not is_super_admin:
            raise HTTPException(
                status_code=403,
                detail="Security Violation: Charge Office terminal roles cannot be altered by regional users."
            )
        old_role = (target_user.role or "").strip().upper()
        requested_role = str(payload.get("role") or "").strip().upper()
        actor_is_principal = is_principal_super_admin(current_user)

        if (
            requested_role in ("PRINCIPAL_SUPER_ADMIN", "SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN")
            or old_role in ("PRINCIPAL_SUPER_ADMIN", "SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN")
        ) and not actor_is_principal:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Security Violation: Only the Principal Super Admin can grant or revoke Super Admin or Assistant Super Admin status."
            )

        target_user.role = payload["role"]
        if old_role != requested_role:
            msg = f"Changed {target_label} role from {old_role} to {payload['role']}"
            surgical_changes.append(msg)
            append_user_audit_event(target_user, "ROLE_CHANGE", current_user.fnum, msg)


    if "is_approved" in payload and bool(target_user.is_approved) != bool(payload["is_approved"]):
        target_user.is_approved = payload["is_approved"]
        surgical_changes.append(
            f"{'Approved' if payload['is_approved'] else 'Suspended'} {target_label} account status"
        )

    if "permissions" in payload:
        new_perms = payload["permissions"]
        if isinstance(new_perms, str):
            try:
                new_perms = json.loads(new_perms)
            except Exception:
                new_perms = {}

        current_perms = target_user.permissions or {}
        if isinstance(current_perms, str):
            try:
                current_perms = json.loads(current_perms)
            except Exception:
                current_perms = {}

        clearance_locks = current_perms.get("_clearance_locks", {})
        if not isinstance(clearance_locks, dict):
            clearance_locks = {}

        actor_tier = get_command_tier(current_user)
        actor_fnum = (current_user.fnum or "").strip().upper()
        actor_is_principal = is_principal_super_admin(current_user)

        is_sa_actor = (
            (actor_role == "SUPER_ADMIN")
            or ("SUPER ADMIN" in str(current_user.position or "").upper())
            or ("A/2408" in actor_fnum)
        )

        for perm_key, new_val in new_perms.items():
            if perm_key.startswith("_") or perm_key == "super_admin_locks":
                continue

            old_val = bool(current_perms.get(perm_key, False))
            new_bool = bool(new_val)
            label = _perm_label(perm_key)

            if old_val is True and new_bool is False:
                clearance_locks[perm_key] = {
                    "revoked_by_fnum": actor_fnum,
                    "revoked_by_name": current_user.name,
                    "revoked_by_role": "SUPER_ADMIN" if is_sa_actor else actor_role,
                    "tier": actor_tier,
                    "timestamp": datetime.now(pytz.timezone("Africa/Nairobi")).isoformat(),
                }
                if perm_key == "acc_cold_archive" and is_sa_actor:
                    new_perms["cold_archive_revoked_by_super_admin"] = True
                    msg = f"Revoked {target_label} access to Cold Archive (Admin Approvals) [SUPER ADMIN LOCK]"
                elif perm_key == "interop_revoked":
                    msg = f"Restored {target_label} access to Interoperability page"
                else:
                    msg = f"Revoked {target_label} access to {label}"
                surgical_changes.append(msg)
                append_user_audit_event(target_user, "PERMISSION_REVOKED", actor_fnum, msg)

            elif old_val is False and new_bool is True:
                lock_info = clearance_locks.get(perm_key) or {}
                locked_by_sa = (
                    current_perms.get("cold_archive_revoked_by_super_admin") is True
                    or str(lock_info.get("revoked_by_role", "")).strip().upper() == "SUPER_ADMIN"
                    or "A/2408" in str(lock_info.get("revoked_by_fnum", "")).strip().upper()
                )
                if perm_key == "acc_cold_archive" and locked_by_sa and not is_principal_super_admin:
                    denied_msg = (
                        f"Blocked reinstatement of {target_label} Cold Archive clearance: "
                        f"revoked by Super Admin ({lock_info.get('revoked_by_fnum') or 'SUPER_ADMIN'})."
                    )
                    record_neon_activity(
                        logs_db=logs_db,
                        fnum=actor_fnum,
                        action_type="REINSTATE_BLOCKED",
                        module="ACCESS_MATRIX",
                        target_id=clean_fnum,
                        changes_summary=denied_msg,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Security Violation: Cold Archive clearance was revoked by Super Admin and can only be reinstated by Super Admin.",
                    )
                if lock_info:
                    lock_tier = lock_info.get("tier", 0)
                    locked_by_fnum = lock_info.get("revoked_by_fnum", "")
                    if "A/2408" in locked_by_fnum and not is_principal_super_admin:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Security Violation: Clearance '{label}' was revoked by Principal Super Admin A/2408. No other administrator can reinstate it.",
                        )
                    if actor_tier < lock_tier and not is_principal_super_admin:
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"Security Violation: Clearance '{label}' was locked by a superior command authority. You lack sufficient clearance rank to reinstate it.",
                        )
                clearance_locks.pop(perm_key, None)
                if perm_key == "acc_cold_archive" and is_sa_actor:
                    new_perms.pop("cold_archive_revoked_by_super_admin", None)
                msg = (
                    f"Turned OFF {target_label} access to Interoperability page"
                    if perm_key == "interop_revoked"
                    else f"Granted {target_label} access to {label}"
                )
                surgical_changes.append(msg)
                append_user_audit_event(target_user, "PERMISSION_REINSTATED", actor_fnum, msg)

        for meta_key, meta_val in current_perms.items():
            if meta_key.startswith("_") or meta_key in ("created_by", "created_by_role"):
                new_perms[meta_key] = meta_val

        new_perms["_clearance_locks"] = clearance_locks
        new_perms["_audit_history"] = current_perms.get("_audit_history", [])

        if new_perms.get("global_open") is True or new_perms.get("bypass_jurisdiction") is True:
            if not check_master_clearance(current_user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Security Violation: Only Principal Super Admins, Super Admins, Assistant Super Admins, KMP Commanders, Deputy KMP Commanders, and KMP Admin Officers can grant Global Full Access / Bypass Clearance."
                )

        granting_ai_hr = (
            (new_perms.get("ai_hr_access") is True and current_perms.get("ai_hr_access") is not True)
            or (new_perms.get("ai_hr_confidential") is True and current_perms.get("ai_hr_confidential") is not True)
        )
        if granting_ai_hr and not check_master_clearance(current_user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Security Violation: Only Super Admins, Assistant Super Admins, or KMP High Command can grant AI Nominal Roll / Confidential HR query clearance."
            )

        granting_eru_999 = (
            new_perms.get("acc_eru_999") is True
            and current_perms.get("acc_eru_999") is not True
        )
        if granting_eru_999 and not (
            check_master_clearance(current_user)
            or is_rpc_or_deputy_rpc(current_user)
            or "ERU" in (current_user.position or "").upper()
            or "999" in (current_user.position or "").upper()
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Security Violation: Only Super Admins, KMP High Command, RPCs, or Commander ERU 999 can grant 999 ERU clearance."
            )

        INTEROP_BOOL_KEYS = (
            "acc_interop",
            "interop_access",
            "interop_dispatch",
            "interop_execute_disposal",
            "interop_portfolio_all",
            "interop_revoked",
        )
        VALID_INTEROP_SCOPES = ("", "STATION", "DIVISION", "REGION", "KMP_ALL")

        if is_charge_office_account(target_user):
            attempted_co_interop = (
                any(new_perms.get(k) is True for k in INTEROP_BOOL_KEYS if k != "interop_revoked")
                or bool(str(new_perms.get("interop_scope") or "").strip())
            )
            if attempted_co_interop:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Security Violation: Charge Office desk accounts are strictly prohibited from Inter-Agency Interoperability clearance.",
                )
            for k in INTEROP_BOOL_KEYS:
                new_perms.pop(k, None)
            new_perms.pop("interop_scope", None)
        else:
            raw_new_scope = str(new_perms.get("interop_scope") or "").strip().upper()
            raw_old_scope = str(current_perms.get("interop_scope") or "").strip().upper()
            if raw_new_scope not in VALID_INTEROP_SCOPES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid interop_scope. Allowed values: STATION, DIVISION, REGION, KMP_ALL.",
                )
            if raw_new_scope:
                new_perms["interop_scope"] = raw_new_scope
            else:
                new_perms.pop("interop_scope", None)

            interop_changed = (
                any(bool(new_perms.get(k)) != bool(current_perms.get(k)) for k in INTEROP_BOOL_KEYS)
                or raw_new_scope != raw_old_scope
            )
            if interop_changed:
                actor_pos_u = (current_user.position or "").strip().upper()
                can_manage_interop_perms = (
                    check_master_clearance(current_user)
                    or "KMP ADMIN" in actor_pos_u
                    or ("KMP" in actor_pos_u and "COMMANDER" in actor_pos_u and "CID" in actor_pos_u)
                )
                if not can_manage_interop_perms:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Security Violation: Only Super Admins, Assistant Super Admins, KMP High Command, KMP Admin, or KMP Commander CID can grant or modify Interoperability clearances.",
                    )
                if raw_new_scope != raw_old_scope:
                    scope_msg = f"Changed {target_label} Interoperability scope from {raw_old_scope or 'DEFAULT'} to {raw_new_scope or 'DEFAULT'}"
                    surgical_changes.append(scope_msg)
                    append_user_audit_event(target_user, "INTEROP_SCOPE_UPDATED", actor_fnum, scope_msg)

        target_user.permissions = new_perms
        flag_modified(target_user, "permissions")

    db.commit()
    db.refresh(target_user)

    if surgical_changes:
        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="CLEARANCE_UPDATED",
            module="ACCESS_MATRIX",
            target_id=clean_fnum,
            changes_summary="; ".join(surgical_changes),
        )

    return {
        "status": "success",
        "fnum": target_user.fnum,
        "role": target_user.role,
        "permissions": target_user.permissions,
        "message": f"Access clearances updated for {clean_fnum}.",
    }

# 4B. BULK COLUMN CLEARANCE TOGGLE (SINGLE TRANSACTION)
@router.put("/users/bulk-access")
def bulk_update_user_access(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    enforce_mutation_clearance(current_user)
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Unauthorized for bulk clearance updates.")

    perm_key = str(payload.get("perm_key") or "").strip()
    new_val = bool(payload.get("value", False))
    target_fnums = [str(f).strip().upper() for f in (payload.get("fnums") or []) if str(f).strip()]

    if not perm_key or perm_key.startswith("_") or not target_fnums:
        raise HTTPException(status_code=400, detail="Valid perm_key and non-empty fnums list are required.")

    # High-privilege permission guards
    if perm_key in {"global_open", "bypass_jurisdiction", "ai_hr_access", "ai_hr_confidential"} and new_val:
        if not check_master_clearance(current_user):
            raise HTTPException(status_code=403, detail=f"Security Violation: Master clearance required to grant '{perm_key}'.")

    INTEROP_KEYS = {"acc_interop", "interop_access", "interop_dispatch", "interop_execute_disposal", "interop_portfolio_all", "interop_revoked"}
    if perm_key in INTEROP_KEYS:
        actor_pos_u = (current_user.position or "").strip().upper()
        if not (check_master_clearance(current_user) or "KMP ADMIN" in actor_pos_u or ("KMP" in actor_pos_u and "COMMANDER" in actor_pos_u and "CID" in actor_pos_u)):
            raise HTTPException(status_code=403, detail="Security Violation: Insufficient authority to bulk-modify Interoperability clearances.")

    targets = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)).in_(target_fnums)).all()
    actor_fnum = (current_user.fnum or "").strip().upper()
    actor_tier = get_command_tier(current_user)
    is_principal = is_principal_super_admin(current_user)
    now_iso = datetime.now(pytz.timezone("Africa/Nairobi")).isoformat()

    updated, skipped = [], []
    for target_user in targets:
        try:
            _enforce_target_jurisdiction(current_user, target_user, delegation)
        except HTTPException:
            skipped.append({"fnum": target_user.fnum, "reason": "outside_jurisdiction"})
            continue

        try:
            enforce_downward_authority_cutoff(current_user, target_user, db, action_desc="bulk-modify clearances")
        except HTTPException:
            skipped.append({"fnum": target_user.fnum, "reason": "downward_authority_cutoff"})
            continue


        # Charge Office accounts can never receive Interop permissions
        if is_charge_office_account(target_user) and perm_key in INTEROP_KEYS and perm_key != "interop_revoked" and new_val:
            skipped.append({"fnum": target_user.fnum, "reason": "charge_office_interop_blocked"})
            continue

        perms = _parse_perms_dict(target_user)
        locks = perms.get("_clearance_locks") if isinstance(perms.get("_clearance_locks"), dict) else {}
        old_val = bool(perms.get(perm_key, False))

        if old_val == new_val:
            continue

        if new_val:
            lock_info = locks.get(perm_key)
            if lock_info:
                if ("A/2408" in str(lock_info.get("revoked_by_fnum", "")) and not is_principal) or (
                    actor_tier < int(lock_info.get("tier", 0)) and not is_principal
                ):
                    skipped.append({"fnum": target_user.fnum, "reason": "superior_clearance_lock"})
                    continue
                locks.pop(perm_key, None)
            append_user_audit_event(target_user, "PERMISSION_REINSTATED", actor_fnum, f"Bulk clearance '{perm_key}' enabled.")
        else:
            locks[perm_key] = {
                "revoked_by_fnum": actor_fnum,
                "revoked_by_name": current_user.name,
                "tier": actor_tier,
                "timestamp": now_iso,
            }
            append_user_audit_event(target_user, "PERMISSION_REVOKED", actor_fnum, f"Bulk clearance '{perm_key}' revoked.")

        perms[perm_key] = new_val
        perms["_clearance_locks"] = locks
        target_user.permissions = perms
        flag_modified(target_user, "permissions")
        updated.append(target_user.fnum)

    db.commit()

    if updated:
        label = _perm_label(perm_key)
        verb = ("Turned OFF" if new_val else "Restored") if perm_key == "interop_revoked" else ("Granted" if new_val else "Revoked")
        preview_users = ", ".join(updated[:10]) + (f" (+{len(updated) - 10} more)" if len(updated) > 10 else "")
        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="BULK_CLEARANCE_UPDATED",
            module="ACCESS_MATRIX",
            target_id=f"BULK_{perm_key}",
            changes_summary=f"{verb} access to {label} for {len(updated)} officer(s): {preview_users}.",
        )

    return {
        "status": "success",
        "perm_key": perm_key,
        "value": new_val,
        "updated_count": len(updated),
        "skipped_count": len(skipped),
        "skipped": skipped,
    }

# 5. MANUAL DELEGATION TOGGLE ENDPOINT FOR COMMANDERS
@router.post("/toggle-my-delegation")
def toggle_my_delegation(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except: perms = {}
    
    current_state = perms.get("manual_delegation", False)
    perms["manual_delegation"] = not current_state
    current_user.permissions = perms
    db.commit()
    return {
        "status": "success", 
        "manual_delegation": perms["manual_delegation"], 
        "message": f"Delegation mode {'activated' if perms['manual_delegation'] else 'deactivated'}."
    }


# 6A. BLOCK ACCOUNT & RECOMMEND FOR REVOCATION (REGIONAL USERS)
@router.post("/users/{fnum:path}/block")
@router.post("/users/{fnum:path}/recommend-revocation")
def block_and_recommend_revocation(
    fnum: str,
    background_tasks: BackgroundTasks,
    payload: Optional[dict] = Body(default=None),
    reason: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user)
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Unauthorized to block user access.")

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {clean_fnum} not found.")

    _enforce_target_jurisdiction(current_user, target_user, delegation)

    enforce_downward_authority_cutoff(current_user, target_user, db, action_desc="block access")

    final_reason = (
        (payload or {}).get("reason")
        or reason
        or "Blocked by regional administration; recommended for revocation review."
    ).strip()

    apply_regional_access_block(db, logs_db, background_tasks, current_user, target_user, final_reason)

    return {
        "status": "blocked_pending_acknowledgment",
        "requires_super_admin_ack": True,
        "message": f"Account {clean_fnum} has been BLOCKED. Notification and revocation recommendation dispatched to RPC, Deputy RPC, KMP Command, Assistant Super Admin, and Super Admin."
    }


# 6B. REVOKE USER ACCESS (ENFORCES SUPER ADMIN / CHARGE OFFICE BLOCK-ONLY RULE FOR REGIONAL USERS)
@router.delete("/users/{fnum:path}/revoke")
def revoke_user_access(
    fnum: str,
    background_tasks: BackgroundTasks,
    reason: Optional[str] = Query(default="Administrative Revocation"),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user)
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Unauthorized to revoke user access.")

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {clean_fnum} not found.")

    _enforce_target_jurisdiction(current_user, target_user, delegation)
    enforce_downward_authority_cutoff(current_user, target_user, db, action_desc="modify clearances or role")

    actor_role = (current_user.role or "").strip().upper()

    is_super_admin = actor_role == "SUPER_ADMIN" or "A/2408" in (current_user.fnum or "").upper()

    enforce_downward_authority_cutoff(current_user, target_user, db, action_desc="revoke access")

    is_protected_account = is_charge_office_account(target_user) or is_established_by_super_admin(target_user, db)
    exempt_from_regional_restriction = is_super_admin or is_rpc_or_deputy_rpc(current_user)

    # Regional users (except RPC and Deputy RPC) cannot revoke Charge Office or Super-Admin-established accounts -> Block + Notify instead
    if is_protected_account and not exempt_from_regional_restriction:
        apply_regional_access_block(db, logs_db, background_tasks, current_user, target_user, reason)
        return {
            "status": "blocked_pending_acknowledgment",
            "requires_super_admin_ack": True,
            "message": f"Account {clean_fnum} was established by Super Admin / Charge Office and cannot be revoked or deleted directly. Access has been BLOCKED and a revocation recommendation has been sent to RPC, Deputy RPC, KMP Command, Assistant Super Admin, and Super Admin."
        }

    # If RPC / Deputy RPC revokes a Super-Admin-established account, record pending Super Admin acknowledgment before deletion is ever allowed
    perms = _parse_perms_dict(target_user)
    if is_protected_account and not is_super_admin:
        eat_tz = pytz.timezone("Africa/Nairobi")
        perms["_revocation_recommendation"] = {
            "status": "PENDING_SUPER_ADMIN_ACK",
            "recommended_by_fnum": (current_user.fnum or "").strip().upper(),
            "recommended_by_name": current_user.name,
            "recommended_by_role": current_user.role,
            "recommended_by_region": current_user.region,
            "reason": reason,
            "recommended_at": datetime.now(eat_tz).isoformat(),
            "acknowledged_by": None,
            "acknowledged_at": None
        }
        target_user.permissions = perms
        dispatch_revocation_recommendation_alert(
            db, background_tasks, current_user, target_user, reason,
            action_label="RPC REVOCATION NOTICE (AWAITING SUPER ADMIN ACKNOWLEDGMENT FOR DELETION)"
        )

    target_user.role = "REVOKED"
    target_user.is_approved = False
    if hasattr(target_user, "status"):
        target_user.status = "REVOKED"
    if hasattr(target_user, "is_active"):
        target_user.is_active = False

    append_user_audit_event(target_user, "ACCOUNT_REVOKED", current_user.fnum, f"Account access revoked by {current_user.fnum} ({current_user.role}). Reason: {reason}")
    flag_modified(target_user, "permissions")
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="REVOKE",
        module="USER_ACCOUNTS",
        target_id=clean_fnum,
        changes_summary=f"{current_user.fnum} ({current_user.role}) revoked access for {clean_fnum}. Reason: {reason}"
    )

    if target_user.email:
        background_tasks.add_task(notify_user_approval_status, target_user.email, target_user.name, False, reason)

    return {"status": "success", "message": f"Officer/Account {clean_fnum} access revoked."}


# 6C. SUPER ADMIN ACKNOWLEDGMENT OF REVOCATION RECOMMENDATION
@router.post("/users/{fnum:path}/acknowledge-revocation")
def acknowledge_revocation_recommendation(
    fnum: str,
    background_tasks: BackgroundTasks,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    """
    Super Admin acknowledges/approves a regional revocation recommendation (enabling deletion if needed)
    or rejects the block and restores access.
    """
    enforce_mutation_clearance(current_user)
    actor_role = (current_user.role or "").strip().upper()
    is_super_admin = actor_role == "SUPER_ADMIN" or "A/2408" in (current_user.fnum or "").upper()
    if not is_super_admin:
        raise HTTPException(
            status_code=403,
            detail="Security Restriction: Only the Super Admin can acknowledge and finalize revocation recommendations."
        )

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {clean_fnum} not found.")

    decision = str(payload.get("decision", "ACKNOWLEDGE_REVOCATION")).strip().upper()
    remarks = str(payload.get("remarks", "")).strip()
    eat_tz = pytz.timezone("Africa/Nairobi")
    now_iso = datetime.now(eat_tz).isoformat()

    perms = _parse_perms_dict(target_user)
    rec = perms.get("_revocation_recommendation") or {}

    if decision in ("REJECT", "UNBLOCK", "RESTORE"):
        perms.pop("_access_block", None)
        rec["status"] = "REJECTED_BY_SUPER_ADMIN"
        rec["acknowledged_by"] = current_user.fnum
        rec["acknowledged_at"] = now_iso
        rec["super_admin_remarks"] = remarks
        perms["_revocation_recommendation"] = rec
        target_user.permissions = perms

        target_user.is_approved = True
        if hasattr(target_user, "status"):
            target_user.status = "ACTIVE"
        if hasattr(target_user, "is_active"):
            target_user.is_active = True

        append_user_audit_event(
            target_user,
            "BLOCK_LIFTED_BY_SUPER_ADMIN",
            current_user.fnum,
            f"Super Admin {current_user.fnum} lifted regional block and restored access. Remarks: {remarks or 'Cleared'}"
        )
        flag_modified(target_user, "permissions")
        db.commit()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UNBLOCK",
            module="USER_ACCOUNTS",
            target_id=clean_fnum,
            changes_summary=f"Super Admin {current_user.fnum} rejected revocation recommendation and unblocked {clean_fnum}."
        )
        return {"status": "unblocked", "message": f"Block lifted and access restored for {clean_fnum}."}

    # Default: ACKNOWLEDGE_REVOCATION -> officially revokes account and unlocks permanent deletion by Super Admin
    perms.pop("_access_block", None)
    rec["status"] = "ACKNOWLEDGED_BY_SUPER_ADMIN"
    rec["acknowledged_by"] = current_user.fnum
    rec["acknowledged_at"] = now_iso
    rec["super_admin_remarks"] = remarks
    perms["_revocation_recommendation"] = rec
    target_user.permissions = perms

    target_user.role = "REVOKED"
    target_user.is_approved = False
    if hasattr(target_user, "status"):
        target_user.status = "REVOKED"
    if hasattr(target_user, "is_active"):
        target_user.is_active = False

    append_user_audit_event(
        target_user,
        "REVOCATION_ACKNOWLEDGED_BY_SUPER_ADMIN",
        current_user.fnum,
        f"Super Admin {current_user.fnum} acknowledged revocation recommendation. Account is now officially revoked and eligible for deletion."
    )
    flag_modified(target_user, "permissions")
    db.commit()

    if target_user.email:
        background_tasks.add_task(
            notify_user_approval_status,
            target_user.email,
            target_user.name,
            False,
            remarks or rec.get("reason") or "Revocation acknowledged by Super Admin."
        )

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="ACKNOWLEDGE_REVOCATION",
        module="USER_ACCOUNTS",
        target_id=clean_fnum,
        changes_summary=f"Super Admin {current_user.fnum} acknowledged revocation for {clean_fnum}."
    )
    return {
        "status": "revocation_acknowledged",
        "can_delete": True,
        "message": f"Revocation for {clean_fnum} acknowledged by Super Admin. Account can now be permanently deleted if required."
    }


# 7. PERMANENT DELETE USER RECORD (SUPER ADMIN ONLY + REQUIRES ACKNOWLEDGMENT IF BLOCKED/RECOMMENDED)
@router.delete("/users/{fnum:path}/permanent-delete")
def permanent_delete_user(
    fnum: str,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user)
    user_role = (current_user.role or "").strip().upper()
    is_super_admin = user_role == "SUPER_ADMIN" or "A/2408" in (current_user.fnum or "").upper()
    if not is_super_admin:
        raise HTTPException(
            status_code=403,
            detail="Security Restriction: Only Super Admins can permanently purge records."
        )

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {clean_fnum} not found.")

    perms = _parse_perms_dict(target_user)
    rec = perms.get("_revocation_recommendation") or {}
    if rec.get("status") == "PENDING_SUPER_ADMIN_ACK":
        raise HTTPException(
            status_code=409,
            detail="Pending Revocation Recommendation: Please acknowledge the regional revocation recommendation via /acknowledge-revocation before permanently deleting this account."
        )

    from routers.account_activity_history import save_deleted_account_snapshot
    save_deleted_account_snapshot(db, target_user, current_user.fnum)

    db.delete(target_user)
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="DELETE",
        module="USER_ACCOUNTS",
        target_id=clean_fnum,
        changes_summary=f"Super Admin {current_user.fnum} permanently deleted account {clean_fnum}."
    )
    return {"status": "success", "message": f"Record {clean_fnum} permanently purged."}


# 8. FORCE PASSWORD RESET
@router.put("/users/{fnum:path}/force-password")
def force_password_reset(
    fnum: str,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS
    if (current_user.role or "").strip().upper() != "SUPER_ADMIN":
        raise HTTPException(status_code=403, detail="Security Restriction: Only Super Admins can force password resets.")

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {clean_fnum} not found.")

    new_password = payload.get("new_password")
    if not new_password or len(new_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    from passlib.context import CryptContext
    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
    target_user.hashed_password = pwd_context.hash(new_password)
    
    append_user_audit_event(target_user, "PASSWORD_RESET", current_user.fnum, "Administrative force password reset executed.")
    
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="FORCE_PASSWORD_RESET",
        module="PASSWORD_RESETS",
        target_id=clean_fnum,
        changes_summary=f"Super Admin {current_user.fnum} forced password reset for user {clean_fnum} ({target_user.name}).",
    )

    return {"status": "success", "message": f"Password successfully updated for {clean_fnum}."}

# 9. SYSTEM LOCKDOWN STATUS & MAINTENANCE TOGGLE
@router.get("/lockdown/status")
def get_lockdown_status(db: Session = Depends(get_db), current_user: models.Users = Depends(get_current_user)):
    try:
        ConfigModel = getattr(models, 'SystemConfig', None)
        if not ConfigModel:
            return {"system_lockdown": False, "active_regions": [], "active_stations": []}
            
        active_locks = db.query(ConfigModel).filter(ConfigModel.config_key.like("LOCKDOWN_%")).all()
        
        system_down = any(l.config_key == 'LOCKDOWN_SYSTEM' and l.config_value == 'ACTIVE' for l in active_locks)
        regions = [l.config_key.replace('LOCKDOWN_REGION_', '') for l in active_locks if l.config_key.startswith('LOCKDOWN_REGION_') and l.config_value == 'ACTIVE']
        stations = [l.config_key.replace('LOCKDOWN_STATION_', '') for l in active_locks if l.config_key.startswith('LOCKDOWN_STATION_') and l.config_value == 'ACTIVE']
        
        return {
            "system_lockdown": system_down, 
            "active_regions": regions, 
            "active_stations": stations
        }
    except Exception:
        return {"system_lockdown": False, "active_regions": [], "active_stations": []}

@router.post("/toggle-maintenance")
def toggle_maintenance(
    payload: dict = Body(...), 
    db: Session = Depends(get_db), 
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS
    if (current_user.role or "").strip().upper() != "SUPER_ADMIN":
        raise HTTPException(status_code=403, detail="Security Restriction: Only Super Admins can manage system lockdowns.")
    
    lockdown_type = payload.get("lockdown_type", "SYSTEM").upper()
    target_name = payload.get("target_name", "GLOBAL").upper()
    reason = payload.get("reason", "Command Maintenance")

    ConfigModel = getattr(models, 'SystemConfig', None)
    if not ConfigModel:
        raise HTTPException(status_code=500, detail="System Config database model not configured.")

    config_key = f"LOCKDOWN_{lockdown_type}" if lockdown_type == "SYSTEM" else f"LOCKDOWN_{lockdown_type}_{target_name}"

    try:
        existing = db.query(ConfigModel).filter(ConfigModel.config_key == config_key).first()

        action_performed = ""
        if existing and existing.config_value == 'ACTIVE':
            db.delete(existing)
            action_performed = "LIFTED"
        else:
            new_lock = ConfigModel(config_key=config_key, config_value="ACTIVE")
            db.merge(new_lock)
            action_performed = "ACTIVATED"

        db.commit()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="SYSTEM_LOCKDOWN",
            target_id=config_key,
            changes_summary=f"Super Admin {current_user.fnum} {action_performed} lockdown for [{lockdown_type}: {target_name}]. Reason: {reason}."
        )

        return {"status": "success", "message": f"Command lockdown successfully {action_performed.lower()}."}

    except Exception as e:
        db.rollback()
        print(f"❌ DATABASE ERROR in toggle_maintenance: {str(e)}")
        raise HTTPException(
            status_code=500, 
            detail="A secure database error occurred while updating system lockdown status. Please try again."
        )


# 10. USER HEARTBEAT & ONLINE STATUS
@router.post("/users/heartbeat")
@router.post("/users/heartbeat/")
def heartbeat(db: Session = Depends(get_db), current_user: models.Users = Depends(get_current_user)):
    try:
        eat_tz = pytz.timezone('Africa/Nairobi')
        current_user.last_active_at = datetime.now(eat_tz).replace(tzinfo=None)
        db.commit()

        from app.core import security
        new_token = security.create_access_token(data={"sub": current_user.fnum})
        return {
            "status": "alive",
            "access_token": new_token,
            "new_token": new_token,
            "token_type": "bearer",
        }
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/users/online")
def get_online_users(db: Session = Depends(get_db), current_user: models.Users = Depends(get_current_user)):
    eat_tz = pytz.timezone('Africa/Nairobi')
    threshold = datetime.now(eat_tz).replace(tzinfo=None) - timedelta(minutes=2)
    active_users = db.query(models.Users).filter(models.Users.is_approved == True, models.Users.last_active_at >= threshold).all()
    return [{"fnum": u.fnum, "name": u.name, "station": u.station, "profile_photo_path": u.profile_photo_path} for u in active_users]


# ==========================================
# 11. HR MODIFICATION & TRANSFER REQUESTS (GET & POST)
# ==========================================
@router.get("/requests")
@router.get("/transfer-requests")
def get_admin_transfer_requests(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Clearance Denied: You lack administrative delegation to view transfer requests."
        )

    try:
        TransferModel = getattr(models, 'Modification_Requests', getattr(models, 'HR_Requests', getattr(models, 'Transfer_Requests', None)))
        
        if not TransferModel:
            return [] 

        query = db.query(TransferModel)

        user_role = (current_user.role or "").strip().upper()
        is_god_mode = user_role == "SUPER_ADMIN" or check_master_clearance(current_user)

        if not is_god_mode and not delegation["is_global"]:
            user_pos = (current_user.position or "").upper()
            is_regional = user_role in ["REGIONAL_ADMIN", "RPC"] or "RPC" in user_pos

            if is_regional and current_user.region:
                query = query.filter(
                    or_(
                        func.upper(TransferModel.requested_region) == func.upper(current_user.region),
                        func.upper(TransferModel.fnum) == func.upper(current_user.fnum)
                    )
                )
            elif current_user.station:
                query = query.filter(
                    or_(
                        func.upper(TransferModel.requested_station) == func.upper(current_user.station),
                        func.upper(TransferModel.fnum) == func.upper(current_user.fnum)
                    )
                )

        requests = query.order_by(TransferModel.id.desc()).all()

        fnums = []
        for req in requests:
            f = (getattr(req, "fnum", None) or getattr(req, "requested_fnum", "")).strip().upper()
            if f:
                fnums.append(f)

        users_map = {}
        if fnums:
            matched_users = db.query(models.Users).filter(func.upper(models.Users.fnum).in_(fnums)).all()
            users_map = {u.fnum.strip().upper(): u for u in matched_users if u and u.fnum}

        formatted_requests = []
        for req in requests:
            target_fnum = (getattr(req, "fnum", None) or getattr(req, "requested_fnum", "")).strip().upper()
            usr = users_map.get(target_fnum)

            rank = usr.rank if (usr and usr.rank) else (getattr(req, "requested_rank", None) or "UNKNOWN")
            name = usr.name if (usr and usr.name) else (getattr(req, "requested_name", None) or f"OFFICER {target_fnum}")

            u_perms = _parse_perms_dict(usr) if usr else {}
            trail_match = next(
                (t for t in u_perms.get("_transfer_history", []) if t.get("request_id") == req.id),
                None,
            )

            prev_station = (
                (trail_match.get("previous_station") if trail_match else None)
                or getattr(req, "previous_station", None)
                or getattr(req, "current_station", None)
                or (usr.station if (usr and usr.station) else "UNRECORDED")
            )
            prev_region = (
                (trail_match.get("previous_region") if trail_match else None)
                or getattr(req, "previous_region", None)
                or getattr(req, "current_region", None)
                or (usr.region if (usr and usr.region) else "UNRECORDED")
            )

            req_dict = {
                "id": req.id,
                "fnum": target_fnum,
                "requested_fnum": target_fnum,
                "requested_rank": rank,
                "requested_name": f"{rank} {name}".strip(),
                "current_station": prev_station,
                "previous_station": prev_station,
                "current_region": prev_region,
                "previous_region": prev_region,
                "requested_station": getattr(req, "requested_station", "UNRECORDED"),
                "requested_region": getattr(req, "requested_region", "UNRECORDED"),
                "status": getattr(req, "status", "PENDING"),
                "created_at": getattr(req, "created_at", None),
            }

            formatted_requests.append(req_dict)

        return formatted_requests

    except Exception as e:
        print(f"❌ CRITICAL ERROR in get_admin_transfer_requests: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Database fetch failed: {str(e)}")


@router.post("/requests")
@router.post("/transfer-requests")
def create_admin_transfer_request(
    payload: dict = Body(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Clearance Denied: You lack administrative delegation to submit requests."
        )

    try:
        TransferModel = getattr(models, 'Modification_Requests', getattr(models, 'HR_Requests', getattr(models, 'Transfer_Requests', None)))
        if not TransferModel:
            raise HTTPException(status_code=500, detail="Transfer model not configured.")

        target_fnum = payload.get("fnum", current_user.fnum)
        target_user = db.query(models.Users).filter(func.upper(models.Users.fnum) == func.upper(target_fnum)).first()

        new_req = TransferModel(
            fnum=target_fnum,
            requested_fnum=target_fnum,
            requested_rank=payload.get("requested_rank", target_user.rank if target_user else current_user.rank),
            requested_name=payload.get("requested_name", target_user.name if target_user else current_user.name),
            requested_station=payload.get("requested_station"),
            requested_region=payload.get("requested_region"),
            status="PENDING"
        )
        if target_user:
            for col, val in (
                ("current_station", target_user.station),
                ("previous_station", target_user.station),
                ("current_region", target_user.region),
                ("previous_region", target_user.region),
                ("current_rank", target_user.rank),
                ("previous_rank", target_user.rank),
            ):
                if hasattr(new_req, col) and not getattr(new_req, col, None):
                    setattr(new_req, col, val)
        db.add(new_req)
        db.commit()
        db.refresh(new_req)

        # 🟢 Send Email Notification to Admins regarding the new HR transfer request
        admin_emails = [u[0] for u in db.query(models.Users.email).filter(
            models.Users.is_approved == True,
            models.Users.role.in_(['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN'])
        ).all() if u[0] and "@" in u[0]]
        
        if admin_emails:
            subject = f"🚨 NEW HR TRANSFER PENDING: {target_fnum}"
            html_body = f"""
            <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #cbd5e1; border-radius: 8px;">
                <h2 style="color: #2563eb; margin-top: 0;">New HR Transfer Request</h2>
                <p>Officer <strong>{target_fnum}</strong> has requested a transfer to <strong>{payload.get('requested_station')} ({payload.get('requested_region')})</strong>.</p>
                <p>Please review and authorize in the Admin Dashboard.</p>
            </div>
            """
            # NATIVE FASTAPI ASYNC QUEUE - SAFE
            background_tasks.add_task(send_email_notification, admin_emails, subject, html_body)

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="CREATE",
            module="ADMIN_APPROVALS",
            target_id=f"TRANSFER_REQ_{new_req.id}",
            changes_summary=f"{current_user.fnum} submitted a new transfer/HR request for {target_fnum}."
        )

        return {"status": "success", "message": "Request submitted successfully.", "id": new_req.id}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to submit request: {str(e)}")


# 12. APPROVE / CLEAR HR TRANSFER REQUEST
@router.patch("/transfer-requests/{request_id}/approve")
@router.put("/transfer-requests/{request_id}/approve")
def approve_hr_transfer_request(
    request_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS
    delegation = verify_admin_delegation(current_user, db)
    actor_tier = get_command_tier(current_user)
    
    if not delegation["is_admin"] and actor_tier < 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Clearance Denied: You lack command authorization to approve transfers."
        )

    try:
        TransferModel = getattr(models, 'Modification_Requests', getattr(models, 'HR_Requests', getattr(models, 'Transfer_Requests', None)))
        if not TransferModel:
            raise HTTPException(status_code=500, detail="System model for transfers is unavailable.")

        target_request = db.query(TransferModel).filter(TransferModel.id == request_id).first()
        
        if not target_request:
            raise HTTPException(status_code=404, detail="Transfer request not found or already purged.")

        target_request.status = "APPROVED"
        target_request.reviewed_by = f"{current_user.rank} {current_user.name} ({current_user.fnum})"
        target_request.reviewed_at = datetime.now(pytz.timezone('Africa/Nairobi')).replace(tzinfo=None)
        
        # 🟢 DYNAMIC TRANSFER RECOGNITION: Update officer's active station and region globally upon approval
        target_fnum_val = (getattr(target_request, "fnum", None) or getattr(target_request, "requested_fnum", "")).strip().upper()
        target_officer = db.query(models.Users).filter(
            func.upper(models.Users.fnum) == target_fnum_val
        ).first()

        if target_officer:
            old_station = target_officer.station or "UNRECORDED"
            old_region = target_officer.region or "UNRECORDED"
            old_division = getattr(target_officer, "division", None) or "UNRECORDED"
            old_rank = target_officer.rank or "UNRECORDED"

            for col, val in (
                ("previous_station", old_station),
                ("current_station", old_station),
                ("previous_region", old_region),
                ("current_region", old_region),
                ("previous_division", old_division),
                ("previous_rank", old_rank),
            ):
                if hasattr(target_request, col):
                    setattr(target_request, col, val)

            target_officer.station = target_request.requested_station
            target_officer.region = target_request.requested_region

            u_perms = _parse_perms_dict(target_officer)
            transfer_trail = u_perms.get("_transfer_history", [])
            if not isinstance(transfer_trail, list):
                transfer_trail = []
            transfer_trail.insert(0, {
                "request_id": request_id,
                "transferred_at": datetime.now(pytz.timezone("Africa/Nairobi")).isoformat(),
                "approved_by": f"{current_user.rank} {current_user.name} ({current_user.fnum})",
                "previous_rank": old_rank,
                "new_rank": target_officer.rank or old_rank,
                "previous_station": old_station,
                "new_station": target_officer.station,
                "previous_region": old_region,
                "new_region": target_officer.region,
                "previous_division": old_division,
                "new_division": getattr(target_officer, "division", None) or old_division,
            })
            u_perms["_transfer_history"] = transfer_trail
            target_officer.permissions = u_perms

            append_user_audit_event(
                target_officer,
                "STATION_TRANSFER_EXECUTED",
                current_user.fnum,
                f"Transferred dynamically from {old_station} ({old_region}) to {target_officer.station} ({target_officer.region}) by authorized command."
            )
            flag_modified(target_officer, "permissions")

            
            # Send notification to the transferred user
            if target_officer.email:
                subject = "✅ HR Transfer Request Approved"
                html_body = f"""
                <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #cbd5e1; border-radius: 8px;">
                    <h2 style="color: #16a34a; margin-top: 0;">Transfer Authorized</h2>
                    <p>Dear {target_officer.name},</p>
                    <p>Your HR transfer request to <strong>{target_request.requested_station} ({target_request.requested_region})</strong> has been <strong>APPROVED</strong>.</p>
                    <p>Your system profile has been dynamically updated.</p>
                </div>
                """
                # NATIVE FASTAPI ASYNC QUEUE - SAFE
                background_tasks.add_task(send_email_notification, [target_officer.email], subject, html_body)

        db.commit()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="ADMIN_APPROVALS",
            target_id=f"TRANSFER_REQ_{request_id}",
            changes_summary=f"Command authority {current_user.fnum} explicitly approved transfer request #{request_id} for officer {target_fnum_val}."
        )

        return {"status": "success", "message": f"Transfer request #{request_id} successfully authorized and cleared."}

    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to authorize transfer request: {str(e)}")


# 13. PENDING PASSWORD RESET REQUESTS
@router.get("/reset-requests")
def get_pending_password_resets(
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, 
            detail="Clearance Denied: You lack administrative delegation to view reset requests."
        )

    try:
        ResetModel = getattr(models, 'Password_Reset_Requests', getattr(models, 'PasswordResetRequests', None))
        
        if not ResetModel:
            return []

        query = db.query(ResetModel).filter(func.upper(ResetModel.status) == "PENDING")

        if not delegation["is_global"]:
            user_role = (current_user.role or "").upper()
            user_pos = (current_user.position or "").upper()
            is_regional = user_role in ["REGIONAL_ADMIN", "RPC"] or "RPC" in user_pos

            if is_regional and current_user.region:
                query = query.filter(func.upper(ResetModel.region) == func.upper(current_user.region))
            elif current_user.station:
                query = query.filter(func.upper(ResetModel.station) == func.upper(current_user.station))

        requests = query.order_by(ResetModel.id.desc()).all()

        return requests

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database fetch failed: {str(e)}")


# ==========================================================
# 14.5 EXECUTE PASSWORD RESET FROM REQUEST (WITH TEMPORARY KEY & 24HR EXPIRY)
# ==========================================================
@router.post("/execute-reset/{request_id}")
def execute_password_reset_from_request(
    request_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    import secrets
    import string
    
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS

    # 🟢 1. STRICT HIERARCHICAL CLEARANCE CHECK (Super Admin, RPC, Deputy RPC, Regional Admin)
    user_role = (current_user.role or "").strip().upper()
    user_pos = (current_user.position or "").strip().upper()
    
    allowed_roles = ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "RPC", "REGIONAL_ADMIN"]
    is_authorized = (
        user_role in allowed_roles or 
        "RPC" in user_pos or 
        "DEPUTY RPC" in user_pos or 
        "REGIONAL ADMIN" in user_pos
    )
    
    if not is_authorized:
        raise HTTPException(
            status_code=403, 
            detail="Security Restriction: Password resets can only be executed by Super Admins, RPCs, Deputy RPCs, or Regional Admins."
        )

    ResetModel = getattr(models, 'Password_Reset_Requests', getattr(models, 'PasswordResetRequests', None))
    if not ResetModel:
        raise HTTPException(status_code=500, detail="System model for password resets is unavailable.")

    # Dynamically find the primary key (id or sn)
    pk_col = getattr(ResetModel, 'id', getattr(ResetModel, 'sn', None))
    if pk_col is None:
         raise HTTPException(status_code=500, detail="Primary key column not found on ResetModel.")

    target_request = db.query(ResetModel).filter(pk_col == request_id).first()
    if not target_request:
        raise HTTPException(status_code=404, detail="Password reset request not found in the database.")

    target_fnum = target_request.fnum.strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == target_fnum).first()
    
    if not target_user:
        raise HTTPException(status_code=404, detail=f"User {target_fnum} not found in the system.")

    # 2. Generate a highly secure random temporary password
    alphabet = string.ascii_letters + string.digits
    temp_password = "UPF-" + "".join(secrets.choice(alphabet) for i in range(8))

    # 3. Hash the new temporary password and apply it
    from passlib.context import CryptContext
    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
    target_user.hashed_password = pwd_context.hash(temp_password)
    
    # 🟢 4. Set 24-Hour Expiry Timestamp (East Africa Time / UTC aware handling)
    eat_tz = pytz.timezone('Africa/Nairobi')
    expiry_time = datetime.now(eat_tz).replace(tzinfo=None) + timedelta(hours=24)
    
    if hasattr(target_user, 'temp_password_expires_at'):
        target_user.temp_password_expires_at = expiry_time
    
    # 5. Update the request status to clear it from the dashboard
    target_request.status = "CLEARED"
    
    append_user_audit_event(
        target_user, 
        "PASSWORD_RESET", 
        current_user.fnum, 
        f"Password reset executed via dashboard request #{request_id} by {current_user.rank} {current_user.name} ({current_user.fnum}). Temporary credential expires at {expiry_time.strftime('%Y-%m-%d %H:%M')} EAT."
    )
    
    db.commit()

    # 6. Dispatch the temporary password to the user's email
    if target_user.email and "@" in target_user.email:
        subject = "🔐 UPF System: Temporary Password Reset"
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #cbd5e1; border-radius: 8px; max-width: 600px;">
            <h2 style="color: #1e3a8a; margin-top: 0;">Password Reset Completed</h2>
            <p>Dear {target_user.name},</p>
            <p>Your password reset request has been processed and authorized by Command Administration.</p>
            <div style="background-color: #f1f5f9; padding: 15px; border-radius: 6px; margin: 20px 0; border-left: 4px solid #ef4444;">
                <p style="margin: 0; font-size: 14px; color: #475569; text-transform: uppercase; font-weight: bold;">Your Temporary Password:</p>
                <p style="margin: 5px 0 0 0; font-size: 24px; font-family: monospace; font-weight: bold; color: #b91c1c;">{temp_password}</p>
                <p style="margin: 10px 0 0 0; font-size: 12px; color: #b91c1c;"><strong>Notice:</strong> This temporary key expires in exactly 24 hours ({expiry_time.strftime('%Y-%m-%d %H:%M')} EAT).</p>
            </div>
            <p style="color: #475569; font-size: 13px;"><strong>Immediate Action Required:</strong> Please log in using this temporary password and immediately navigate to your Profile to create a new permanent password.</p>
        </div>
        """
        background_tasks.add_task(send_email_notification, [target_user.email], subject, html_body)
    
    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="ADMIN_APPROVALS",
        target_id=f"RESET_REQ_{request_id}",
        changes_summary=f"{current_user.fnum} executed password reset and cleared request for officer {target_fnum}."
    )

    # 🟢 7. RETURN TEMPORARY PASSWORD TO THE FRONTEND COMMANDER CONSOLE
    return {
        "status": "success", 
        "temporary_password": temp_password,
        "expires_at": expiry_time.strftime("%Y-%m-%d %H:%M:%S"),
        "message": f"Password reset successfully for {target_fnum}. Temporary credential generated (Valid for 24 hours)."
    }

# ==========================================================
# 15A. THE DUTY: CORE AUTONOMOUS DISPATCH ENGINE
# ==========================================================
async def execute_core_dispatch(brief_type: str, origin_note: str, actor_fnum: str, db: Session, logs_db: Session):
    from sqlalchemy.exc import OperationalError
    import time

    max_retries = 3
    high_command_users = None
    
    for attempt in range(max_retries):
        try:
            high_command_users = db.query(models.Users.email).filter(
                models.Users.is_approved == True,
                models.Users.email.isnot(None),
                models.Users.role != 'REVOKED',
                or_(
                    models.Users.role.in_(['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN', 'RPC']),
                    func.upper(models.Users.position).like('%KMP COMMANDER%'),
                    func.upper(models.Users.position).like('%DEPUTY KMP COMMANDER%')
                )
            ).all()
            break
        except OperationalError as e:
            if attempt == max_retries - 1:
                print(f"❌ Dispatch Engine Failed: {e}")
                return
            db.rollback()
            time.sleep(1)

    if not high_command_users:
        return

    target_emails = [u[0] for u in high_command_users if u and u[0] and "@" in u[0]]
    
    subject = f"TACTICAL ALERT: {brief_type.replace('_', ' ')} REPORT" if brief_type != "ALL" else "Weekly Command Briefing & Situation Report"
    html_body = f"""
    <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
        <h2 style="color: #1e3a8a; margin-top: 0;">{subject}</h2>
        <p>This tactical dispatch was executed by the KMP Centralised Security Data Management System.</p>
        <div style="background-color: #f8fafc; padding: 15px; border-radius: 6px; margin: 15px 0;">
            <p><strong>Briefing Focus:</strong> {brief_type}</p>
            <p><strong>Dispatch Origin:</strong> {origin_note}</p>
            <p><strong>Timestamp:</strong> {datetime.now(pytz.timezone("Africa/Nairobi")).strftime("%Y-%m-%d %H:%M:%S EAT")}</p>
        </div>
        <p>Log in to the administrative dashboard to review the full operational metrics.</p>
    </div>
    """

    # We await the async email sender directly
    await send_email_notification(target_emails, subject, html_body)

    try:
        record_neon_activity(
            logs_db=logs_db,
            fnum=actor_fnum,
            action_type="DISPATCH",
            module="TACTICAL_BRIEFING",
            target_id="EMAIL_SITREP",
            changes_summary=f"Tactical briefings ({brief_type}) compiled and dispatched successfully. Origin: {origin_note}."
        )
    except OperationalError:
        logs_db.rollback()


# ==========================================================
# 15B. THE MANUAL OVERRIDE ROUTE (For Dashboard Buttons)
# ==========================================================
@router.post("/trigger-briefs")
def trigger_tactical_briefs(
    background_tasks: BackgroundTasks,
    payload: Optional[dict] = Body(None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    brief_type = (payload.get("brief_type") or payload.get("briefType") or "ALL") if payload else "ALL"
    origin_note = f"Manually triggered by {current_user.fnum} {current_user.rank} {current_user.name}"
    
    # Hand off the duty to the core engine via FastAPI's background tasks
    background_tasks.add_task(execute_core_dispatch, brief_type, origin_note, current_user.fnum, db, logs_db)

    return {
        "status": "success",
        "message": f"Tactical briefings ({brief_type}) dispatch sequence initiated."
    }


# ==========================================================
# 15C. THE AUTONOMOUS CRON SCHEDULER
# ==========================================================
def automated_monday_dispatch_job():
    """This function is executed by the internal scheduler, fulfilling the system's duty autonomously."""
    from app import database as db_module

    SessionLocal = db_module.SessionLocal
    LogsSessionLocal = getattr(db_module, "SessionLocalLogs", SessionLocal)

    db = SessionLocal()
    logs_db = LogsSessionLocal()

    try:
        # APScheduler runs synchronously, so we must invoke the async event loop to run the dispatch
        asyncio.run(execute_core_dispatch(
            brief_type="ALL",
            origin_note="Automated System Duty: Weekly Monday Dispatch",
            actor_fnum="SYSTEM_CRON",
            db=db,
            logs_db=logs_db
        ))
    finally:
        db.close()
        logs_db.close()

# 🟢 Initialize the background duty scheduler immediately when the server boots
try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    
    scheduler = BackgroundScheduler()
    # Runs the duty autonomously every Monday at 06:00 AM EAT
    scheduler.add_job(
        automated_monday_dispatch_job, 
        CronTrigger(day_of_week='mon', hour=6, minute=0, timezone='Africa/Nairobi')
    )
    scheduler.start()
    print("✅ Autonomous Monday Dispatch Duty initialized and active.")
except Exception as e:
    print(f"❌ Failed to initialize Autonomous Dispatch Duty: {e}")

# ==========================================================
# 16. COMMANDER ABSENCE & LEAVE BROADCAST ROUTE
# ==========================================
@router.get("/commander-status")
def get_commander_status(current_user: models.Users = Depends(get_current_user)):
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}
    
    return {
        "is_away": perms.get("manual_delegation", False),
        "absence_reason": perms.get("absence_reason", ""),
        "delegatee_fnum": perms.get("delegatee_fnum", ""),
        "delegation_start": perms.get("delegation_start", ""),
        "delegation_end": perms.get("delegation_end", "")
    }

@router.post("/set-commander-status")
def set_commander_status(
    payload: dict = Body(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    enforce_mutation_clearance(current_user) # 🟢 NO OBSERVERS
    perms = current_user.permissions or {}
    if isinstance(perms, str):
        try: perms = json.loads(perms)
        except Exception: perms = {}
    
    is_away = payload.get("is_away", False)
    absence_reason = payload.get("absence_reason", "Annual Leave")
    delegatee_fnum = payload.get("delegatee_fnum", "").strip().upper()
    start_date = payload.get("delegation_start", "")
    end_date = payload.get("delegation_end", "")
    
    old_delegatee_fnum = perms.get("delegatee_fnum")
    
    perms["manual_delegation"] = is_away
    perms["absence_reason"] = absence_reason if is_away else None
    perms["delegatee_fnum"] = delegatee_fnum if is_away else None
    perms["delegation_start"] = start_date if is_away else None
    perms["delegation_end"] = end_date if is_away else None
    current_user.permissions = perms
    
    status_text = f"Away ({absence_reason})" if is_away else "Active (Normal Command)"
    audit_detail = f"Command absence status set to {status_text}."
    
    delegatee = None
    if is_away and delegatee_fnum:
        delegatee = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == delegatee_fnum).first()
        if not delegatee:
            raise HTTPException(status_code=404, detail=f"Delegatee Officer {delegatee_fnum} not found.")
            
        del_perms = delegatee.permissions or {}
        if isinstance(del_perms, str):
            try: del_perms = json.loads(del_perms)
            except Exception: del_perms = {}
            
        if "_pre_delegation_snapshot" not in del_perms:
            del_perms["_pre_delegation_snapshot"] = {k: v for k, v in del_perms.items()}

        del_perms["acting_for_fnum"] = current_user.fnum
        del_perms["can_approve"] = True
        del_perms["global_open"] = True  
        delegatee.permissions = del_perms
        
        audit_detail += f" Delegated command authority to {delegatee.rank} {delegatee.name} ({delegatee_fnum}) from {start_date} to {end_date}."
        
        append_user_audit_event(
            delegatee, 
            "COMMAND_DELEGATION_RECEIVED", 
            current_user.fnum, 
            f"Granted acting command powers for {current_user.fnum} ({absence_reason}) from {start_date} to {end_date}."
        )

    if not is_away and old_delegatee_fnum:
        delegatee = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == old_delegatee_fnum).first()
        if delegatee:
            del_perms = delegatee.permissions or {}
            if isinstance(del_perms, str):
                try: del_perms = json.loads(del_perms)
                except Exception: del_perms = {}
            
            snapshot = del_perms.pop("_pre_delegation_snapshot", None)
            if snapshot:
                delegatee.permissions = snapshot
            else:
                del_perms.pop("acting_for_fnum", None)
                del_perms["can_approve"] = False
                delegatee.permissions = del_perms

            append_user_audit_event(
                delegatee, 
                "COMMAND_DELEGATION_REVOKED", 
                current_user.fnum, 
                "Acting command powers and temporary delegations have been revoked and restored to baseline."
            )
        audit_detail = "Officer resumed active command. Delegation privileges revoked and delegatee restored."

    append_user_audit_event(current_user, "COMMAND_STATUS_UPDATED", current_user.fnum, audit_detail)
    db.commit()
    
    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="COMMAND_DELEGATION",
        target_id=current_user.fnum,
        changes_summary=audit_detail
    )
    
    if delegatee:
        # 🟢 FIX: Cleaned up empty async loop overhead completely
        pass
    
    return {
        "status": "success",
        "manual_delegation": is_away,
        "absence_reason": perms.get("absence_reason"),
        "delegatee_fnum": delegatee_fnum,
        "message": f"Command status broadcast updated successfully: {status_text}."
    }

def get_station_and_subordinate_posts(db: Session, station: Optional[str], region: Optional[str] = None) -> set:
    """Returns the user's own station plus any sub-stations/police posts under it from Establishments."""
    clean_stn = str(station or "").strip().upper()
    clean_reg = str(region or "").strip().upper()
    if not clean_stn:
        return set()

    allowed = {clean_stn}
    EstModel = getattr(models, "Establishments", None)
    if EstModel:
        q = db.query(EstModel).filter(
            or_(
                func.upper(EstModel.station) == clean_stn,
                func.upper(EstModel.division) == clean_stn,
            )
        )
        if clean_reg:
            q = q.filter(func.upper(EstModel.region) == clean_reg)

        for row in q.all():
            for field in (row.station, row.sub_station, row.post):
                val = str(field or "").strip().upper()
                if val and val not in ("N/A", "NONE", "NIL", "HQ"):
                    allowed.add(val)

    return allowed

# ==========================================================
# 17. CHARGE OFFICE PROVISIONING (HIERARCHICAL SCOPE + OC IMPRINT)
# ==========================================================
def get_charge_office_provisioning_scope(current_user: models.Users, db: Session) -> Dict[str, Any]:
    role = str(current_user.role or "").strip().upper()
    pos = str(current_user.position or "").strip().upper()
    user_reg = str(current_user.region or "").strip().upper()
    user_div = str(current_user.division or current_user.station or "").strip().upper()
    user_stn = str(current_user.station or "").strip().upper()

    # Only Super Admins or HQ-stationed Command can provision across all regions
    is_hq_global = (
        role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        or (
            user_reg in ["KMP HEADQUARTERS", "POLICE HEADQUARTERS"]
            and (role in ["ADMIN", "SYSTEM_MANAGER"] or "KMP COMMANDER" in pos or "KMP ADMIN" in pos)
        )
    )
    if is_hq_global:
        return {"allowed": True, "scope": "GLOBAL", "region": None, "division": None, "station": None}

    is_regional_authority = (
        role in ["RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "REGIONAL_HR", "SYSTEM_MANAGER", "ASSISTANT_SYSTEM_MANAGER"]
        or any(
            k in pos
            for k in (
                "RPC",
                "DEPUTY RPC",
                "D/RPC",
                "DEP RPC",
                "REGIONAL HR",
                "REGIONAL HUMAN RESOURCE",
                "REGIONAL ADMIN",
            )
        )
    )
    if is_regional_authority and user_reg:
        return {"allowed": True, "scope": "REGIONAL", "region": user_reg, "division": None, "station": None}


    is_division_authority = (
        role in ["DPC", "DIVISION_ADMIN", "OC_CID"]
        or any(
            k in pos
            for k in (
                "DPC",
                "DIVISION COMMANDER",
                "DIV COMDR",
                "OC CID",
                "O/C CID",
                "OC DIV",
                "OC DIVISION",
            )
        )
        or (
            any(k in pos for k in ("OC STATION", "OC/STATION", "O/C STATION"))
            and bool(user_div)
            and user_div == user_stn
        )
    )
    if is_division_authority and (user_div or user_stn):
        return {
            "allowed": True,
            "scope": "DIVISION",
            "region": user_reg,
            "division": user_div or user_stn,
            "station": user_stn,
        }

    is_station_or_post_oc = (
        role in ["STATION_ADMIN", "OC"]
        or any(
            k in pos
            for k in (
                "OC STATION",
                "OC/STATION",
                "O/C STATION",
                "OC POST",
                "OC/POST",
                "O/C POST",
                "OFFICER IN CHARGE",
            )
        )
        or bool(re.search(r"\b(OC|O/C)\b", pos))
    )
    if is_station_or_post_oc and user_stn:
        return {
            "allowed": True,
            "scope": "STATION",
            "region": user_reg,
            "division": user_div,
            "station": user_stn,
        }

    return {"allowed": False, "scope": "NONE", "region": user_reg, "division": user_div, "station": user_stn}


@router.get("/charge-office-stations")
def list_all_charge_office_eligible_stations(
    region: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Returns eligible main stations, smaller stations, and police posts grouped by region
    strictly within the caller's command scope (Global, Regional, Division, or Station/Post).
    """
    scope_info = get_charge_office_provisioning_scope(current_user, db)
    if not scope_info["allowed"]:
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Only Super Admins, RPC/Deputy RPC/Regional HR, DPC/OC CID/OC Station, or Post OCs can provision Charge Office accounts.",
        )

    NominalModel = getattr(
        models,
        "NominalRoll",
        getattr(models, "Nominal_Roll", getattr(models, "nominal_roll", None)),
    )

    regions_map: Dict[str, set] = {}
    station_to_div: Dict[str, str] = {}

    def _add_pair(reg_val: Optional[str], stn_val: Optional[str], div_val: Optional[str] = None):
        r_clean = str(reg_val or "").strip().upper()
        s_clean = str(stn_val or "").strip().upper()
        d_clean = str(div_val or "").strip().upper()
        if not r_clean or not s_clean:
            return
        if s_clean in ("HQ", "HEADQUARTERS GENERAL TOTAL", "ALL", "ALL STATIONS", "N/A", "NONE"):
            return
        regions_map.setdefault(r_clean, set()).add(s_clean)
        if d_clean and s_clean not in station_to_div:
            station_to_div[s_clean] = d_clean

    # 1. Pull every distinct (region, station/post[, division]) from NominalRoll
    if NominalModel and hasattr(NominalModel, "region") and hasattr(NominalModel, "station"):
        has_div = hasattr(NominalModel, "division")
        if has_div:
            nr_rows = (
                db.query(NominalModel.region, NominalModel.station, NominalModel.division)
                .filter(NominalModel.region.isnot(None), NominalModel.station.isnot(None))
                .distinct()
                .all()
            )
            for r_val, s_val, d_val in nr_rows:
                _add_pair(r_val, s_val, d_val)
        else:
            nr_rows = (
                db.query(NominalModel.region, NominalModel.station)
                .filter(NominalModel.region.isnot(None), NominalModel.station.isnot(None))
                .distinct()
                .all()
            )
            for r_val, s_val in nr_rows:
                _add_pair(r_val, s_val)

    # 2. Merge any additional stations/posts already present in Users
    usr_rows = (
        db.query(models.Users.region, models.Users.station, models.Users.division)
        .filter(models.Users.region.isnot(None), models.Users.station.isnot(None))
        .distinct()
        .all()
    )
    for r_val, s_val, d_val in usr_rows:
        _add_pair(r_val, s_val, d_val)

    # Ensure caller's own station is always selectable if they are Division/Station scoped
    if scope_info["region"] and scope_info["station"]:
        _add_pair(scope_info["region"], scope_info["station"], scope_info["division"])

    # 3. Identify stations that already have a Charge Office account
    existing_co_rows = (
        db.query(models.Users.station, models.Users.fnum)
        .filter(
            or_(
                func.upper(models.Users.role).in_(["CHARGE_OFFICE", "STATION_CHARGE_OFFICE", "CO_DESK"]),
                func.upper(models.Users.fnum).like("CO-%"),
            )
        )
        .all()
    )
    existing_co_map = {
        str(stn or "").strip().upper(): str(fnum or "").strip().upper()
        for stn, fnum in existing_co_rows
        if stn
    }

    # 4. Apply strict hierarchical jurisdiction filter
    scope_level = scope_info["scope"]
    if scope_level == "REGIONAL":
        regions_map = {k: v for k, v in regions_map.items() if k == scope_info["region"]}
    elif scope_level == "DIVISION":
        allowed_reg = scope_info["region"]
        allowed_div = scope_info["division"]
        allowed_stn = scope_info["station"]
        filtered = {}
        for r_key, stn_set in regions_map.items():
            if allowed_reg and r_key != allowed_reg:
                continue
            matched = {
                s for s in stn_set
                if s == allowed_stn or s == allowed_div or station_to_div.get(s) == allowed_div
            }
            if matched:
                filtered[r_key] = matched
        regions_map = filtered
    elif scope_level == "STATION":
        allowed_reg = scope_info["region"]
        allowed_units = get_station_and_subordinate_posts(db, scope_info["station"], allowed_reg)
        regions_map = {allowed_reg: allowed_units} if (allowed_reg and allowed_units) else {}


    if region and region.strip().upper() not in ("ALL", "ALL REGIONS"):
        target_reg = region.strip().upper()
        regions_map = {k: v for k, v in regions_map.items() if k == target_reg}

    formatted_regions = {}
    for reg_key in sorted(regions_map.keys()):
        stns_sorted = sorted(regions_map[reg_key])
        formatted_regions[reg_key] = [
            {
                "station": stn,
                "division": station_to_div.get(stn, stn),
                "has_charge_office": stn in existing_co_map,
                "existing_fnum": existing_co_map.get(stn),
            }
            for stn in stns_sorted
        ]

    return {
        "provisioning_scope": scope_level,
        "regions": sorted(formatted_regions.keys()),
        "stations_by_region": formatted_regions,
    }


@router.get("/charge-office-oc-preview")
def preview_charge_office_oc(
    station: str = Query(...),
    region: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Previews the OC Station / OC Post from NominalRoll who will be auto-imprinted
    when creating a Charge Office account for the selected station/post.
    """
    from services.charge_office_handover import resolve_station_oc_from_nominal_roll

    oc_info = resolve_station_oc_from_nominal_roll(db, station, region)
    return {"station": station.strip().upper(), "oc_station": oc_info}


@router.post("/create-charge-office", status_code=status.HTTP_201_CREATED)
def create_charge_office_desk_account(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    enforce_mutation_clearance(current_user)
    scope_info = get_charge_office_provisioning_scope(current_user, db)
    if not scope_info["allowed"]:
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Only Super Admins, RPC/Deputy RPC/Regional HR, DPC/OC CID/OC Station, or Post OCs can provision Charge Office accounts.",
        )

    region = str(payload.get("region") or current_user.region or "").strip().upper()
    station = str(payload.get("station") or "").strip().upper()
    division = str(payload.get("division") or current_user.division or station).strip().upper()
    password = str(payload.get("password") or "").strip()

    if not region or not station:
        raise HTTPException(status_code=400, detail="Region and Station/Post are required.")
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Charge Office desk password must be at least 8 characters.")

    # Enforce strict jurisdictional boundaries
    scope_level = scope_info["scope"]
    if scope_level == "REGIONAL":
        if region != scope_info["region"]:
            raise HTTPException(
                status_code=403,
                detail=f"Jurisdiction Denied: You can only create Charge Office accounts within {scope_info['region']}.",
            )
    elif scope_level == "DIVISION":
        if region != scope_info["region"] or (
            station != scope_info["station"]
            and station != scope_info["division"]
            and division != scope_info["division"]
        ):
            raise HTTPException(
                status_code=403,
                detail=f"Jurisdiction Denied: You can only create Charge Office accounts for {scope_info['division']} Division and its subordinate stations/posts.",
            )
    elif scope_level == "STATION":
        allowed_units = get_station_and_subordinate_posts(db, scope_info["station"], scope_info["region"])
        if region != scope_info["region"] or station not in allowed_units:
            raise HTTPException(
                status_code=403,
                detail=f"Jurisdiction Denied: You can only create Charge Office accounts for {scope_info['station']} or its subordinate police posts.",
            )

    short_stn = re.sub(
        r"\b(POLICE\s+STATION|POLICE\s+POST|HEADQUARTERS|DIVISION|STATION|HQ|DIV)\b",
        "",
        station,
        flags=re.IGNORECASE,
    ).strip()
    clean_stn_slug = re.sub(r"[^A-Z0-9]+", "-", (short_stn or station).upper()).strip("-")[:14].strip("-")
    desk_fnum = f"CO-{clean_stn_slug}"

    existing = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == desk_fnum).first()
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"Charge Office desk account '{desk_fnum}' already exists for {station}.",
        )

    # Auto-imprint OC Station / OC Post from NominalRoll at account creation time
    from services.charge_office_handover import resolve_station_oc_from_nominal_roll
    imprinted_oc = resolve_station_oc_from_nominal_roll(db, station, region)

    from app.core import security
    new_desk = models.Users(
        fnum=desk_fnum,
        ipps=None,
        nin=None,
        name=f"{station} CHARGE OFFICE",
        rank="DESK",
        sex="MALE",
        region=region,
        division=division,
        station=station,
        position="CHARGE OFFICE",
        email=str(payload.get("email") or "").strip() or None,
        phone=str(payload.get("phone") or "").strip() or None,
        role="CHARGE_OFFICE",
        hashed_password=security.get_password_hash(password),
        profile_photo_path="",
        is_approved=True,
        policy_accepted=True,
        policy_accepted_at=datetime.utcnow(),
        permissions={
            "acc_home": True,
            "acc_comms": True,
            "acc_crime": True,
            "log_crime": True,
            "acc_lockup": True,
            "log_lockup": True,
            "log_daily_lockup": True,
            "acc_exhibits": True,
            "log_exhibits": True,
            "acc_stats": True,
            "log_stats": True,
            "acc_ops": True,
            "log_ops": True,
            "_imprinted_oc_station": imprinted_oc,
            "_established_by_super_admin": (current_user.role or "").strip().upper() == "SUPER_ADMIN" or "A/2408" in (current_user.fnum or "").upper(),
            "created_by": (current_user.fnum or "").strip().upper(),
            "created_by_role": (current_user.role or "").strip().upper(),
        },
    )

    oc_summary = (
        f"{imprinted_oc.get('fnum', '')} {imprinted_oc.get('rank', '')} {imprinted_oc.get('name', '')}".strip()
        if imprinted_oc.get("name") and imprinted_oc.get("name") != "UNASSIGNED OC STATION"
        else "UNASSIGNED OC STATION"
    )
    append_user_audit_event(
        new_desk,
        "CHARGE_OFFICE_PROVISIONED",
        current_user.fnum,
        f"Dedicated Charge Office desk account {desk_fnum} created for {station} ({region}) by {current_user.fnum} [{scope_level}]. Imprinted OC: {oc_summary}.",
    )

    db.add(new_desk)
    db.commit()
    db.refresh(new_desk)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="CREATE",
        module="USER_ACCOUNTS",
        target_id=desk_fnum,
        changes_summary=f"Provisioned dedicated Charge Office desk account {desk_fnum} for {station} ({region}) [{scope_level}] | Imprinted OC: {oc_summary}.",
    )

    return {
        "status": "success",
        "fnum": desk_fnum,
        "station": station,
        "division": division,
        "region": region,
        "oc_station": imprinted_oc,
        "message": f"Dedicated Charge Office account '{desk_fnum}' created and active (OC: {oc_summary}).",
    }

@router.post("/lockup-compliance-alert")
def dispatch_lockup_compliance_alerts(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    enforce_mutation_clearance(current_user)
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Command authorization required.")

    eat_tz = pytz.timezone("Africa/Nairobi")
    now_eat = datetime.now(eat_tz).replace(tzinfo=None)
    today_iso = now_eat.strftime("%Y-%m-%d")
    today_dmy = now_eat.strftime("%d/%m/%Y")

    # 1. Resolve Lockup & Communications models
    LockupModel = getattr(models, "Lockup_Matrix", getattr(models, "LockupMatrix", getattr(models, "SuspectLockup", None)))
    CommModel = getattr(models, "Admin_Communication", getattr(models, "AdminCommunication", getattr(models, "AdminCommunications", None)))
    if not LockupModel:
        raise HTTPException(status_code=500, detail="Lockup model not configured.")

    # 2. Gather all expected stations within the caller's jurisdiction
    user_q = db.query(models.Users.station, models.Users.region).filter(
        models.Users.is_approved == True,
        models.Users.role != "REVOKED",
        models.Users.station.isnot(None),
    )
    if not delegation["is_global"] and current_user.region:
        user_q = user_q.filter(func.upper(models.Users.region) == current_user.region.strip().upper())

    station_region_map = {}
    for stn, reg in user_q.distinct().all():
        s_clean = str(stn or "").strip().upper()
        r_clean = str(reg or "").strip().upper()
        if s_clean and s_clean not in ("HQ", "KMP HEADQUARTERS", "POLICE HEADQUARTERS", "NAGURU"):
            station_region_map[s_clean] = r_clean

    # 3. Find stations that HAVE logged a lock-up census today
    logged_q = db.query(LockupModel.station)
    if hasattr(LockupModel, "date"):
        logged_q = logged_q.filter(or_(LockupModel.date == today_iso, LockupModel.date == today_dmy))
    elif hasattr(LockupModel, "created_at"):
        logged_q = logged_q.filter(func.date(LockupModel.created_at) == now_eat.date())

    compliant_stations = {str(row[0] or "").strip().upper() for row in logged_q.distinct().all() if row[0]}

    # 4. Identify non-compliant stations
    missing_stations = sorted(set(station_region_map.keys()) - compliant_stations)
    if not missing_stations:
        return {
            "status": "all_compliant",
            "date": today_dmy,
            "missing_stations": [],
            "message": "All stations have logged their daily lock-up census today.",
        }

    # 5. Dispatch in-app Compliance Alerts + Emails to each missing station
    dispatched_count = 0
    for stn in missing_stations:
        reg = station_region_map[stn]
        recipients = db.query(models.Users).filter(
            models.Users.is_approved == True,
            models.Users.role != "REVOKED",
            func.upper(models.Users.station) == stn,
        ).all()

        target_fnums = [u.fnum.strip().upper() for u in recipients if u.fnum]
        target_fnums.append(f"STATION:{stn}")

        target_emails = [u.email.strip() for u in recipients if u.email and "@" in u.email]

        subject = f"⚠️ COMPLIANCE ALERT: Daily Lock-up Census Overdue ({stn} — {today_dmy})"
        html_body = (
            f"<div style='font-family: Arial, sans-serif; padding: 16px; border-left: 4px solid #dc2626; background: #fef2f2;'>"
            f"<h3 style='color: #b91c1c; margin-top: 0;'>Daily Lock-up Census Compliance Notice</h3>"
            f"<p><strong>{stn} ({reg})</strong> has not logged its Daily Lock-up Matrix census for <strong>{today_dmy}</strong>.</p>"
            f"<p>Please submit the current suspect lock-up count immediately via the <strong>Daily Lock-up Matrix</strong> module.</p>"
            f"</div>"
        )

        if CommModel and target_fnums:
            db.add(CommModel(
                msg_ref=f"UPF/LOCKUP-COMP/{now_eat.strftime('%Y%m%d%H%M%S')}-{dispatched_count + 1}",
                sender_fnum=current_user.fnum,
                sender_name=f"{current_user.fnum}, {current_user.rank or ''}, {current_user.name}",
                target_audience="SPECIFIC_USER",
                target_region=reg,
                target_fnum=",".join(sorted(set(target_fnums))),
                message_type="COMPLIANCE_ALERT",
                subject=subject,
                message=html_body,
                created_at=now_eat,
            ))
            dispatched_count += 1

        if target_emails:
            background_tasks.add_task(send_email_notification, sorted(set(target_emails)), subject, html_body)

    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="DISPATCH",
        module="LOCKUP_COMPLIANCE",
        target_id=today_iso,
        changes_summary=f"Dispatched lock-up compliance alerts to {len(missing_stations)} non-compliant stations: {', '.join(missing_stations)}.",
    )

    return {
        "status": "success",
        "date": today_dmy,
        "missing_count": len(missing_stations),
        "missing_stations": missing_stations,
        "alerts_dispatched": dispatched_count,
    }
