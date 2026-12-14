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
    ("title", "Title"),
    ("id", "Record ID"),
]

# Maps SQLAlchemy __tablename__ to clean forensic module names
_TABLE_MODULE_MAP = {
    "crime_reports": ("CRIME_REGISTRY", "Crime Report"),
    "crimereports": ("CRIME_REGISTRY", "Crime Report"),
    "reports": ("CRIME_REGISTRY", "Crime Report"),
    "general_documents": ("GENERAL_DOCUMENTS", "General Document"),
    "documents": ("GENERAL_DOCUMENTS", "Document"),
    "statistics": ("OPERATIONAL_STATISTICS", "Operational Statistic"),
    "agric_crimes": ("OPERATIONAL_STATISTICS", "Agricultural Crime Record"),
    "lockups": ("SUSPECT_LOCKUP", "Suspect Lock-up Record"),
    "suspect_lockups": ("SUSPECT_LOCKUP", "Suspect Lock-up Record"),
    "exhibits": ("IMPOUNDED_EXHIBITS", "Impounded Exhibit"),
    "impounded_exhibits": ("IMPOUNDED_EXHIBITS", "Impounded Exhibit"),
    "nominal_roll": ("NOMINAL_ROLL", "Nominal Roll Officer Record"),
    "establishments": ("ESTABLISHMENTS", "Establishment Record"),
    "success_stories": ("SUCCESS_STORIES", "Success Story"),
    "communications": ("COMMAND_COMMUNICATIONS", "Command Communication"),
    "admin_communications": ("COMMAND_COMMUNICATIONS", "Command Communication"),
    "users": ("USER_ACCOUNTS", "Officer User Account"),
    "modification_requests": ("USER_ACCOUNTS", "HR Modification Request"),
    "password_resets": ("PASSWORD_RESETS", "Password Reset Request"),
    "charge_office_handovers": ("CHARGE_OFFICE_HANDOVER", "Charge Office Handover"),
}

# Tables that should never trigger recursive audit logging
_IGNORED_TABLES = {
    "activity_logs",
    "audit_logs",
    "deleted_account_archives",
    "alembic_version",
}

_HOOKS_INSTALLED = False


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
    """Extracts human-readable operational keys (SD Ref, F/No, Exhibit No, Station, etc.) from an ORM row."""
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
    and builds structured forensic event payloads.
    """
    actor = _ACTOR_CONTEXT.get() or {}
    actor_fnum = actor.get("fnum") or "SYSTEM"
    actor_sig = " ".join(p for p in [actor_fnum, actor.get("rank"), actor.get("name")] if p).strip()
    route_path = actor.get("path") or ""

    skip_cols = {"updated_at", "created_at", "last_seen", "last_login"} | _REDACTED_KEYS
    captured = []

    # 1. INSERTED RECORDS
    for obj in list(session.new):
        table = getattr(obj, "__tablename__", "").lower()
        if not table or table in _IGNORED_TABLES:
            continue
        mod_code, entity_label = _TABLE_MODULE_MAP.get(table, (table.upper(), table.replace("_", " ").title()))
        badge = _extract_entity_badge(obj)

        # Capture key non-sensitive populated fields on creation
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

        summary = f"Officer [{actor_sig}] CREATED {entity_label}"
        if badge:
            summary += f" [{badge}]"
        if field_snippets:
            summary += " | " + " | ".join(field_snippets)
        if route_path:
            summary += f" | Route: {route_path}"

        captured.append({
            "fnum": actor_fnum,
            "action": "CREATE",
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
        try:
            state = sa_inspect(obj)
            for attr in state.attrs:
                key = attr.key
                if key.lower() in skip_cols or key.startswith("_"):
                    continue
                hist = attr.history
                if not hist.has_changes():
                    continue
                old_val = hist.deleted[0] if hist.deleted else None
                new_val = hist.added[0] if hist.added else None
                if old_val == new_val:
                    continue

                if key == "permissions" and isinstance(old_val, dict) and isinstance(new_val, dict):
                    all_keys = set(old_val.keys()) | set(new_val.keys())
                    for pk in sorted(all_keys):
                        if pk.startswith("_"):
                            continue
                        if old_val.get(pk) != new_val.get(pk):
                            diffs.append(f"perm.{pk}: '{old_val.get(pk)}' -> '{new_val.get(pk)}'")
                else:
                    diffs.append(f"{key}: '{_format_val(old_val)}' -> '{_format_val(new_val)}'")
        except Exception:
            pass

        if not diffs:
            continue

        summary = f"Officer [{actor_sig}] UPDATED {entity_label}"
        if badge:
            summary += f" [{badge}]"
        summary += " | " + " | ".join(diffs)
        if route_path:
            summary += f" | Route: {route_path}"

        captured.append({
            "fnum": actor_fnum,
            "action": "UPDATE",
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

        summary = f"Officer [{actor_sig}] DELETED {entity_label}"
        if badge:
            summary += f" [{badge}]"
        if route_path:
            summary += f" | Route: {route_path}"

        captured.append({
            "fnum": actor_fnum,
            "action": "DELETE",
            "module": mod_code,
            "details": summary,
        })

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
        pending = _capture_session_changes(session)
        if pending:
            session.info["_pending_forensic_logs"] = pending

    @event.listens_for(Session, "after_commit")
    def _on_after_commit(session: Session):
        pending = session.info.pop("_pending_forensic_logs", None)
        if not pending:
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
