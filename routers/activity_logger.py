# routers/activity_logger.py
from contextvars import ContextVar
from datetime import datetime
from urllib.parse import unquote
import asyncio
import base64
import json
import re
import time
import pytz
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from app import models, database

_RECENT_ACCESS_CACHE = {}

# Tracks whether the current request already committed an exact forensic log
_REQUEST_AUDIT_CTX: ContextVar[dict | None] = ContextVar("_REQUEST_AUDIT_CTX", default=None)

# Sensitive fields that must never appear in audit logs
_REDACTED_KEYS = {
    "password", "new_password", "old_password", "confirm_password",
    "hashed_password", "temporary_password", "archive_password",
    "zip_password", "passphrase", "token", "access_token",
    "refresh_token", "api_key", "authorization", "secret",
    "pin", "otp", "nin"
}

# Operational fields automatically extracted into pipe-delimited forensic segments
_FORENSIC_ID_KEYS = [
    ("fnum", "Target F/No"),
    ("target_fnum", "Target F/No"),
    ("delegatee_fnum", "Delegatee F/No"),
    ("ipps", "IPPS"),
    ("sd_ref", "SD Ref"),
    ("crb_no", "CRB No"),
    ("case_ref", "Case Ref"),
    ("exhibit_no", "Exhibit No"),
    ("serial_no", "Serial No"),
    ("archive_id", "Archive ID"),
    ("module", "Target Module"),
    ("domain", "Domain"),
    ("period_start", "Period Start"),
    ("period_end", "Period End"),
    ("delete_after_verify", "Prune Hot Rows"),
    ("date", "Record Date"),
    ("nature_of_accident", "Accident Nature"),
    ("nature_of_fire", "Fire Nature"),
    ("agric_crime_report", "Agric Item"),
    ("perm_key", "Clearance Key"),
    ("scope", "Control Scope"),
    ("suspect_name", "Suspect"),
    ("name", "Name"),
    ("rank", "Rank"),
    ("role", "Role Tier"),
    ("status", "Status"),
    ("station", "Station"),
    ("region", "Region"),
    ("division", "Division"),
    ("lockdown_type", "Lockdown Scope"),
    ("target_name", "Lockdown Target"),
    ("briefType", "Brief Focus"),
    ("absence_reason", "Absence Reason"),
    ("reason", "Official Reason"),
]


def _resolve_request_fnum(request: Request, page_access_payload: dict = None) -> str:
    """Resolves the authenticated officer's Force/Desk Number from payload, state, headers, or JWT."""
    fnum = (
        (page_access_payload or {}).get("fnum")
        or getattr(request.state, "user_fnum", None)
        or request.headers.get("X-User-Fnum", None)
    )

    if not fnum:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            try:
                token = auth_header.split(" ")[1]
                parts = token.split(".")
                if len(parts) >= 2:
                    payload_segment = parts[1]
                    padding = '=' * (-len(payload_segment) % 4)
                    decoded_bytes = base64.urlsafe_b64decode(payload_segment + padding)
                    payload = json.loads(decoded_bytes.decode('utf-8'))
                    fnum = payload.get("sub") or payload.get("fnum") or payload.get("username")
            except Exception:
                pass

    return str(fnum or "SYSTEM_OFFICER").strip().upper()


def set_exact_audit(
    request: Request,
    action: str,
    summary: str,
    module: str = None,
    target_id: str = None,
):
    """
    Attaches an exact forensic summary to `request.state` from any route handler
    without requiring `logs_db` to be injected directly.
    """
    request.state.exact_audit = {
        "action": str(action or "ACTION").strip().upper(),
        "summary": str(summary or "").strip(),
        "module": str(module).strip().upper() if module else None,
        "target_id": target_id,
    }


def build_model_diff(
    orm_obj,
    ignore_fields: set = None,
    max_len: int = 120,
) -> str:
    """
    Inspects a dirty SQLAlchemy ORM object BEFORE `db.commit()` and returns a
    pipe-delimited `field: 'old' -> 'new'` summary of exact modified values.
    """
    if orm_obj is None:
        return ""

    skip = {"updated_at", "created_at", "last_seen", "last_login"} | _REDACTED_KEYS
    if ignore_fields:
        skip |= {f.lower() for f in ignore_fields}

    try:
        state = sa_inspect(orm_obj)
    except Exception:
        return ""

    changes = []
    for attr in state.attrs:
        key = attr.key
        if key.lower() in skip or key.startswith("_"):
            continue
        hist = attr.history
        if not hist.has_changes():
            continue

        old_val = hist.deleted[0] if hist.deleted else None
        new_val = hist.added[0] if hist.added else None
        if old_val == new_val:
            continue

        old_str = str(old_val if old_val is not None else "EMPTY")
        new_str = str(new_val if new_val is not None else "EMPTY")
        if len(old_str) > max_len:
            old_str = old_str[:max_len] + "..."
        if len(new_str) > max_len:
            new_str = new_str[:max_len] + "..."

        changes.append(f"{key}: '{old_str}' -> '{new_str}'")

    return " | ".join(changes)


