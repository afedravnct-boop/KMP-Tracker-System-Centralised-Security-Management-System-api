# routers/ai_router.py
import os
import json
import re
import time
import traceback
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Form, Request, BackgroundTasks
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text, inspect, func, or_
from google import genai
from google.genai import types
from typing import Optional
from datetime import datetime

from app.database import get_db, get_logs_db, engine
from app import models
from auth import get_current_user
from routers.activity_logger import record_neon_activity

from routers.nominal_roll import (
    calculate_age_bracket,
    calculate_exact_years,
    calculate_service_length_bracket,
    calculate_deployment_length_bracket,
    calculate_rank_tenure_bracket,
    normalize_personnel_status,
    normalize_education_level,
    normalize_section_unit,
    normalize_station_name,
    is_invalid_roster_entry
)

try:
    from embedding_service import get_embedding_vector
except ImportError:
    from app.embedding_service import get_embedding_vector

router = APIRouter(prefix="/api/v1/ai", tags=["Tactical AI Console"])

class QueryPayload(BaseModel):
    prompt: str
    target_region: str = "ALL REGIONS"
    target_station: str = "ALL STATIONS"

class PublicQueryPayload(BaseModel):
    prompt: str

class DiagnosisVerificationPayload(BaseModel):
    glitch_category: str
    page_name: str
    element_point: str
    description: str
    console_logs: list[str] = []
    network_errors: list[str] = []

class ToggleDbQueryPayload(BaseModel):
    scope: Optional[str] = "AUTO"  # "AUTO" | "PERSONAL" | "GLOBAL" | "UNIVERSAL"


def is_principal_super_admin(user) -> bool:
    role = (getattr(user, "role", "") or "").strip().upper()
    fnum = (getattr(user, "fnum", "") or "").strip().upper()
    return role == "SUPER_ADMIN" or "A/2408" in fnum


def is_high_command_ai_controller(user) -> bool:
    """Super Admin, Assistant Super Admin, KMP Commander, Deputy KMP Commander, KMP Admin."""
    if is_principal_super_admin(user):
        return True
    role = (getattr(user, "role", "") or "").strip().upper()
    pos = (getattr(user, "position", "") or "").strip().upper()
    return (
        role == "ASSISTANT_SUPER_ADMIN"
        or "KMP COMMANDER" in pos
        or "DEPUTY KMP COMMANDER" in pos
        or "KMP ADMIN" in pos
    )


def _get_config_flag(db: Session, key: str, default: bool) -> bool:
    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel:
        return default
    row = db.query(ConfigModel).filter(ConfigModel.config_key == key).first()
    if not row:
        return default
    return str(row.config_value).strip().lower() == "true"


def _set_config_flag(db: Session, key: str, value: bool) -> None:
    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel:
        raise HTTPException(status_code=500, detail="SystemConfig model is not initialized.")
    val_str = "true" if value else "false"
    row = db.query(ConfigModel).filter(ConfigModel.config_key == key).first()
    if row:
        row.config_value = val_str
    else:
        db.add(ConfigModel(config_key=key, config_value=val_str))


def is_db_query_globally_enabled(user, db: Session) -> bool:
    # 1. Principal Super Admin is NEVER affected by any global or universal kill switch
    if is_principal_super_admin(user):
        return True

    # 2. Super Admin's Universal Kill blocks EVERYONE except Super Admin
    if _get_config_flag(db, "ai_database_universal_kill", default=False):
        return False

    # 3. System-wide toggle (controlled by High Command)
    global_enabled = _get_config_flag(db, "ai_database_query_enabled", default=True)
    if not global_enabled:
        return False

    # 4. High Command users follow the global toggle directly
    if is_high_command_ai_controller(user):
        return True

    # 5. Cleared Regional / Delegated users use their own personal session toggle (default OFF)
    user_fnum = (getattr(user, "fnum", "") or "").strip().upper()
    return _get_config_flag(db, f"ai_user_db_query_{user_fnum}", default=False)


def check_ai_db_query_clearance(user) -> bool:
    if is_high_command_ai_controller(user):
        return True

    role = (getattr(user, "role", "") or "").strip().upper()
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}

    is_super_tier = role == "ADMIN"
    has_delegated_power = (
        perms.get("can_approve") is True
        or perms.get("system_admin") is True
        or perms.get("ai_hr_access") is True
    )
    return is_super_tier or has_delegated_power


@router.get("/db-query-status")
async def get_ai_db_query_status(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    is_sa = is_principal_super_admin(current_user)
    is_hc = is_high_command_ai_controller(current_user)
    has_clearance = check_ai_db_query_clearance(current_user)
    user_fnum = (current_user.fnum or "").strip().upper()

    global_enabled = _get_config_flag(db, "ai_database_query_enabled", default=True)
    universal_kill = _get_config_flag(db, "ai_database_universal_kill", default=False)
    personal_enabled = _get_config_flag(db, f"ai_user_db_query_{user_fnum}", default=False)

    return {
        "is_super_admin": is_sa,
        "can_toggle_universal": is_sa,
        "can_toggle_global": is_hc,
        "can_toggle_personal": has_clearance and not is_hc,
        "global_db_query_enabled": global_enabled,
        "universal_kill_active": universal_kill,
        "personal_db_query_enabled": personal_enabled,
        "effective_db_query_enabled": has_clearance and is_db_query_globally_enabled(current_user, db),
    }


@router.post("/personal-db-query/reset")
async def reset_personal_ai_db_query(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Resets a regional/delegated user's personal AI DB query toggle to default (OFF) when closing the AI Console."""
    if is_high_command_ai_controller(current_user):
        return {"status": "ignored", "message": "High Command accounts are governed by global controls."}

    ConfigModel = getattr(models, "SystemConfig", None)
    if ConfigModel:
        user_fnum = (current_user.fnum or "").strip().upper()
        key = f"ai_user_db_query_{user_fnum}"
        row = db.query(ConfigModel).filter(ConfigModel.config_key == key).first()
        if row:
            db.delete(row)
            db.commit()

    return {
        "status": "success",
        "personal_db_query_enabled": False,
        "message": "Personal AI Nominal Roll / DB query session ended and reset to default.",
    }


@router.post("/admin/toggle-db-query")
async def toggle_ai_database_queries(
    payload: Optional[ToggleDbQueryPayload] = None,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    is_sa = is_principal_super_admin(current_user)
    is_hc = is_high_command_ai_controller(current_user)
    has_clearance = check_ai_db_query_clearance(current_user)

    if not has_clearance:
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: You do not have AI database query authorization.",
        )

    requested_scope = ((payload.scope if payload else "AUTO") or "AUTO").strip().upper()
    if requested_scope == "AUTO":
        effective_scope = "GLOBAL" if is_hc else "PERSONAL"
    else:
        effective_scope = requested_scope

    # 1. UNIVERSAL KILL — STRICTLY SUPER ADMIN ONLY
    if effective_scope == "UNIVERSAL":
        if not is_sa:
            raise HTTPException(
                status_code=403,
                detail="Clearance Denied: Only the Principal Super Admin can toggle the Universal AI DB Kill Switch.",
            )
        current_kill = _get_config_flag(db, "ai_database_universal_kill", default=False)
        new_kill = not current_kill
        _set_config_flag(db, "ai_database_universal_kill", new_kill)
        db.commit()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="TACTICAL_AI",
            target_id="AI_DATABASE_UNIVERSAL_KILL",
            changes_summary=f"Super Admin {current_user.fnum} set Universal AI DB Kill Switch to: {'ACTIVE' if new_kill else 'LIFTED'}.",
        )
        return {
            "status": "success",
            "scope": "UNIVERSAL",
            "universal_kill_active": new_kill,
            "ai_database_query_enabled": not new_kill,
            "message": (
                "UNIVERSAL KILL ACTIVATED: AI Database Querying is now disabled for all non-Super Admin accounts."
                if new_kill
                else "UNIVERSAL KILL LIFTED: Standard AI Database Query rules restored."
            ),
        }

    # 2. GLOBAL TOGGLE — HIGH COMMAND ONLY (NEVER AFFECTS SUPER ADMIN)
    if effective_scope == "GLOBAL":
        if not is_hc:
            raise HTTPException(
                status_code=403,
                detail="Clearance Denied: Regional/delegated users cannot toggle system-wide AI DB queries.",
            )
        current_global = _get_config_flag(db, "ai_database_query_enabled", default=True)
        new_global = not current_global
        _set_config_flag(db, "ai_database_query_enabled", new_global)
        db.commit()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="UPDATE",
            module="TACTICAL_AI",
            target_id="AI_DATABASE_KILLSWITCH",
            changes_summary=f"{current_user.fnum} {current_user.rank} {current_user.name} toggled system-wide AI DB Query to: {str(new_global).upper()} (Super Admin exempt).",
        )
        return {
            "status": "success",
            "scope": "GLOBAL",
            "ai_database_query_enabled": new_global,
            "message": f"System-wide AI Database Querying has been {'ENABLED' if new_global else 'DISABLED'} (Super Admin remains exempt).",
        }

    # 3. PERSONAL TOGGLE — REGIONAL / DELEGATED USERS ONLY (AFFECTS ONLY THEMSELVES)
    if _get_config_flag(db, "ai_database_universal_kill", default=False) or not _get_config_flag(db, "ai_database_query_enabled", default=True):
        raise HTTPException(
            status_code=403,
            detail="System-wide AI Database Querying is currently disabled by High Command.",
        )

    user_fnum = (current_user.fnum or "").strip().upper()
    personal_key = f"ai_user_db_query_{user_fnum}"
    current_personal = _get_config_flag(db, personal_key, default=False)
    new_personal = not current_personal
    _set_config_flag(db, personal_key, new_personal)
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="TACTICAL_AI",
        target_id=personal_key,
        changes_summary=f"{current_user.fnum} toggled personal AI Nominal Roll/DB Query session to: {str(new_personal).upper()}.",
    )
    return {
        "status": "success",
        "scope": "PERSONAL",
        "personal_db_query_enabled": new_personal,
        "ai_database_query_enabled": new_personal,
        "message": (
            "Personal AI Nominal Roll / DB Query ENABLED for your current console session only."
            if new_personal
            else "Personal AI Nominal Roll / DB Query DISABLED."
        ),
    }


