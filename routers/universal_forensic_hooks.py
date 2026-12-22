# routers/universal_forensic_hooks.py
from contextvars import ContextVar
from datetime import datetime
import json
import pytz
from sqlalchemy import event, inspect as sa_inspect
from sqlalchemy.orm import Session

from app import models, database
from routers.activity_logger import _REQUEST_AUDIT_CTX, _REDACTED_KEYS

# Holds the active request's authenticated actor ("A/2408", "AIP", "AFEDRA VINCENT", "/api/v1/...")
_ACTOR_CONTEXT: ContextVar[dict | None] = ContextVar("_ACTOR_CONTEXT", default=None)

# Ordered priority list for identifying what record was touched on any table
_ENTITY_REF_FIELDS = [
    ("filename", "File"),
    ("file_name", "File"),
    ("original_filename", "File"),
    ("doc_title", "Document"),
    ("title", "Title"),
    ("subject", "Subject"),
    ("sd_ref", "SD Ref"),
    ("crb_no", "CRB No"),
    ("case_ref", "Case Ref"),
    ("exhibit_no", "Exhibit No"),
    ("fnum", "F/No"),
    ("fNum", "F/No"),
    ("ipps", "IPPS"),
    ("serial_no", "Serial No"),
    ("suspect_name", "Suspect"),
    ("station", "Station"),
    ("name", "Name"),
    ("id", "Record ID"),
]

# Maps SQLAlchemy __tablename__ to clean forensic module names
_TABLE_MODULE_MAP = {
    "crime_reports": ("CRIME_REGISTRY", "Crime Report"),
    "crimereports": ("CRIME_REGISTRY", "Crime Report"),
    "reports": ("CRIME_REGISTRY", "Crime Report"),
    "general_documents": ("GENERAL_DOCUMENTS", "General Document"),
    "documents": ("GENERAL_DOCUMENTS", "Document"),
    "command_templates": ("COMMAND_TEMPLATES", "Command Template File"),
    "statistics": ("OPERATIONAL_STATISTICS", "Operational Statistic"),
    "agric_crimes": ("OPERATIONAL_STATISTICS", "Agricultural Crime Record"),
    "lockups": ("SUSPECT_LOCKUP", "Suspect Lock-up Record"),
    "suspect_lockups": ("SUSPECT_LOCKUP", "Suspect Lock-up Record"),
    "exhibits": ("IMPOUNDED_EXHIBITS", "Impounded Exhibit"),
    "impounded_exhibits": ("IMPOUNDED_EXHIBITS", "Impounded Exhibit"),
    "nominal_roll": ("NOMINAL_ROLL", "Nominal Roll Officer Record"),
    "nominal_roll_archives": ("NOMINAL_ROLL", "Archived Officer Record"),
    "establishments": ("ESTABLISHMENTS", "Establishment Record"),
    "success_stories": ("SUCCESS_STORIES", "Success Story"),
    "communications": ("COMMAND_COMMUNICATIONS", "Command Communication"),
    "admin_communication": ("COMMAND_COMMUNICATIONS", "Command Communication"),
    "admin_communications": ("COMMAND_COMMUNICATIONS", "Command Communication"),
    "communication_reads": ("COMMAND_COMMUNICATIONS", "Command Communication Read Receipt"),
    "users": ("USER_ACCOUNTS", "Officer User Account"),
    "modification_requests": ("USER_ACCOUNTS", "HR Modification Request"),
    "password_resets": ("PASSWORD_RESETS", "Password Reset Request"),
    "charge_office_handovers": ("CHARGE_OFFICE_HANDOVER", "Charge Office Handover"),
    "eru_999_incidents": ("ERU_999", "999 ERU Incident"),
    "interop_case_links": ("INTEROP_GATEWAY", "Interoperability Case Link"),
    "prisoner_property_app": ("PRISONER_PROPERTY", "Prisoner Property Record"),
}

# Tables that should never trigger recursive or ephemeral telemetry audit logging
# (charge_office_handovers and system_config remain audited)
_IGNORED_TABLES = {
    "activity_logs",
    "audit_logs",
    "deleted_account_archives",
    "alembic_version",
    "ai_command_logs",
    "charge_office_desk_sessions",
    "session_logs",
    "user_sessions",
    "refresh_tokens",
}