def record_neon_activity(
    logs_db: Session,
    fnum: str,
    action_type: str,
    module: str,
    target_id: str = None,
    changes_summary: str = None
):
    """
    Directly commits a granular forensic event into the NeonDB ActivityLogs branch
    and signals the middleware not to write a duplicate fallback entry.
    """
    ctx = _REQUEST_AUDIT_CTX.get()
    if isinstance(ctx, dict):
        ctx["logged"] = True

    if not logs_db:
        return

    try:
        eat_tz = pytz.timezone('Africa/Nairobi')
        timestamp_now = datetime.now(eat_tz).replace(tzinfo=None)

        upper_action = str(action_type or "ACTION").strip().upper()
        upper_module = str(module or "GENERAL").strip().upper().replace("-", "_")
        clean_fnum = str(fnum or "SYSTEM").strip().upper()

        # Filter out noisy background polls and passive status probes
        target_str = str(target_id or "").lower()
        if any(noise in target_str for noise in [
            "/ping", "/poll", "/notifications", "/unread", "/favicon.ico",
            "/users/online", "/heartbeat", "/stats/freshness",
            "/archive/access", "/kill-switch/status", "/db-query-status", "/lockdown/status"
        ]):
            return

        details = changes_summary or f"Officer [{clean_fnum}] performed action '{upper_action}' on module '{upper_module}'."

        new_activity = models.Activity_Logs(
            fnum=clean_fnum,
            action=upper_action,
            module=upper_module,
            details=details,
            created_at=timestamp_now
        )

        logs_db.add(new_activity)
        logs_db.commit()
    except Exception as e:
        try:
            logs_db.rollback()
        except Exception:
            pass
        print(f"⚠️ NeonDB Granular Activity Log Error: {str(e)}")


def _resolve_module_label(path_lower: str):
    """Maps API paths to clean (MODULE_CODE, human_label) pairs."""
    if "verify-export" in path_lower or "forensic" in path_lower:
        return "SECURITY_VAULT", "Export Forensic Verifier"
    if "general-documents" in path_lower or "general-docs" in path_lower or "document-archive" in path_lower or "document_archive" in path_lower or "document" in path_lower or "reports_hub" in path_lower:
        return "GENERAL_DOCUMENTS", "Documents & Reports"
    if "nominal-roll" in path_lower or "nominal_roll" in path_lower or "/hr" in path_lower:
        return "NOMINAL_ROLL", "Nominal Roll / HR"
    if "/archive/" in path_lower or path_lower.endswith("/archive") or "cold-archive" in path_lower or "cold_archive" in path_lower:
        return "COLD_ARCHIVE", "Cold Archive Vault"
    if "case-statements" in path_lower or "case_statements" in path_lower:
        return "CASE_STATEMENTS", "Case Statements"
    if "crime-reports" in path_lower or "crime" in path_lower or path_lower.endswith("/reports"):
        return "CRIME_REGISTRY", "Crime Registry"
    if "accidents" in path_lower:
        return "ACCIDENT_STATISTICS", "Traffic & Accidents Statistics"
    if "/fires" in path_lower or "fire-stats" in path_lower or "fire_statistics" in path_lower:
        return "FIRE_STATISTICS", "Fire & Rescue Statistics"
    if "agric" in path_lower:
        return "AGRICULTURAL_STATISTICS", "Agricultural Crimes Statistics"
    if "statistics" in path_lower or "/stats" in path_lower:
        return "OPERATIONAL_STATISTICS", "Operational Statistics"
    if "suspect-lockup" in path_lower or "suspect_lockup" in path_lower:
        return "SUSPECT_LOCKUP", "Case-Embedded Suspect Lock-up"
    if "lockup" in path_lower:
        return "LOCKUP_MATRIX", "Daily Lock-up Matrix (Cell Census)"
    if "prisoner-property" in path_lower or "prisoner_property" in path_lower:
        return "PRISONER_PROPERTY", "Prisoner Property"
    if "exhibit" in path_lower:
        return "IMPOUNDED_EXHIBITS", "Impounded Exhibits"
    if "eru" in path_lower or "/999" in path_lower:
        return "ERU_999", "999 Emergency Response Unit"
    if "interop" in path_lower:
        return "INTEROPERABILITY", "Interoperability Hub"
    if "/ai/" in path_lower:
        return "AI_COMMAND_CONSOLE", "AI Command Console"
    if "establishment" in path_lower:
        return "ESTABLISHMENTS", "Establishments"
    if "stories" in path_lower or "success" in path_lower:
        return "SUCCESS_STORIES", "Success Stories"
    if "communication" in path_lower or "comm" in path_lower or "admin_communication" in path_lower:
        return "COMMAND_COMMUNICATIONS", "Command Communications"
    if "account-activity" in path_lower:
        return "ACCOUNT_ACTIVITY_HISTORY", "Account Activity History"
    if "audit" in path_lower:
        return "AUDIT_LOGS", "Audit Logs"
    if "export-master" in path_lower or "database/export" in path_lower:
        return "EXCEL_EXPORTS", "Master Database"
    if "create-charge-office" in path_lower:
        return "USER_ACCOUNTS", "Charge Office Desk Provisioning"
    if "/auth/charge-office" in path_lower:
        return "USER_AUTHENTICATION", "Charge Office Shift Handover"
    if "charge-office" in path_lower or "charge_office" in path_lower or "handover" in path_lower:
        return "CHARGE_OFFICE_HANDOVER", "Charge Office Handover"
    if "users" in path_lower or "approve" in path_lower or "request" in path_lower or "approvals" in path_lower:
        return "USER_ACCOUNTS", "User Accounts & Access"

    parts = [p for p in path_lower.strip("/").split("/") if p and p not in ("api", "v1")]
    raw = parts[0] if parts else "GENERAL_SYSTEM"
    return raw.upper().replace("-", "_"), raw.replace("-", " ").title()