def check_diagnostic_clearance(user) -> bool:
    role = (user.role or "").strip().upper()
    pos = (user.position or "").strip().upper()
    return (
        role in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"] or
        "KMP COMMANDER" in pos or
        "DEPUTY KMP COMMANDER" in pos
    )

@router.get("/crashes")
async def get_recent_crashes(
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user)
):
    """Retrieves recent system crashes and telemetry logs for the High Command auditor console."""
    if not check_diagnostic_clearance(current_user):
        raise HTTPException(
            status_code=403, 
            detail="Clearance Denied: Restricted to Super Admins and KMP Commanders."
        )
    try:
        LogModel = getattr(models, 'AI_Command_Logs', getattr(models, 'AICommandLogs', None))
        if not LogModel:
            return []
        
        logs = db.query(LogModel).order_by(LogModel.id.desc()).limit(30).all()
        return [
            {
                "id": l.id,
                "fnum": getattr(l, 'fnum', 'UNKNOWN'),
                "prompt": getattr(l, 'prompt', ''),
                "response": getattr(l, 'response', ''),
                "created_at": str(getattr(l, 'created_at', ''))
            } for l in logs
        ]
    except Exception as e:
        return []

@router.post("/verify-diagnosis")
async def verify_client_diagnosis(
    payload: DiagnosisVerificationPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    if not check_diagnostic_clearance(current_user):
        raise HTTPException(
            status_code=403, 
            detail="Clearance Denied: Technical glitch diagnostics and AI verification audits are strictly restricted to Super Admins, Assistant Super Admins, KMP Commanders, and Deputy KMP Commanders."
        )

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    try:
        client = genai.Client(api_key=api_key, http_options={'api_version': 'v1'})
        verification_prompt = f"""
        You are an expert system auditor and QA debugger for the Kampala Metropolitan Police (KMP) Data Management System.
        Verify the following technical glitch diagnosis submitted by officer {current_user.fnum} {current_user.rank} {current_user.name} against the provided raw telemetry logs.

        SUBMITTED DIAGNOSIS:
        - Category: {payload.glitch_category}
        - Page: {payload.page_name}
        - Element: {payload.element_point}
        - Description: {payload.description}

        RAW TELEMETRY:
        - Console Logs: {json.dumps(payload.console_logs)}
        - Network Errors: {json.dumps(payload.network_errors)}

        Provide a rigorous verification report indicating:
        1. Assessment (VALID, PLAUSIBLE, or FALSE POSITIVE).
        2. Technical reasoning based on the logs.
        3. Recommended corrective actions for system administrators.
        """

        # 🟢 Expanded fallback chain for API compatibility
        candidate_models = [
            'gemini-3.8-flash',
            'gemini-3.5-flash',
            'gemini-3.1-flash-lite'
        ]
        response = None
        last_exception = None

        for m in candidate_models:
            try:
                response = client.models.generate_content(
                    model=m,
                    contents=verification_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction="You are a strict technical auditor for law enforcement IT infrastructure. Be concise, precise, and professional."
                    )
                )
                if response:
                    break
            except Exception as mod_err:
                last_exception = mod_err
                continue

        if not response:
            raise Exception(f"All AI audit models busy: {str(last_exception)}")

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="VERIFY",
            module="TACTICAL_AI",
            target_id="GLITCH_VERIFICATION",
            changes_summary=f"{current_user.fnum} {current_user.rank} {current_user.name} audited technical glitch diagnosis on page [{payload.page_name}]."
        )

        return {
            "status": "success",
            "verification_report": response.text if hasattr(response, 'text') else str(response)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI Diagnosis Verification Failed: {str(e)}")

@router.post("/public-query")
async def process_public_tactical_query(
    payload: PublicQueryPayload, 
    db: Session = Depends(get_db)
):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    try:
        client = genai.Client(api_key=api_key, http_options={'api_version': 'v1'})
        
        system_rules = (
            "You are the public-facing Kampala Metropolitan Police (KMP) System Navigation and Support Assistant. "
            "Your role is strictly limited to helping users navigate the login/signup portal, "
            "explaining system features, guiding them through password reset requests, account approval workflows, and answering questions about platform usage.\n\n"
            "PLATFORM ARCHITECTURE & NEW MODULES:\n"
            "- Individual User Sessions vs. Charge Office Desk Sessions:\n"
            "  * Individual Officers: Sign in with their personal Force/File Number (60-minute sliding session, 29-minute inactivity curtain, and explicit 'Continue Session' button renewal).\n"
            "  * Charge Office Accounts (Unique Shared Station Terminals): Provisioned per station/post using the `CO-<STATION>` format (role `CHARGE_OFFICE`). Unlike individual accounts, a single Charge Office account supports up to 5 concurrent desks (`DESK 1`–`DESK 5`) on a 12-hour shift lock. Charge Office accounts are governance-protected: regional users (other than RPC/Deputy RPC) cannot revoke or delete them directly—only block and escalate to Command/Super Admin.\n"
            "- Inbuilt OTP & Two-Gateway Desk Verification (Gateway 1 & 2):\n"
            "  * Upon login, a Charge Office terminal is locked behind the Desk Confirmation Gate until the officer toggles an available desk (`DESK 1`–`DESK 5`) and enters the inbuilt time-limited SMS OTP dispatched to their personal phone number.\n"
            "  * Once verified, that desk is locked to the officer's personal digital signature (`F/No, Rank, Name`) for the 12-hour shift and cannot be toggled by another user until shift expiry or formal handover.\n"
            "- Mandatory Shift Command Roster & Personnel Details:\n"
            "  * OC Station / OC Post: Automatically resolved from the Nominal Roll, imprinted on the Charge Office account, and mandatorily displayed on the active shift header.\n"
            "  * Duty Officer & SD Constable: Required on shift start and handover (with option to carry over or update), capturing full Force Number, Rank, Name, and personal contact phone number.\n"
            "  * Additional Shift Personnel: Supports logging extra on-duty personnel with their specific responsibilities, Force Numbers, Ranks, Names, and phone contacts.\n"
            "- Charge Office Dashboard & Restricted Page Access:\n"
            "  * Different Home Landing: Charge Office accounts bypass the standard Home Dashboard completely and land directly on the **Charge Office Handover** module, with a persistent 'Back to Charge Office Handover' navigation bar when viewing other permitted modules.\n"
            "  * Hard-Guarded Permitted Pages: Strictly limited to **Charge Office Handover**, **Command Communications** (station-isolated compliance alerts + upward escalation via `MY_ADMIN_TIERS`), **Crime/Incident Registry**, **Daily Lock-up Matrix**, **OPS Statistics**, and **Impounded Exhibits**.\n"
            "  * Restricted Modules: Charge Office accounts cannot access the standard Home Dashboard, Nominal Roll, Establishments, Analytics Dashboard, Documents & Reports Hub, Access Approvals, Consolidated Entries, AI Command Console, or Master Database Exports.\n"
            "- Crime Incident Registry Statements Tab: Records structured Complainant, Witness, Accused, and Reference Upgrade statements linked directly to each SD Ref.\n"
            "- Client SMS & Email Notifications: Crime reports capture Complainant Name, Client Phone, Client Email, and Court Hearing Date, dispatching initial case reference notifications via SMS and Email.\n"
            "- Nominal Roll: Tracks full personnel deployment, tenure brackets, officer email reminders, and archive/reintegration history.\n\n"
            "CRITICAL SECURITY RESTRICTION: You have NO access to live operational data, crime records, cell detentions, case files, or personnel nominal rolls. "
            "Never hallucinate or provide live database metrics. Keep answers concise, helpful, and professional."
        )

        retrieved_docs = ""
        try:
            prompt_vector = get_embedding_vector(payload.prompt)
            vector_str = str(prompt_vector)
            search_query = text("SELECT title, content FROM operational_document_embeddings ORDER BY embedding <=> CAST(:vector AS vector) LIMIT 3")
            results = db.execute(search_query, {"vector": vector_str}).fetchall()
            
            if results:
                retrieved_docs = "SYSTEM DOCUMENTATION & USER GUIDES:\n"
                for row in results:
                    clean_content = str(row.content).replace("<", "&lt;").replace(">", "&gt;")
                    retrieved_docs += f"--- [{row.title}] ---\n{clean_content}\n"
        except Exception as embed_err:
            db.rollback() 
            print(f"Public vector search notice: {embed_err}")

        public_context = (
            f"{retrieved_docs}\n\n"
            f"VISITOR QUERY: {payload.prompt}"
        )

        # 🟢 Expanded fallback chain for API compatibility
        candidate_models = [
            'gemini-3.8-flash',
            'gemini-3.5-flash',
            'gemini-3.1-flash-lite'
        ]
        response = None
        used_model = None
        last_exception = None

        for m in candidate_models:
            success = False
            for attempt in range(2):
                try:
                    response = client.models.generate_content(
                        model=m,
                        contents=public_context,
                        config=types.GenerateContentConfig(system_instruction=system_rules)
                    )
                    used_model = m
                    success = True
                    break
                except Exception as mod_err:
                    last_exception = mod_err
                    time.sleep(1.5 * (attempt + 1))
            if success:
                break
            time.sleep(0.5)

        if not response:
            raise Exception(f"All Google AI servers are temporarily busy. Details: {str(last_exception)}")

        return {
            "response": response.text if hasattr(response, 'text') else str(response),
            "metadata": {
                "database_query_status": "Public / Restricted to System Docs Only",
                "ai_model_used": used_model
            }
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Public Assistant Error: {str(e)}")

@router.post("/query")
async def process_tactical_query(
    prompt: str = Form(...),
    target_region: str = Form("ALL REGIONS"),
    target_station: str = Form("ALL STATIONS"),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user)
):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=401, detail="GEMINI_API_KEY is missing from the server environment.")

    try:
        client = genai.Client(api_key=api_key, http_options={'api_version': 'v1'})
        
        user_role_upper = (current_user.role or "").upper()
        is_top_admin = user_role_upper in ["SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"]
        db_queries_allowed = is_db_query_globally_enabled(current_user, db)
        can_run_db_query = check_ai_db_query_clearance(current_user)
        user_station_val = str(current_user.station).strip().upper() if current_user.station else "HQ"

        user_perms = current_user.permissions or {}
        if isinstance(user_perms, str):
            try: user_perms = json.loads(user_perms)
            except Exception: user_perms = {}
                
        has_ai_hr_access = is_top_admin or user_role_upper in ['ADMIN'] or user_perms.get('ai_hr_access') is True or user_perms.get('can_approve') is True
        user_tier_scope = f"Station Scope: Station {current_user.station}, Region {current_user.region}"

        live_data_context = "LIVE OPERATIONAL DATABASE EXTRACTS:\n"
        records_scanned = 0
        diagnostic_errors = [] # 🟢 Track exact failing SQL queries

        if db_queries_allowed and can_run_db_query:
            
            # 1. Agricultural Crimes
            try:
                AgricModel = getattr(models, 'Agricultural_Crime_Summary', getattr(models, 'AgriculturalCrimeSummary', getattr(models, 'AgricCrimesStatistics', None)))
                if AgricModel:
                    q = db.query(AgricModel)
                    if not is_top_admin and hasattr(AgricModel, 'station'): q = q.filter(func.upper(AgricModel.station) == user_station_val)
                    recs = q.limit(20).all()
                    if recs:
                        live_data_context += "- Agricultural/Produce Crimes:\n"
                        for r in recs:
                            live_data_context += f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] {getattr(r, 'agric_crime_report', 'N/A')}: Stolen={getattr(r, 'number_count', 0)}, Rec={getattr(r, 'recoveries', 0)}\n"
                        records_scanned += len(recs)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"Agric Table: {str(e)}")

            # 2. Operational Statistics
            try:
                StatsModel = getattr(models, 'Operational_Statistics', getattr(models, 'OperationalStatistics', None))
                if StatsModel:
                    q = db.query(StatsModel)
                    if not is_top_admin and hasattr(StatsModel, 'station'): q = q.filter(func.upper(StatsModel.station) == user_station_val)
                    recs = q.limit(20).all()
                    if recs:
                        live_data_context += "- Disruptive OPS:\n"
                        for r in recs:
                            live_data_context += f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] Date: {getattr(r, 'date', 'N/A')} | Arr={getattr(r, 'arrested', 0)}, Rem={getattr(r, 'remanded', 0)}, Conv={getattr(r, 'convicted', 0)}\n"
                        records_scanned += len(recs)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"Stats Table: {str(e)}")

            # 3. Exhibits
            try:
                ExhibitsModel = getattr(models, 'Exhibits', getattr(models, 'ImpoundedExhibits', None))
                if ExhibitsModel:
                    q = db.query(ExhibitsModel)
                    if not is_top_admin and hasattr(ExhibitsModel, 'station'): q = q.filter(func.upper(ExhibitsModel.station) == user_station_val)
                    recs = q.limit(20).all()
                    if recs:
                        live_data_context += "- Impounded Exhibits:\n"
                        for r in recs:
                            live_data_context += f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] Reg: {getattr(r, 'reg_no', 'N/A')} | Desc: {getattr(r, 'type_make', getattr(r, 'category', 'N/A'))} | Status: {getattr(r, 'status', 'UNKNOWN')}\n"
                        records_scanned += len(recs)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"Exhibits Table: {str(e)}")

            # 4. Lockups / Suspect Lockup Matrix
            try:
                LockupModel = getattr(models, 'Lockup_Matrix', getattr(models, 'LockupMatrix', getattr(models, 'SuspectLockup', None)))
                if LockupModel:
                    q = db.query(LockupModel)
                    if not is_top_admin and hasattr(LockupModel, 'station'): q = q.filter(func.upper(LockupModel.station) == user_station_val)
                    recs = q.limit(20).all()
                    if recs:
                        live_data_context += "- Lock-up Matrix:\n"
                        for r in recs:
                            live_data_context += f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] Total: {getattr(r, 'suspects', 0)} | M: {getattr(r, 'male_count', 0)} F: {getattr(r, 'female_count', 0)} | >3 Days: {getattr(r, 'detention_3days_over', 0)}\n"
                        records_scanned += len(recs)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"Lockup Table: {str(e)}")

            # 5. Accidents
            try:
                AccidentsModel = getattr(models, 'Accidents_Statistics', getattr(models, 'AccidentsStatistics', None))
                if AccidentsModel:
                    q = db.query(AccidentsModel)
                    if not is_top_admin and hasattr(AccidentsModel, 'station'): q = q.filter(func.upper(AccidentsModel.station) == user_station_val)
                    recs = q.limit(20).all()
                    if recs:
                        live_data_context += "- Traffic Accidents:\n"
                        for r in recs:
                            live_data_context += f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] Minor: {getattr(r, 'minor', 0)}, Serious: {getattr(r, 'serious', 0)}, Fatal: {getattr(r, 'fatal', 0)}, Victims: {getattr(r, 'victims', 0)}\n"
                        records_scanned += len(recs)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"Accidents Table: {str(e)}")

            # 6. Crime Reports (Fire Outbreaks)
            try:
                CrimeReportsModel = getattr(models, 'Crime_Reports', getattr(models, 'CrimeReports', None))
                if CrimeReportsModel:
                    fire_keywords = ["fire", "arson", "burnt", "flames", "inferno", "scorch"]
                    if hasattr(CrimeReportsModel, 'narrative') and hasattr(CrimeReportsModel, 'offence'):
                        fire_conds = [or_(CrimeReportsModel.narrative.ilike(f"%{kw}%"), CrimeReportsModel.offence.ilike(f"%{kw}%")) for kw in fire_keywords]
                        q = db.query(CrimeReportsModel).filter(or_(*fire_conds))
                        if not is_top_admin and hasattr(CrimeReportsModel, 'station'): q = q.filter(func.upper(CrimeReportsModel.station) == user_station_val)
                        recs = q.limit(20).all()
                        if recs:
                            live_data_context += "- Fire/Arson Records:\n"
                            for r in recs:
                                live_data_context += f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] Offence: {getattr(r, 'offence', 'FIRE')} | {str(getattr(r, 'narrative', ''))[:120]}...\n"
                            records_scanned += len(recs)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"CrimeReports Table: {str(e)}")

            # 6B. Recent Crime Reports & Client SMS/Email Notification Tracking
            try:
                CrimeReportsModel = getattr(models, 'Crime_Reports', getattr(models, 'CrimeReports', None))
                if CrimeReportsModel:
                    q = db.query(CrimeReportsModel)
                    if not is_top_admin and hasattr(CrimeReportsModel, 'station'):
                        q = q.filter(func.upper(CrimeReportsModel.station) == user_station_val)
                    recent_crimes = q.order_by(CrimeReportsModel.id.desc()).limit(20).all()
                    if recent_crimes:
                        live_data_context += "- Recent Crime Registry & Client Notification Status:\n"
                        for r in recent_crimes:
                            notified = "SENT" if getattr(r, 'initial_notification_text', None) else "NOT SENT"
                            client_contact = (
                                f"Phone: {getattr(r, 'client_phone', 'N/A')}, Email: {getattr(r, 'client_email', 'N/A')}"
                                if (is_top_admin or user_perms.get('ai_hr_confidential') is True)
                                else ("RECORDED" if (getattr(r, 'client_phone', None) or getattr(r, 'client_email', None)) else "NONE")
                            )
                            live_data_context += (
                                f"  * [{getattr(r, 'region', 'KMP')} / {getattr(r, 'station', 'HQ')}] "
                                f"SD: {getattr(r, 'sd_ref', 'N/A')} | Date: {getattr(r, 'date', 'N/A')} | "
                                f"Offence: {getattr(r, 'offence', 'N/A')} | Status: {getattr(r, 'status', 'N/A')} | "
                                f"Complainant: {getattr(r, 'complainant_name', 'N/A')} | Client Contact: {client_contact} | "
                                f"SMS/Email Copy: {notified} | Court Date: {getattr(r, 'court_hearing_date', 'N/A')}\n"
                            )
                        records_scanned += len(recent_crimes)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"CrimeReports Client Tracking: {str(e)}")

            # 6C. Case Statements Tab (Complainant, Witness, Accused, Reference Upgrades)
            try:
                StmtModel = getattr(models, 'Case_Statements', getattr(models, 'CaseStatements', None))
                if StmtModel:
                    q = db.query(StmtModel)
                    if not is_top_admin and hasattr(StmtModel, 'place_recorded'):
                        q = q.filter(func.upper(StmtModel.place_recorded).ilike(f"%{user_station_val}%"))
                    stmts = q.order_by(StmtModel.id.desc()).limit(20).all()
                    if stmts:
                        live_data_context += "- Recorded Case Statements:\n"
                        for s in stmts:
                            live_data_context += (
                                f"  * SD: {getattr(s, 'sd_ref', 'N/A')} | Category: {getattr(s, 'statement_category', 'N/A')} | "
                                f"Person: {getattr(s, 'person_name', 'N/A')} | Date: {getattr(s, 'date_recorded', 'N/A')} {getattr(s, 'time_recorded', '')} | "
                                f"Place: {getattr(s, 'place_recorded', 'N/A')} | Recorded By: {getattr(s, 'recorded_by', 'N/A')}\n"
                            )
                        records_scanned += len(stmts)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"CaseStatements Table: {str(e)}")

            # 6D. Charge Office Handovers (Station Diary Shift Handovers)
            try:
                HandoverModel = getattr(models, 'ChargeOfficeHandover', getattr(models, 'ChargeOfficeHandovers', None))
                if HandoverModel:
                    q = db.query(HandoverModel)
                    if not is_top_admin and hasattr(HandoverModel, 'station'):
                        q = q.filter(func.upper(HandoverModel.station) == user_station_val)
                    handovers = q.order_by(HandoverModel.id.desc()).limit(20).all()
                    if handovers:
                        live_data_context += "- Charge Office Shift Handovers:\n"
                        for h in handovers:
                            live_data_context += (
                                f"  * [{getattr(h, 'region', 'KMP')} / {getattr(h, 'station', 'HQ')}] "
                                f"SD: {getattr(h, 'sd_ref', 'N/A')} | {getattr(h, 'date_recorded', 'N/A')} {getattr(h, 'time_recorded', '')} | "
                                f"Type: {getattr(h, 'shift_label', 'DUTY HANDOVER')} | Signed By: {getattr(h, 'created_by_account', 'N/A')} | "
                                f"Narrative: {str(getattr(h, 'handover_narrative', ''))[:140]}...\n"
                            )
                        records_scanned += len(handovers)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"ChargeOfficeHandover Table: {str(e)}")

            # 6E. Active Charge Office Desk Sessions (Desks 1-5, OC Station, Duty Officer, SD Constable & Contacts)
            try:
                DeskModel = getattr(models, 'ChargeOfficeDeskSession', getattr(models, 'ChargeOfficeDeskSessions', None))
                if DeskModel:
                    q = db.query(DeskModel).filter(DeskModel.active == True)
                    if not is_top_admin and hasattr(DeskModel, 'station'):
                        q = q.filter(func.upper(DeskModel.station) == user_station_val)
                    desks = q.order_by(DeskModel.id.desc()).limit(30).all()
                    if desks:
                        def _fmt_person(raw_json, include_phone=False):
                            if not raw_json:
                                return "UNASSIGNED"
                            try:
                                p = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
                            except Exception:
                                return "UNASSIGNED"
                            if not isinstance(p, dict):
                                return "UNASSIGNED"
                            label = " ".join(str(p.get(k) or "").strip() for k in ("fnum", "rank", "name") if str(p.get(k) or "").strip())
                            if not label:
                                return "UNASSIGNED"
                            phone = str(p.get("phone") or "").strip()
                            return f"{label} (Tel: {phone})" if (include_phone and phone) else label

                        show_contacts = is_top_admin or user_perms.get('ai_hr_confidential') is True
                        live_data_context += "- Active Charge Office Desk Sessions (12-Hour Shift Locks):\n"
                        for d in desks:
                            desk_tel = f" (Tel: {d.desk_officer_phone})" if (show_contacts and getattr(d, 'desk_officer_phone', None)) else ""
                            oc_str = _fmt_person(getattr(d, 'oc_station_json', None), include_phone=show_contacts)
                            do_str = _fmt_person(getattr(d, 'duty_officer_json', None), include_phone=show_contacts)
                            sd_str = _fmt_person(getattr(d, 'sd_constable_json', None), include_phone=show_contacts)

                            extra_raw = getattr(d, 'additional_personnel_json', None)
                            extra_count = 0
                            if extra_raw:
                                try:
                                    extra_list = json.loads(extra_raw) if isinstance(extra_raw, str) else extra_raw
                                    if isinstance(extra_list, list):
                                        extra_count = len(extra_list)
                                except Exception:
                                    pass

                            live_data_context += (
                                f"  * [{getattr(d, 'region', 'KMP')} / {getattr(d, 'station', 'HQ')}] "
                                f"Account: {getattr(d, 'account_fnum', 'N/A')} | {getattr(d, 'desk_label', 'DESK')} | "
                                f"OTP Verified: {getattr(d, 'is_verified', False)} | "
                                f"Desk Officer: {getattr(d, 'desk_officer_fnum', '')} {getattr(d, 'desk_officer_rank', '')} {getattr(d, 'desk_officer_name', 'UNASSIGNED')}{desk_tel} | "
                                f"OC Station: {oc_str} | Duty Officer: {do_str} | SD Constable: {sd_str} | "
                                f"Additional Personnel: {extra_count} | Expires: {getattr(d, 'shift_expires_at', 'N/A')}\n"
                            )
                        records_scanned += len(desks)
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"ChargeOfficeDeskSession Table: {str(e)}")

            # 7. HR / Nominal Roll (Full Column Analytics + Tiered Confidential Access)
            try:
                can_view_confidential_hr = is_top_admin or user_perms.get('ai_hr_confidential') is True

                if has_ai_hr_access:
                    HrModel = getattr(models, 'Nominal_Roll', getattr(models, 'NominalRoll', getattr(models, 'Users', getattr(models, 'User', None))))
                    if HrModel:
                        base_hr_query = db.query(HrModel)
                        if not is_top_admin and hasattr(HrModel, 'station'):
                            base_hr_query = base_hr_query.filter(func.upper(HrModel.station) == user_station_val)

                        all_hr_recs = [r for r in base_hr_query.all() if not is_invalid_roster_entry(r)]

                        def _presence(val):
                            s = str(val or '').strip().upper()
                            return 'RECORDED' if s and s not in ['NONE', 'NULL', 'NAN', 'N/A', 'NIL', '-'] else 'MISSING'

                        def _top_n(d, limit=15):
                            return dict(sorted(d.items(), key=lambda x: x[1], reverse=True)[:limit])

                        # A. Jurisdiction-Wide Aggregates Across All Nominal Roll Columns
                        rank_dist, sex_dist, status_dist = {}, {}, {}
                        service_dist, deploy_dist, rank_tenure_dist, age_dist = {}, {}, {}, {}
                        educ_dist, bank_dist, section_dist, dir_dist = {}, {}, {}, {}
                        station_dist, district_dist, region_dist, home_dist_map, tribe_dist = {}, {}, {}, {}, {}
                        pii_audit = {
                            "contact": {"RECORDED": 0, "MISSING": 0},
                            "ipps": {"RECORDED": 0, "MISSING": 0},
                            "tin": {"RECORDED": 0, "MISSING": 0},
                            "nin": {"RECORDED": 0, "MISSING": 0},
                            "acc_no": {"RECORDED": 0, "MISSING": 0}
                        }

                        for r in all_hr_recs:
                            rk = str(getattr(r, 'rank', '') or 'UNKNOWN').strip().upper()
                            sx = "FEMALE" if "F" in str(getattr(r, 'sex', 'M') or 'M').upper() else "MALE"
                            st = normalize_personnel_status(getattr(r, 'status', 'ACTIVE'))
                            srv_b = calculate_service_length_bracket(getattr(r, 'doe', None))
                            dep_b = calculate_deployment_length_bracket(getattr(r, 'do_post', getattr(r, 'dopost', None)))
                            rnk_b = calculate_rank_tenure_bracket(getattr(r, 'do_pro', getattr(r, 'dopro', None)))
                            age_b = calculate_age_bracket(getattr(r, 'dob', None))
                            edu = normalize_education_level(getattr(r, 'educ_level', getattr(r, 'educlevel', None))) or "UNSPECIFIED"
                            bnk = str(getattr(r, 'bank_branch', getattr(r, 'bankbranch', getattr(r, 'bank', ''))) or 'UNSPECIFIED').strip().upper()
                            sec = normalize_section_unit(getattr(r, 'section', None) or getattr(r, 'position', None))
                            drt = str(getattr(r, 'dir', '') or 'UNSPECIFIED').strip().upper()
                            stn = normalize_station_name(getattr(r, 'station', None))
                            dst = str(getattr(r, 'district', '') or 'UNSPECIFIED').strip().upper()
                            reg = str(getattr(r, 'region', '') or 'UNSPECIFIED').strip().upper()
                            hdst = str(getattr(r, 'home_dist', getattr(r, 'homedist', '')) or 'UNSPECIFIED').strip().upper()
                            trb = str(getattr(r, 'tribe', '') or 'UNSPECIFIED').strip().upper()

                            rank_dist[rk] = rank_dist.get(rk, 0) + 1
                            sex_dist[sx] = sex_dist.get(sx, 0) + 1
                            status_dist[st] = status_dist.get(st, 0) + 1
                            service_dist[srv_b] = service_dist.get(srv_b, 0) + 1
                            deploy_dist[dep_b] = deploy_dist.get(dep_b, 0) + 1
                            rank_tenure_dist[rnk_b] = rank_tenure_dist.get(rnk_b, 0) + 1
                            age_dist[age_b] = age_dist.get(age_b, 0) + 1
                            educ_dist[edu] = educ_dist.get(edu, 0) + 1
                            bank_dist[bnk] = bank_dist.get(bnk, 0) + 1
                            section_dist[sec] = section_dist.get(sec, 0) + 1
                            dir_dist[drt] = dir_dist.get(drt, 0) + 1
                            station_dist[stn] = station_dist.get(stn, 0) + 1
                            district_dist[dst] = district_dist.get(dst, 0) + 1
                            region_dist[reg] = region_dist.get(reg, 0) + 1
                            home_dist_map[hdst] = home_dist_map.get(hdst, 0) + 1
                            tribe_dist[trb] = tribe_dist.get(trb, 0) + 1

                            pii_audit["contact"][_presence(getattr(r, 'contact', None))] += 1
                            pii_audit["ipps"][_presence(getattr(r, 'ipps', None))] += 1
                            pii_audit["tin"][_presence(getattr(r, 'tin', None))] += 1
                            pii_audit["nin"][_presence(getattr(r, 'nin', None))] += 1
                            pii_audit["acc_no"][_presence(getattr(r, 'acc_no', getattr(r, 'accno', None)))] += 1

                        if all_hr_recs:
                            records_scanned += len(all_hr_recs)
                            live_data_context += (
                                f"- Nominal Roll Full Workforce Analytics (Total Active Scanned: {len(all_hr_recs)}):\n"
                                f"  * Rank Census: {json.dumps(_top_n(rank_dist, 25))}\n"
                                f"  * Gender Distribution: {json.dumps(sex_dist)}\n"
                                f"  * Status / Deployability: {json.dumps(status_dist)}\n"
                                f"  * Age Demographics (18+): {json.dumps(age_dist)}\n"
                                f"  * Length of Service (DOE): {json.dumps(service_dist)}\n"
                                f"  * Length at Current Station (D.O. Post): {json.dumps(deploy_dist)}\n"
                                f"  * Period on Current Rank (D.O. Pro): {json.dumps(rank_tenure_dist)}\n"
                                f"  * Bank / Branch Distribution (Top 15): {json.dumps(_top_n(bank_dist, 15))}\n"
                                f"  * Education Level: {json.dumps(_top_n(educ_dist, 12))}\n"
                                f"  * Section / Unit: {json.dumps(_top_n(section_dist, 15))}\n"
                                f"  * Directorate: {json.dumps(_top_n(dir_dist, 12))}\n"
                                f"  * Region Distribution: {json.dumps(_top_n(region_dist, 10))}\n"
                                f"  * Station Distribution (Top 20): {json.dumps(_top_n(station_dist, 20))}\n"
                                f"  * District Distribution (Top 15): {json.dumps(_top_n(district_dist, 15))}\n"
                                f"  * Home District (Top 15): {json.dumps(_top_n(home_dist_map, 15))}\n"
                                f"  * Tribe Distribution (Top 15): {json.dumps(_top_n(tribe_dist, 15))}\n"
                                f"  * Data Completeness Audit (Recorded vs Missing): {json.dumps(pii_audit)}\n"
                            )

                        # B. Targeted Officer Lookup (Supports Bank, Tribe, Education, Station, F/No, Name, IPPS)
                        prompt_lower = prompt.lower()
                        hr_sample_query = base_hr_query
                        stop_words = {
                            "what", "is", "the", "for", "who", "where", "tell", "me", "about", "find", "search",
                            "officer", "officers", "personnel", "stationed", "details", "give", "show", "can", "you",
                            "of", "in", "on", "at", "and", "a", "an", "how", "many", "does", "have", "has", "been",
                            "age", "unit", "rank", "sex", "name", "length", "service", "deployment", "station",
                            "tenure", "period", "current", "promotion", "enlistment", "years", "year", "long",
                            "overdue", "rotation", "served", "summarize", "breakdown", "list", "which", "with",
                            "bank", "branch", "tribe", "district", "education", "section", "status"
                        }
                        raw_words = re.findall(r'\b\w+\b', prompt_lower)
                        search_terms = [w for w in raw_words if w not in stop_words and len(w) > 2]

                        if search_terms:
                            search_conditions = []
                            for term in search_terms:
                                term_cond = []
                                for attr in ['name', 'f_num', 'fnum', 'fNum', 'ipps', 'station', 'region', 'bank_branch', 'home_dist', 'tribe', 'section', 'educ_level']:
                                    if hasattr(HrModel, attr):
                                        term_cond.append(getattr(HrModel, attr).ilike(f"%{term}%"))
                                if term_cond:
                                    search_conditions.append(or_(*term_cond))
                            if search_conditions:
                                hr_sample_query = hr_sample_query.filter(or_(*search_conditions))

                        matched_recs = [r for r in hr_sample_query.limit(30).all() if not is_invalid_roster_entry(r)]

                        if any(k in prompt_lower for k in ["overdue", "rotation", "longest at station", "5+ years"]):
                            overdue_recs = [
                                r for r in all_hr_recs
                                if calculate_deployment_length_bracket(getattr(r, 'do_post', getattr(r, 'dopost', None))) == "5+ YEARS (OVERDUE ROTATION)"
                            ]
                            if overdue_recs:
                                matched_recs = overdue_recs[:30]

                        if matched_recs:
                            live_data_context += "- Nominal Roll Personnel Directory (Matches):\n"
                            for r in matched_recs:
                                srv_y = calculate_exact_years(getattr(r, 'doe', None))
                                dep_y = calculate_exact_years(getattr(r, 'do_post', getattr(r, 'dopost', None)))
                                rnk_y = calculate_exact_years(getattr(r, 'do_pro', getattr(r, 'dopro', None)))
                                age_b = calculate_age_bracket(getattr(r, 'dob', None))
                                row_line = (
                                    f"  * Force No: {getattr(r, 'f_num', getattr(r, 'fnum', getattr(r, 'fNum', 'N/A')))} | "
                                    f"Rank: {getattr(r, 'rank', 'N/A')} | Name: {getattr(r, 'name', 'N/A')} | "
                                    f"Sex: {getattr(r, 'sex', 'N/A')} | Position: {getattr(r, 'position', 'N/A')} | "
                                    f"Age: {age_b} | Education: {getattr(r, 'educ_level', 'N/A')} | "
                                    f"IPPS: {getattr(r, 'ipps', 'N/A')} | Bank/Branch: {getattr(r, 'bank_branch', 'N/A')} | "
                                    f"Home Dist: {getattr(r, 'home_dist', 'N/A')} | Tribe: {getattr(r, 'tribe', 'N/A')} | "
                                    f"Station: {getattr(r, 'station', 'N/A')} | District: {getattr(r, 'district', 'N/A')} | "
                                    f"Region: {getattr(r, 'region', 'N/A')} | Section: {getattr(r, 'section', 'N/A')} | "
                                    f"Dir: {getattr(r, 'dir', 'N/A')} | Status: {getattr(r, 'status', 'ACTIVE')} | "
                                    f"Service: {f'{srv_y} yrs' if srv_y is not None else 'N/A'} | "
                                    f"At Station: {f'{dep_y} yrs' if dep_y is not None else 'N/A'} | "
                                    f"On Rank: {f'{rnk_y} yrs' if rnk_y is not None else 'N/A'} | "
                                    f"Reintegration: {getattr(r, 'reintegration_reason', 'N/A')}"
                                )
                                # Confidential PII columns strictly gated to Top Admin / Confidential Clearance
                                if can_view_confidential_hr:
                                    row_line += (
                                        f" | [CONFIDENTIAL] Contact: {getattr(r, 'contact', 'N/A')} | "
                                        f"Email: {getattr(r, 'email', 'N/A')} | "
                                        f"NIN: {getattr(r, 'nin', 'N/A')} | TIN: {getattr(r, 'tin', 'N/A')} | "
                                        f"Acc No: {getattr(r, 'acc_no', 'N/A')} | Exact DOB: {getattr(r, 'dob', 'N/A')}"
                                    )
                                live_data_context += row_line + "\n"
            except Exception as e:
                db.rollback()
                diagnostic_errors.append(f"HR/Users Table: {str(e)}")

        else:
            live_data_context = "🛑 System Note: Direct database querying for the AI is either globally disabled or restricted by your system user clearance tier."

        can_view_confidential_hr = is_top_admin or user_perms.get('ai_hr_confidential') is True

        pii_rule = (
            "SECURITY PROTOCOL (HIGH COMMAND CONFIDENTIAL ACCESS GRANTED): You are authorized to reference all Nominal Roll columns "
            "present in the live database extracts, including Force Number, Rank, Name, Sex, Position, Age Bracket (18+), Education Level, "
            "IPPS, Bank/Branch, Home District, Tribe, Station, District, Region, Section/Unit, Directorate, Status/Deployability, "
            "Length of Service (DOE), Station Tenure (D.O. Post), Rank Tenure (D.O. Pro), as well as confidential fields "
            "(Contact, Email, NIN, TIN, Bank Account Number, and Exact DOB). Never fabricate values not present in the extracts."
            if can_view_confidential_hr
            else
            "SECURITY PROTOCOL: You are strictly forbidden from disclosing, processing, or hallucinating confidential PII "
            "(Contact/Phone, NIN, TIN, Bank Account Number, and Exact DOB). You only have access to OPSEC-cleared Nominal Roll columns: "
            "Force Number, Rank, Name, Sex, Position, Age Bracket (18+), Education Level, IPPS, Bank/Branch name, Home District, Tribe, "
            "Station, District, Region, Section/Unit, Directorate, Status/Deployability, Length of Service (from DOE), "
            "Length of Deployment at Current Station (from D.O. Post), Period on Current Rank (from D.O. Pro), and aggregate data completeness counts."
        )

        system_rules = (
            "You are the Kampala Metropolitan Police (KMP) Tactical AI Assistant. "
            f"CRITICAL PROTOCOL: Address the user using their full official credential: {current_user.fnum} {current_user.rank} {current_user.name}. "
            "Maintain a highly professional, concise, law-enforcement tone.\n\n"
            f"{pii_rule}\n\n"
            "PLATFORM ARCHITECTURE & NEW MODULES:\n"
            "- Individual User Sessions vs. Charge Office Desk Sessions:\n"
            "  * Individual Officers: Sign in with their personal Force/File Number (60-minute sliding session, 29-minute inactivity curtain, and explicit 'Continue Session' button renewal).\n"
            "  * Charge Office Accounts (Unique Shared Station Terminals): Provisioned per station/post using the `CO-<STATION>` format (role `CHARGE_OFFICE`). Unlike individual accounts, a single Charge Office account supports up to 5 concurrent desks (`DESK 1`–`DESK 5`) on a 12-hour shift lock. Charge Office accounts are governance-protected: regional users (other than RPC/Deputy RPC) cannot revoke or delete them directly—only block and escalate to Command/Super Admin.\n"
            "- Inbuilt OTP & Two-Gateway Desk Verification (Gateway 1 & 2):\n"
            "  * Upon login, a Charge Office terminal is locked behind the Desk Confirmation Gate until the officer toggles an available desk (`DESK 1`–`DESK 5`) and enters the inbuilt time-limited SMS OTP dispatched to their personal phone number.\n"
            "  * Once verified, that desk is locked to the officer's personal digital signature (`F/No, Rank, Name`) for the 12-hour shift and cannot be toggled by another user until shift expiry or formal handover.\n"
            "- Mandatory Shift Command Roster & Personnel Details:\n"
            "  * OC Station / OC Post: Automatically resolved from the Nominal Roll, imprinted on the Charge Office account, and mandatorily displayed on the active shift header.\n"
            "  * Duty Officer & SD Constable: Required on shift start and handover (with option to carry over or update), capturing full Force Number, Rank, Name, and personal contact phone number.\n"
            "  * Additional Shift Personnel: Supports logging extra on-duty personnel with their specific responsibilities, Force Numbers, Ranks, Names, and phone contacts.\n"
            "- Charge Office Dashboard & Restricted Page Access:\n"
            "  * Different Home Landing: Charge Office accounts bypass the standard Home Dashboard completely and land directly on the **Charge Office Handover** module, with a persistent 'Back to Charge Office Handover' navigation bar when viewing other permitted modules.\n"
            "  * Hard-Guarded Permitted Pages: Strictly limited to **Charge Office Handover**, **Command Communications** (station-isolated compliance alerts + upward escalation via `MY_ADMIN_TIERS`), **Crime/Incident Registry**, **Daily Lock-up Matrix**, **OPS Statistics**, and **Impounded Exhibits**.\n"
            "  * Restricted Modules: Charge Office accounts cannot access the standard Home Dashboard, Nominal Roll, Establishments, Analytics Dashboard, Documents & Reports Hub, Access Approvals, Consolidated Entries, AI Command Console, or Master Database Exports.\n"
            "- Crime Incident Registry Statements Tab: Records structured Complainant, Witness, Accused, and Reference Upgrade statements linked directly to each SD Ref.\n"
            "- Client SMS & Email Notifications: Crime reports capture Complainant Name, Client Phone, Client Email, and Court Hearing Date, dispatching initial case reference notifications via SMS and Email.\n"
            "- Nominal Roll: Tracks full personnel deployment, tenure brackets, officer email reminders, and archive/reintegration history.\n\n"
            "CAPABILITIES: You can answer direct operational questions using live database extracts, guide users through system navigation, "
            "answer platform policy questions, analyze uploaded photos/screenshots, and search uploaded command files."
        )

        retrieved_docs = ""
        try:
            prompt_vector = get_embedding_vector(prompt)
            vector_str = str(prompt_vector)
            
            search_query = text("SELECT title, content, region, station FROM operational_document_embeddings ORDER BY embedding <=> CAST(:vector AS vector) LIMIT 3")
            results = db.execute(search_query, {"vector": vector_str}).fetchall()
            
            if results:
                retrieved_docs = "UPLOADED DOCUMENT INTELLIGENCE:\n"
                for row in results:
                    clean_content = str(row.content).replace("<", "&lt;").replace(">", "&gt;")
                    retrieved_docs += f"--- [{row.title} | {row.region}/{row.station}] ---\n{clean_content}\n"
        except Exception as embed_err:
            db.rollback()
            diagnostic_errors.append(f"Vector Database Search Error: {str(embed_err)}")

        tactical_context = (
            f"Executing Officer: {current_user.fnum} {current_user.rank} {current_user.name}\n"
            f"User Security Tier: {user_tier_scope}\n\n"
            f"{live_data_context}\n\n"
            f"{retrieved_docs}\n\n"
            f"USER QUERY: {prompt}"
        )

        contents = [tactical_context]
        if file:
            image_bytes = await file.read()
            contents.append(
                types.Part.from_bytes(
                    data=image_bytes,
                    mime_type=file.content_type
                )
            )

        # 🟢 Expanded fallback chain for API compatibility
        candidate_models = [
            'gemini-3.8-flash',
            'gemini-3.5-flash',
            'gemini-3.1-flash-lite'
        ]
        response = None
        used_model = None
        last_exception = None

        for m in candidate_models:
            success = False
            for attempt in range(2):
                try:
                    response = client.models.generate_content(
                        model=m,
                        contents=contents,
                        config=types.GenerateContentConfig(system_instruction=system_rules)
                    )
                    used_model = m
                    success = True
                    break
                except Exception as mod_err:
                    last_exception = mod_err
                    time.sleep(1.5 * (attempt + 1))
            if success:
                break
            time.sleep(0.5)

        if not response:
            raise Exception(f"All Google AI servers are temporarily busy. Details: {str(last_exception)}")

        try:
            LogModel = getattr(models, 'AI_Command_Logs', getattr(models, 'AICommandLogs', None))
            if LogModel:
                new_ai_log = LogModel(
                    fnum=str(current_user.fnum or "UNKNOWN"),
                    prompt=str(prompt),
                    response=str(response.text if hasattr(response, 'text') else response),
                    target_region=str(target_region or current_user.region or "ALL REGIONS"),
                    target_station=str(target_station or current_user.station or "ALL STATIONS")
                )
                db.add(new_ai_log)
                db.commit()
        except Exception as db_err:
            db.rollback()

        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="REGISTER",
            module="TACTICAL_AI",
            target_id="AI_QUERY",
            changes_summary=f"{current_user.fnum} {current_user.rank} {current_user.name} submitted Tactical AI query prompt: \"{prompt}\"."
        )

        return {
            "response": response.text if hasattr(response, 'text') else str(response),
            "metadata": {
                "database_query_status": "Active" if (db_queries_allowed and can_run_db_query) else "Restricted / Disabled",
                "jurisdiction_tier": user_tier_scope,
                "structured_records_count": records_scanned,
                "ai_model_used": used_model,
                "diagnostic_errors": diagnostic_errors  
            }
        }

    except Exception as e:
        tracecode = traceback.format_exc()
        print(tracecode)
        raise HTTPException(status_code=500, detail=f"Google API Connectivity Issue: {str(e)}")