# System-managed / presence / OTP / ephemeral columns (not human-initiated edits)
_AUTO_SYSTEM_COLS = {
    "updated_at",
    "created_at",
    "last_seen",
    "last_seen_at",
    "last_login",
    "last_login_at",
    "last_active",
    "last_active_at",
    "last_activity",
    "last_activity_at",
    "last_ping_at",
    "last_heartbeat",
    "heartbeat_at",
    "is_online",
    "online_status",
    "unread_count",
    "read_at",
    "last_read_at",
    "otp_code",
    "otp_hash",
    "otp_expires_at",
    "otp_attempts",
    "otp_sent_at",
    "shift_expires_at",
    "session_token",
    "refresh_token",
    "jti",
    "co_jti",
}

# Ephemeral keys inside users.permissions JSON that should not appear as clearance edits
_IGNORED_PERM_KEYS = {
    "last_active_at",
    "last_seen",
    "last_seen_at",
    "last_ping_at",
    "unread_count",
}

# Human-readable labels for users.permissions JSON keys
_PERMISSION_LABELS = {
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
    "interop_revoked": "Interoperability page",
    "interop_access": "Interoperability Hub access",
    "interop_dispatch": "Interoperability dispatch privilege",
    "interop_execute_disposal": "Exhibit disposal execution privilege",
    "interop_portfolio_all": "Interoperability global portfolio",
    "acc_approvals": "Access & Command Approvals page",
    "acc_consolidated": "Consolidated Entries ledger",
    "export_data": "Database Export privilege",
    "export_logs": "Audit Logs Export privilege",
    "global_observer": "Global Observer (Read-Only) clearance",
    "global_open": "Global Open Jurisdiction clearance",
    "bypass_jurisdiction": "Jurisdiction Bypass clearance",
    "ai_hr_access": "AI Nominal Roll query access",
    "ai_hr_confidential": "AI Confidential HR query access",
    "can_approve": "Delegated Command Approval power",
    "system_admin": "System Administrator clearance",
}

# Automatic polling / heartbeat route segments (matched with trailing slash boundaries)
_IGNORED_ROUTE_SEGMENTS = (
    "/heartbeat/",
    "/users/online/",
    "/ping-unread/",
    "/unread-count/",
    "/desks/status/",
    "/db-query-status/",
    "/personal-db-query/reset/",
    "/log-session/",
    "/activity-logs/",
    "/health/",
    "/keepalive/",
    "/ping/",
)

_HOOKS_INSTALLED = False


def _is_ignored_route(route_path: str) -> bool:
    norm = (route_path or "").split("?")[0].rstrip("/").lower()
    if not norm:
        return False
    bounded = f"{norm}/"
    return any(seg in bounded for seg in _IGNORED_ROUTE_SEGMENTS)


def _is_system_actor(actor: dict | None) -> bool:
    if not actor:
        return True
    fnum = str(actor.get("fnum") or "").strip().upper()
    return fnum in ("", "SYSTEM", "SYSTEM_AUTO")


def set_forensic_actor(fnum: str, rank: str = "", name: str = "", path: str = ""):
    """Called once per request by middleware so ORM hooks know who executed the DB change."""
    return _ACTOR_CONTEXT.set({
        "fnum": str(fnum or "SYSTEM").strip().upper(),
        "rank": str(rank or "").strip(),
        "name": str(name or "").strip(),
        "path": str(path or "").strip(),
    })


def reset_forensic_actor(token):
    if token is not None:
        _ACTOR_CONTEXT.reset(token)


def _extract_entity_badge(orm_obj) -> str:
    """Extracts human-readable operational keys (File, SD Ref, F/No, Exhibit No, Station, etc.) from an ORM row."""
    parts = []
    seen = set()
    for attr, label in _ENTITY_REF_FIELDS:
        if label in seen or not hasattr(orm_obj, attr):
            continue
        val = getattr(orm_obj, attr, None)
        if val is None or str(val).strip() == "":
            continue
        parts.append(f"{label}: {str(val).strip()}")
        seen.add(label)
        if len(parts) >= 3:
            break
    return " | ".join(parts)


def _format_val(val, max_len: int = 110) -> str:
    if val is None or val == "":
        return "EMPTY"
    if isinstance(val, (dict, list)):
        try:
            text = json.dumps(val, default=str)
        except Exception:
            text = str(val)
    else:
        text = str(val)
    return text if len(text) <= max_len else text[:max_len] + "..."