def _extract_forensic_segments(path: str, query_params: dict, payload: dict) -> list[str]:
    """
    Extracts non-sensitive operational identifiers from URL path segments, query params,
    and JSON payloads as pipe-delimited dossier fields.
    """
    segments = []
    seen_labels = set()

    combined = {}
    if isinstance(query_params, dict):
        combined.update(query_params)
    if isinstance(payload, dict):
        combined.update(payload)

    # Extract target identifier from URL path (e.g., /users/A%2F2408/access -> A/2408)
    path_parts = [p for p in path.strip("/").split("/") if p not in ("api", "v1")]
    if len(path_parts) >= 2:
        action_suffixes = {
            "access", "revoke", "permanent-delete", "force-password",
            "approve", "reject", "export", "download", "toggle", "run", "query"
        }
        candidate = path_parts[-2] if path_parts[-1].lower() in action_suffixes else path_parts[-1]
        candidate = unquote(candidate).strip()
        if candidate and not candidate.isdigit() and len(candidate) <= 45:
            segments.append(f"Target Ref: {candidate}")
            seen_labels.add("Target Ref")

    for key, label in _FORENSIC_ID_KEYS:
        if key.lower() in _REDACTED_KEYS or label in seen_labels:
            continue
        val = combined.get(key)
        if val is None or val == "" or isinstance(val, (dict, list)):
            continue
        clean_val = str(val).strip()
        if clean_val:
            if len(clean_val) > 140:
                clean_val = clean_val[:140] + "..."
            segments.append(f"{label}: {clean_val}")
            seen_labels.add(label)

    # Summarize bulk clearance target counts when bulk-access is invoked
    fnums_list = combined.get("fnums")
    if isinstance(fnums_list, list) and fnums_list:
        segments.append(f"Affected Officers: {len(fnums_list)}")

    # Summarize granted/revoked clearance keys if permissions matrix was updated
    perms = combined.get("permissions")
    if isinstance(perms, dict) and perms:
        granted = [k for k, v in perms.items() if v is True and not k.startswith("_")]
        revoked = [k for k, v in perms.items() if v is False and not k.startswith("_")]
        if granted:
            segments.append(f"Granted Keys: {', '.join(granted[:8])}{'...' if len(granted) > 8 else ''}")
        if revoked:
            segments.append(f"Revoked Keys: {', '.join(revoked[:8])}{'...' if len(revoked) > 8 else ''}")

    return segments