# ====================================================================
# CRASH TELEMETRY & BACKGROUND PROCESSING
# ====================================================================
class CrashTelemetryPayload(BaseModel):
    glitch_category: str
    page_name: str
    element_point: str
    description: str
    console_logs: list[str] = []
    network_errors: list[str] = []

async def send_email_notification(recipients: list[str], subject: str, html_body: str):
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    mail_user = os.getenv("MAIL_USERNAME")
    mail_pass = os.getenv("MAIL_PASSWORD")
    mail_from = os.getenv("MAIL_FROM", mail_user)

    if not mail_user or not mail_pass or not recipients:
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = mail_from
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
        server.login(mail_user, mail_pass)
        server.sendmail(mail_from, recipients, msg.as_string())

def process_and_diagnose_crash_bg(payload: CrashTelemetryPayload, fnum_val: str):
    """
    Background worker that independently commits AI crash diagnostics to AI_Command_Logs 
    and attempts high-command memo dispatch without cross-rollback failures.
    """
    # Skip normal client validation/auth errors (400, 401, 403, 422) to preserve AI quota
    telemetry_blob = f"{payload.glitch_category} {json.dumps(payload.network_errors)} {json.dumps(payload.console_logs)}".upper()
    if any(code in telemetry_blob for code in ["HTTP_400", "400 BAD REQUEST", "HTTP_401", "HTTP_403", "HTTP_422"]):
        return
    db_gen = get_db()
    logs_db_gen = get_logs_db()
    db = next(db_gen)
    logs_db = next(logs_db_gen)
    
    try:
        # 1. Identify User Details
        UserModel = getattr(models, 'Users', getattr(models, 'User', None))
        user_name = "Unknown Officer"
        if UserModel and fnum_val != "PUBLIC_VISITOR":
            user_record = db.query(UserModel).filter(func.trim(func.upper(UserModel.fnum)) == fnum_val.strip().upper()).first()
            if user_record:
                user_name = f"{user_record.rank or ''} {user_record.name or ''}".strip()

        # 2. AI Diagnosis Generation
        api_key = os.getenv("GEMINI_API_KEY")
        ai_diagnosis = "AI diagnostics unavailable (API Key missing or timeout)."
        prompt = (
            f"Analyze this KMP frontend system crash.\n"
            f"User: {fnum_val} ({user_name})\n"
            f"Page: {payload.page_name} | Element: {payload.element_point}\n"
            f"User Description: {payload.description}\n"
            f"Console Logs: {json.dumps(payload.console_logs)}\n"
            f"Network Errors: {json.dumps(payload.network_errors)}\n\n"
            "Provide a clean, plain-text technical report addressing strictly these 4 points:\n"
            "1. The Glitch: What exactly failed?\n"
            "2. The Location: Where in the UI or codebase is it happening?\n"
            "3. The User: Who experienced this?\n"
            "4. The Remedy: Actionable fix for the development/admin team."
        )
        
        if api_key and (payload.console_logs or payload.network_errors):
            client = genai.Client(api_key=api_key, http_options={'api_version': 'v1'})
            for m in ['gemini-3.8-flash', 'gemini-3.5-flash', 'gemini-3.1-flash-lite']:
                try:
                    response = client.models.generate_content(
                        model=m,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction="You are the KMP System Diagnostic AI. Return only the requested report concisely."
                        )
                    )
                    if response:
                        ai_diagnosis = response.text if hasattr(response, 'text') else str(response)
                        break
                except Exception as ai_err:
                    print(f"AI Auto-Diagnosis failed on {m}: {ai_err}")
                    continue

        # 3. 🟢 CRITICAL: Save to AI Command Logs Table and Commit Instantly
        try:
            LogModel = getattr(models, 'AI_Command_Logs', getattr(models, 'AICommandLogs', None))
            if LogModel:
                new_ai_log = LogModel(
                    fnum=fnum_val,
                    prompt=f"CRASH DIAGNOSTIC FOR {payload.page_name}: {payload.description} | CONSOLE: {json.dumps(payload.console_logs)}",
                    response=ai_diagnosis,
                    target_region="KMP HEADQUARTERS",
                    target_station="KMP HEADQUARTERS"
                )
                db.add(new_ai_log)
                db.commit() # Commit log immediately so it is never lost
        except Exception as log_err:
            db.rollback()
            print(f"⚠️ Failed to commit AI Command Log: {log_err}")

        # 4. Attempt Admin Communication Dispatch (Isolated in its own try/except)
        try:
            glitch_summary = (
                f"<div style='background-color: #fef2f2; border-left: 4px solid #b91c1c; padding: 15px; margin-bottom: 20px;'>"
                f"<h3 style='color: #991b1b; margin-top: 0;'>SYSTEM CRASH TELEMETRY</h3>"
                f"<p><strong>Category:</strong> {payload.glitch_category}</p>"
                f"<p><strong>Page Location:</strong> {payload.page_name}</p>"
                f"<p><strong>Trigger Element:</strong> {payload.element_point}</p>"
                f"</div>"
                f"<div style='background-color: #f8fafc; border: 1px solid #cbd5e1; padding: 15px; white-space: pre-wrap;'>"
                f"<h4 style='color: #1e293b; margin-top: 0;'>🤖 AI ROOT-CAUSE ANALYSIS</h4>"
                f"{ai_diagnosis}"
                f"</div>"
                f"<hr/><p style='font-size: 11px; color: #64748b;'><strong>Raw Console Trace:</strong><br/>{json.dumps(payload.console_logs)}</p>"
            )
            
            import pytz
            eat_tz = pytz.timezone("Africa/Nairobi")
            uganda_now = datetime.now(eat_tz).replace(tzinfo=None)

            AdminCommsModel = getattr(models, 'AdminCommunications', getattr(models, 'Admin_Communications', getattr(models, 'Admin_Communication', getattr(models, 'AdminCommunication', None))))
            if AdminCommsModel:
                new_dispatch = AdminCommsModel(
                    msg_ref=f"CRASH-{datetime.now().strftime('%Y%m%d%H%M%S')}-{fnum_val[:4]}",
                    sender_fnum="SYSTEM_AUTO",
                    sender_name="KMP AI DIAGNOSTICS",
                    target_audience="ADMINS_ONLY",
                    target_region="KMP HEADQUARTERS",
                    target_fnum="ROLE:SUPER_ADMIN,ROLE:ADMIN,ROLE:SYSTEM_MANAGER",
                    subject=f"⚠️ CRASH DETECTED: {payload.page_name} [{fnum_val}]",
                    message=glitch_summary,
                    message_type="TECHNICAL_GLITCH_ALERT",
                    status="ACTIVE",
                    created_at=uganda_now
                )
                db.add(new_dispatch)
                db.commit()
        except Exception as comm_err:
            db.rollback()
            print(f"⚠️ Failed to dispatch Admin Communication alert: {comm_err}")