def _capture_session_changes(session: Session) -> list[dict]:
    """
    Inspects `session.new`, `session.dirty`, and `session.deleted` right before `db.commit()`
    and builds structured forensic event payloads. Filters out automatic polling/presence updates
    and tags background/non-HTTP mutations as SYSTEM_AUTO / SYSTEM_<ACTION>.
    """
    actor = _ACTOR_CONTEXT.get()
    route_path = (actor or {}).get("path") or ""

    # Skip automatic heartbeat/polling routes completely
    if _is_ignored_route(route_path):
        session.info["_suppressed_auto_audit"] = True
        return []

    is_system = _is_system_actor(actor)
    if is_system:
        actor_fnum = "SYSTEM_AUTO"
        actor_prefix = "System [AUTOMATIC]"
    else:
        actor_fnum = (actor or {}).get("fnum") or "SYSTEM"
        actor_sig = " ".join(
            p for p in [actor_fnum, (actor or {}).get("rank"), (actor or {}).get("name")] if p
        ).strip()
        actor_prefix = f"Officer [{actor_sig}]"

    redacted_lower = {str(k).lower() for k in _REDACTED_KEYS}
    skip_cols = _AUTO_SYSTEM_COLS | redacted_lower
    captured = []
    saw_auto_only_change = False

    # 1. INSERTED RECORDS
    for obj in list(session.new):
        table = getattr(obj, "__tablename__", "").lower()
        if not table or table in _IGNORED_TABLES:
            continue
        mod_code, entity_label = _TABLE_MODULE_MAP.get(table, (table.upper(), table.replace("_", " ").title()))
        badge = _extract_entity_badge(obj)

        field_snippets = []
        try:
            mapper = sa_inspect(obj).mapper
            for col in mapper.column_attrs:
                key = col.key
                if key.lower() in skip_cols or key.startswith("_") or key in ("id", "permissions"):
                    continue
                val = getattr(obj, key, None)
                if val is not None and str(val).strip() != "":
                    field_snippets.append(f"{key}: '{_format_val(val, 80)}'")
                if len(field_snippets) >= 6:
                    break
        except Exception:
            pass

        summary = f"{actor_prefix} CREATED {entity_label}"
        if badge:
            summary += f" [{badge}]"
        if field_snippets:
            summary += " | " + " | ".join(field_snippets)
        if route_path:
            summary += f" | Route: {route_path}"
        elif is_system:
            summary += " | Origin: BACKGROUND_JOB"

        captured.append({
            "fnum": actor_fnum,
            "action": "SYSTEM_CREATE" if is_system else "CREATE",
            "module": mod_code,
            "details": summary,
        })

    # 2. UPDATED RECORDS (Exact Field-by-Field Before -> After Diff)
    for obj in list(session.dirty):
        if not session.is_modified(obj, include_collections=False):
            continue
        table = getattr(obj, "__tablename__", "").lower()
        if not table or table in _IGNORED_TABLES:
            continue
        mod_code, entity_label = _TABLE_MODULE_MAP.get(table, (table.upper(), table.replace("_", " ").title()))
        badge = _extract_entity_badge(obj)

        diffs = []
        row_had_auto_change = False
        try:
            state = sa_inspect(obj)
            for attr in state.attrs:
                key = attr.key
                if key.startswith("_"):
                    continue
                hist = attr.history
                if not hist.has_changes():
                    continue
                if key.lower() in _AUTO_SYSTEM_COLS:
                    row_had_auto_change = True
                    continue
                if key.lower() in redacted_lower:
                    continue

                old_val = hist.deleted[0] if hist.deleted else None
                new_val = hist.added[0] if hist.added else None
                if old_val == new_val:
                    continue

                if key == "permissions" and isinstance(old_val, dict) and isinstance(new_val, dict):
                    # Skip duplicate raw diff when admin_users.py already logs the surgical ACCESS_MATRIX entry
                    if "/admin/users/" in route_path and ("/access" in route_path or "/bulk-access" in route_path):
                        row_had_auto_change = True
                        continue

                    all_keys = set(old_val.keys()) | set(new_val.keys())
                    for pk in sorted(all_keys):
                        if pk.startswith("_") or pk.lower() in _IGNORED_PERM_KEYS or pk == "super_admin_locks":
                            row_had_auto_change = True
                            continue
                        old_b = bool(old_val.get(pk, False))
                        new_b = bool(new_val.get(pk, False))
                        if old_b == new_b:
                            continue
                        label = _PERMISSION_LABELS.get(pk, pk.replace("_", " "))
                        if pk == "interop_revoked":
                            verb = "Turned OFF access to" if new_b else "Restored access to"
                        else:
                            verb = "Granted access to" if new_b else "Revoked access to"
                        diffs.append(f"{verb} {label}")
                else:
                    diffs.append(f"{key}: '{_format_val(old_val)}' -> '{_format_val(new_val)}'")
        except Exception:
            pass

        if not diffs:
            if row_had_auto_change:
                saw_auto_only_change = True
            continue

        summary = f"{actor_prefix} UPDATED {entity_label}"
        if badge:
            summary += f" [{badge}]"
        summary += " | " + " | ".join(diffs)
        if route_path:
            summary += f" | Route: {route_path}"
        elif is_system:
            summary += " | Origin: BACKGROUND_JOB"

        captured.append({
            "fnum": actor_fnum,
            "action": "SYSTEM_UPDATE" if is_system else "UPDATE",
            "module": mod_code,
            "details": summary,
        })

    # 3. DELETED RECORDS
    for obj in list(session.deleted):
        table = getattr(obj, "__tablename__", "").lower()
        if not table or table in _IGNORED_TABLES:
            continue
        mod_code, entity_label = _TABLE_MODULE_MAP.get(table, (table.upper(), table.replace("_", " ").title()))
        badge = _extract_entity_badge(obj)

        summary = f"{actor_prefix} DELETED {entity_label}"
        if badge:
            summary += f" [{badge}]"
        if route_path:
            summary += f" | Route: {route_path}"
        elif is_system:
            summary += " | Origin: BACKGROUND_JOB"

        captured.append({
            "fnum": actor_fnum,
            "action": "SYSTEM_DELETE" if is_system else "DELETE",
            "module": mod_code,
            "details": summary,
        })

    if not captured and saw_auto_only_change:
        session.info["_suppressed_auto_audit"] = True

    return captured