def _write_middleware_audit_sync(
    fnum: str,
    method: str,
    path: str,
    file_detail: str = None,
    page_access_payload: dict = None,
    query_params: dict = None,
    request_payload: dict = None,
    exact_audit: dict = None,
):
    """Runs synchronous DB lookup and audit insert in a worker thread so the async event loop never blocks."""
    path_lower = path.lower()

    # Handle explicit PAGE_ACCESS / TAB VIEW logs from frontend with a 15s deduplication guard
    if page_access_payload:
        raw_act = str(page_access_payload.get("action") or "PAGE_ACCESS").strip().upper()
        raw_mod = str(page_access_payload.get("module") or "home").strip()
        raw_det = str(page_access_payload.get("details") or "").strip()
        cache_key = f"{fnum.upper()}:{raw_act}:{raw_mod.lower()}:{raw_det.lower()}"
        now_ts = time.monotonic()
        last_ts = _RECENT_ACCESS_CACHE.get(cache_key, 0)
        if now_ts - last_ts < 15.0:
            return
        _RECENT_ACCESS_CACHE[cache_key] = now_ts
        if len(_RECENT_ACCESS_CACHE) > 2000:
            _RECENT_ACCESS_CACHE.clear()
        path_lower = f"/api/v1/{raw_mod.lower()}"

    # Lookup Officer Rank & Name from database for forensic accuracy
    officer_rank = "OFFICER"
    officer_name = ""
    main_db = None
    try:
        main_db = database.SessionLocal()
        UserModal = getattr(models, 'Users', getattr(models, 'User', None))
        if UserModal:
            user_obj = main_db.query(UserModal).filter(UserModal.fnum == fnum).first()
            if not user_obj and hasattr(UserModal, 'fNum'):
                user_obj = main_db.query(UserModal).filter(UserModal.fNum == fnum).first()
            if user_obj:
                officer_rank = getattr(user_obj, 'rank', 'OFFICER') or 'OFFICER'
                officer_name = getattr(user_obj, 'name', '') or ''
    except Exception:
        pass
    finally:
        if main_db:
            try:
                main_db.close()
            except Exception:
                pass

    officer_signature = f"{fnum} {officer_rank} {officer_name}".strip()
    module_name, module_label = _resolve_module_label(path_lower)

    # 0. Exact route-supplied forensic summary takes top priority
    if exact_audit and exact_audit.get("summary"):
        action_type = exact_audit.get("action") or "ACTION"
        module_name = exact_audit.get("module") or module_name
        narrative = exact_audit["summary"]

    elif page_access_payload:
        action_type = str(page_access_payload.get("action") or "ACCESS").strip().upper()
        custom_details = str(page_access_payload.get("details") or "").strip()
        if custom_details:
            narrative = f"Officer [{officer_signature}] {custom_details[0].lower() + custom_details[1:]}"
        else:
            narrative = f"Officer [{officer_signature}] accessed {module_label} ({page_access_payload.get('module')})."

    # 1. Authentication & Session Events
    elif "log-logout" in path_lower or "logout" in path_lower:
        module_name = "USER_AUTHENTICATION"
        action_type = "LOGOUT"
        narrative = f"Officer [{officer_signature}] signed out of the system."
    elif "log-timeout" in path_lower:
        module_name = "USER_AUTHENTICATION"
        action_type = "SESSION_TIMEOUT"
        narrative = f"Officer [{officer_signature}] was automatically logged out due to inactivity timeout."
    elif "login" in path_lower or "log-session" in path_lower:
        module_name = "USER_AUTHENTICATION"
        action_type = "LOGIN"
        narrative = f"Officer [{officer_signature}] signed in to the system."

    # 2. Forensic Verification & Cold Archive Sealing
    elif "verify-export" in path_lower:
        module_name = "SECURITY_VAULT"
        action_type = "VERIFY_EXPORT_INTEGRITY"
        file_part = f" file '{file_detail}'" if file_detail else ""
        narrative = f"Officer [{officer_signature}] ran forensic export verification on{file_part} ({path})."
    elif "/archive/run" in path_lower:
        module_name = "SECURITY_VAULT"
        action_type = "COLD_ARCHIVE_SEALED"
        narrative = f"Officer [{officer_signature}] sealed a Cold Archive snapshot to S3 ({path})."

    # 3. Exports & Downloads
    elif "export" in path_lower or "download" in path_lower:
        action_type = "EXPORT"
        file_part = f" file '{file_detail}'" if file_detail else " data"
        narrative = f"Officer [{officer_signature}] exported/downloaded{file_part} from {module_label} ({path})."

    # 4. Deletions & Revocations
    elif method == "DELETE" or "revoke" in path_lower or "delete" in path_lower:
        action_type = "REVOKE" if "revoke" in path_lower else "DELETE"
        if "permanent-delete" in path_lower:
            narrative = f"Officer [{officer_signature}] permanently purged an account in {module_label} ({path})."
        elif "revoke" in path_lower:
            narrative = f"Officer [{officer_signature}] revoked user access ({path})."
        else:
            narrative = f"Officer [{officer_signature}] deleted a record in {module_label} ({path})."

    # 5. Approvals, Password Changes, & Updates
    elif method in ["PUT", "PATCH"]:
        if "force-password" in path_lower:
            module_name = "PASSWORD_RESETS"
            action_type = "FORCE_PASSWORD_RESET"
            narrative = f"Officer [{officer_signature}] executed an administrative password override ({path})."
        elif "password" in path_lower:
            module_name = "PASSWORD_RESETS"
            action_type = "PASSWORD_CHANGE"
            narrative = f"Officer [{officer_signature}] changed or reset a security password ({path})."
        elif "approve" in path_lower:
            action_type = "APPROVE"
            narrative = f"Officer [{officer_signature}] approved a pending request in {module_label} ({path})."
        elif "bulk-access" in path_lower:
            action_type = "BULK_UPDATE_CLEARANCE"
            narrative = f"Officer [{officer_signature}] executed a bulk clearance column update ({path})."
        elif "/access" in path_lower:
            action_type = "UPDATE_CLEARANCE"
            narrative = f"Officer [{officer_signature}] modified role tier or clearance permissions ({path})."
        else:
            action_type = "UPDATE"
            narrative = f"Officer [{officer_signature}] updated a record in {module_label} ({path})."

    # 6. Creations, Uploads, Kill Switches, & Dispatches
    elif method == "POST":
        if "upload" in path_lower:
            action_type = "UPLOAD"
            file_part = f" '{file_detail}'" if file_detail else ""
            narrative = f"Officer [{officer_signature}] uploaded file{file_part} to {module_label} ({path})."
        elif "approve" in path_lower or "execute-reset" in path_lower:
            action_type = "APPROVE"
            narrative = f"Officer [{officer_signature}] authorized a request in {module_label} ({path})."
        elif "trigger-briefs" in path_lower:
            action_type = "DISPATCH_BRIEFING"
            narrative = f"Officer [{officer_signature}] dispatched tactical command briefings ({path})."
        elif "toggle-maintenance" in path_lower:
            action_type = "LOCKDOWN_CONTROL"
            narrative = f"Officer [{officer_signature}] toggled system maintenance lockdown ({path})."
        elif "toggle-db-query" in path_lower:
            action_type = "AI_KILL_SWITCH"
            narrative = f"Officer [{officer_signature}] toggled AI database query kill switch ({path})."
        elif "interop" in path_lower and "kill-switch" in path_lower:
            module_name = "INTEROPERABILITY"
            action_type = "INTEROP_KILL_SWITCH"
            narrative = f"Officer [{officer_signature}] toggled the universal Interoperability kill switch ({path})."
        elif "communication" in path_lower:
            action_type = "DISPATCH"
            narrative = f"Officer [{officer_signature}] dispatched a command communication ({path})."
        elif "create-charge-office" in path_lower:
            module_name = "USER_ACCOUNTS"
            action_type = "PROVISION_CHARGE_OFFICE"
            narrative = f"Officer [{officer_signature}] provisioned a new Charge Office desk account ({path})."
        elif "/auth/charge-office" in path_lower:
            module_name = "USER_AUTHENTICATION"
            action_type = "CHARGE_OFFICE_SHIFT_HANDOVER"
            narrative = f"Officer [{officer_signature}] executed a Charge Office shift handover ({path})."
        elif "charge-office" in path_lower or "charge_office" in path_lower or "handover" in path_lower:
            module_name = "CHARGE_OFFICE_HANDOVER"
            action_type = "CHARGE_OFFICE_HANDOVER"
            narrative = f"Officer [{officer_signature}] recorded a Charge Office handover ({path})."
        else:
            action_type = "CREATE"
            narrative = f"Officer [{officer_signature}] created/submitted a new entry in {module_label} ({path})."

    else:
        return

    # Append extracted forensic identifiers as pipe-delimited dossier segments
    if not exact_audit and not page_access_payload:
        extra_segments = _extract_forensic_segments(path, query_params or {}, request_payload or {})
        if extra_segments:
            narrative = f"{narrative} | " + " | ".join(extra_segments)

    # Commit to NeonDB logs branch cleanly
    logs_db = None
    try:
        logs_db = database.LogsSessionLocal()
        record_neon_activity(
            logs_db=logs_db,
            fnum=fnum,
            action_type=action_type,
            module=module_name,
            target_id=(exact_audit or {}).get("target_id") or path,
            changes_summary=narrative
        )
    except Exception:
        pass
    finally:
        if logs_db:
            try:
                logs_db.close()
            except Exception:
                pass