# 5. Dispatch email asynchronously using a dedicated daemon thread
        try:
            high_command_emails = [
                email[0] for email in db.query(models.Users.email).filter(
                    models.Users.is_approved == True,
                    models.Users.email.isnot(None),
                    models.Users.role != 'REVOKED',
                    or_(
                        models.Users.role.in_(['SUPER_ADMIN', 'ASSISTANT_SUPER_ADMIN']),
                        func.upper(models.Users.position).like('%KMP COMMANDER%'),
                        func.upper(models.Users.position).like('%DEPUTY KMP COMMANDER%')
                    )
                ).all() if email[0] and "@" in email[0]
            ]
            
            if high_command_emails:
                email_html = f"""
                <div style="font-family: Arial, sans-serif; padding: 20px; border: 1px solid #e2e8f0; border-radius: 8px;">
                    <h2 style="color: #b91c1c; margin-top: 0;">SYSTEM CRASH TELEMETRY</h2>
                    {glitch_summary}
                </div>
                """
                
                # 🟢 FIX: Use a dedicated daemon thread instead of directly manipulating asyncio loops inside a BackgroundTask
                def run_crash_email_thread(emails, subject_line, html_content):
                    try:
                        import asyncio
                        # A fresh asyncio run block isolated in its own thread guarantees it won't clash with FastAPI
                        asyncio.run(
                            send_email_notification(
                                emails,
                                subject_line,
                                html_content
                            )
                        )
                    except Exception as e:
                        print(f"❌ Threaded crash alert email failed: {e}")

                import threading
                threading.Thread(
                    target=run_crash_email_thread, 
                    args=(
                        high_command_emails, 
                        f"⚠️ CRASH DETECTED: {payload.page_name} [{fnum_val}]", 
                        email_html
                    ),
                    daemon=True
                ).start()

        except Exception as mail_err:
            print(f"❌ Failed to query or dispatch automated glitch alert email: {mail_err}")

        # 5. Log System Activity
        try:
            record_neon_activity(
                logs_db=logs_db,
                fnum=fnum_val,
                action_type="REGISTER",
                module="FRONTEND_TELEMETRY",
                target_id="CRASH_REPORT",
                changes_summary=f"Automated AI crash diagnostic generated for page [{payload.page_name}] and routed to High Command."
            )
        except Exception as act_err:
            print(f"⚠️ Failed to record activity log: {act_err}")

    except Exception as e:
        print(f"🚨 Background Glitch Processor Critical Failure: {str(e)}")
    finally:
        db.close()
        logs_db.close()

@router.post("/report-crash")
async def report_client_crash(
    payload: CrashTelemetryPayload,
    background_tasks: BackgroundTasks,
    request: Request = None
):
    """
    Receives frontend telemetry payloads immediately, freeing the client browser, 
    and passes the data to the AI background worker for deep diagnostics and dispatch.
    """
    try:
        fnum_val = "PUBLIC_VISITOR"
        if request:
            auth_header = request.headers.get("Authorization")
            if auth_header and auth_header.startswith("Bearer "):
                token = auth_header.split(" ")[1]
                try:
                    from jose import jwt
                    from app.core import security
                    decoded = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
                    if decoded.get("sub"):
                        fnum_val = decoded.get("sub").strip().upper()
                except Exception:
                    pass

        # Hand off the heavy AI diagnostics and DB writing to the background task
        background_tasks.add_task(process_and_diagnose_crash_bg, payload=payload, fnum_val=fnum_val)

        return {"status": "success", "message": "Crash telemetry received. AI diagnostics in progress."}
    
    except Exception as e:
        print(f"🚨 Telemetry Receiver Failed: {str(e)}")
        return {"status": "error", "message": "Failed to queue crash telemetry."}