def install_universal_forensic_hooks():
    """
    Registers global SQLAlchemy `before_commit` and `after_commit` listeners once
    so every database mutation across all routers logs exact field-level changes automatically.
    """
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True

    @event.listens_for(Session, "before_commit")
    def _on_before_commit(session: Session):
        # Skip logging sessions to avoid infinite recursion
        if session.bind is getattr(database, "logs_engine", None):
            return

        actor = _ACTOR_CONTEXT.get() or {}
        if _is_ignored_route(actor.get("path") or ""):
            ctx = _REQUEST_AUDIT_CTX.get()
            if isinstance(ctx, dict):
                ctx["logged"] = True
            return

        pending = _capture_session_changes(session)
        if pending:
            session.info["_pending_forensic_logs"] = pending

    @event.listens_for(Session, "after_commit")
    def _on_after_commit(session: Session):
        pending = session.info.pop("_pending_forensic_logs", None)
        suppressed = session.info.pop("_suppressed_auto_audit", False)

        if not pending:
            # Prevent SystemActivityMiddleware from emitting a fallback generic UPDATE log
            # when the commit only changed automatic fields (e.g., last_active_at)
            if suppressed:
                ctx = _REQUEST_AUDIT_CTX.get()
                if isinstance(ctx, dict):
                    ctx["logged"] = True
            return

        # Tell SystemActivityMiddleware that exact ORM-level forensic logs were already written
        ctx = _REQUEST_AUDIT_CTX.get()
        if isinstance(ctx, dict):
            ctx["logged"] = True

        eat_tz = pytz.timezone("Africa/Nairobi")
        timestamp_now = datetime.now(eat_tz).replace(tzinfo=None)

        logs_db = None
        try:
            logs_db = database.LogsSessionLocal()
            for entry in pending:
                logs_db.add(
                    models.Activity_Logs(
                        fnum=entry["fnum"],
                        action=entry["action"],
                        module=entry["module"],
                        details=entry["details"],
                        created_at=timestamp_now,
                    )
                )
            logs_db.commit()
        except Exception as e:
            if logs_db:
                try:
                    logs_db.rollback()
                except Exception:
                    pass
            print(f"⚠️ Universal Forensic Hook Error: {str(e)}")
        finally:
            if logs_db:
                try:
                    logs_db.close()
                except Exception:
                    pass

    @event.listens_for(Session, "after_rollback")
    def _on_after_rollback(session: Session):
        session.info.pop("_pending_forensic_logs", None)
        session.info.pop("_suppressed_auto_audit", False)