class SystemActivityMiddleware(BaseHTTPMiddleware):
    """
    Records PAGE_ACCESS/TAB VIEW events and concrete operational actions
    with extracted forensic identifiers, and binds the active actor context
    so universal SQLAlchemy ORM hooks capture field-level Before -> After diffs.
    """
    async def dispatch(self, request: Request, call_next):
        from routers.universal_forensic_hooks import set_forensic_actor, reset_forensic_actor

        path = request.url.path
        path_lower = path.lower()
        method = request.method.upper()

        is_activity_post = (
            method == "POST"
            and path_lower.rstrip("/").endswith("/api/v1/activity-logs")
        )

        page_access_payload = None
        request_payload = None

        content_type = (request.headers.get("content-type") or "").lower()
        if method in ("POST", "PUT", "PATCH") and path.startswith("/api/") and "application/json" in content_type:
            try:
                content_len = int(request.headers.get("content-length") or 0)
            except ValueError:
                content_len = 0

            if content_len <= 65536:
                try:
                    raw_body = await request.body()
                    if raw_body and len(raw_body) <= 65536:
                        parsed = json.loads(raw_body.decode("utf-8"))
                        if isinstance(parsed, dict):
                            if is_activity_post:
                                act_upper = str(parsed.get("action", "")).strip().upper()
                                if act_upper in ("PAGE_ACCESS", "TAB VIEW", "ACCESS"):
                                    page_access_payload = parsed
                            else:
                                request_payload = parsed
                except Exception:
                    pass

        resolved_fnum = _resolve_request_fnum(request, page_access_payload)

        actor_token = set_forensic_actor(fnum=resolved_fnum, path=path)
        ctx_token = _REQUEST_AUDIT_CTX.set({"logged": False})
        try:
            response = await call_next(request)
            audit_ctx = _REQUEST_AUDIT_CTX.get() or {}
        finally:
            _REQUEST_AUDIT_CTX.reset(ctx_token)
            reset_forensic_actor(actor_token)

        if response.status_code >= 400:
            return response

        # Skip fallback logging if the route or universal ORM hook already logged an exact forensic event
        if audit_ctx.get("logged"):
            return response

        if (
            method == "OPTIONS"
            or not path.startswith("/api/")
            or any(skip in path_lower for skip in [
                "/static/", "/favicon.ico", "/docs", "/openapi.json",
                "/heartbeat", "/ping", "/users/online",
                "/stats/freshness", "/archive/access",
                "/kill-switch/status", "/db-query-status", "/lockdown/status"
            ])
        ):
            return response

        # If it's /activity-logs, only proceed if it's a PAGE_ACCESS / TAB VIEW event
        if "/activity-logs" in path_lower and not page_access_payload:
            return response

        # Ignore passive GET requests unless it is an explicit export or download
        if method == "GET" and not page_access_payload:
            if not any(action in path_lower for action in ["export", "download"]):
                return response

        file_detail = getattr(request.state, "audit_detail", None)
        if not file_detail:
            disposition = response.headers.get("content-disposition", "")
            match = re.search(r'filename="?([^";]+)"?', disposition, re.IGNORECASE)
            if match:
                file_detail = match.group(1).strip()

        exact_audit = getattr(request.state, "exact_audit", None)
        query_dict = dict(request.query_params) if request.query_params else {}

        await asyncio.to_thread(
            _write_middleware_audit_sync,
            resolved_fnum,
            method,
            path,
            file_detail,
            page_access_payload,
            query_dict,
            request_payload,
            exact_audit,
        )

        return response


# Compatibility alias
def log_independent_activity(logs_db: Session, fnum: str, action: str, module: str, details: str):
    """Legacy wrapper mapping to record_neon_activity for backward compatibility."""
    record_neon_activity(
        logs_db=logs_db,
        fnum=fnum,
        action_type=action,
        module=module,
        target_id="LEGACY_ACTION",
        changes_summary=details
    )
