# services/cold_archive.py
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import boto3
from fastapi import HTTPException
from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.orm import Session

from app import models
from services.export_forensics import _compute_hmac

ARCHIVE_PREFIX = (os.getenv("COLD_ARCHIVE_PREFIX") or "cold-archive").strip("/")
SCHEMA_VERSION = "kmp-cold-archive-v1"

COLD_ARCHIVE_PERM_KEY = "acc_cold_archive"
COLD_ARCHIVE_LOCK_KEY = "cold_archive_revoked_by_super_admin"

TOP_TIER_ROLES = {
    "SUPER_ADMIN",
    "ASSISTANT_SUPER_ADMIN",
    "REGIONAL_ADMIN",
    "RPC",
    "DEPUTY_RPC",
    "ADMIN_KMP",
    "KMP_ADMIN",
    "KMP_COMMANDER",
    "DEPUTY_KMP_COMMANDER",
}

TOP_TIER_POSITION_MARKERS = (
    "REGIONAL ADMIN",
    "RPC",
    "DEPUTY RPC",
    "KMP ADMIN",
    "ADMIN KMP",
    "DEPUTY KMP COMMANDER",
    "DRP KMP COMDR",
    "KMP COMDR",
    "KMP COMD",
    "KMP COMMANDER",
    "KMP CID",
    "DATA OFFICER KMP CID",
    "SUPER ADMIN",
    "ASSISTANT SUPER ADMIN",
)

_DATE_COL_CANDIDATES = (
    "created_at",
    "date_recorded",
    "date_reported",
    "handover_date",
    "exported_at",
    "timestamp",
    "request_date",
    "read_at",
    "date",
    "updated_at",
)

# Complete allowlist covering all 37 archivable NeonDB tables
# (Excludes archive_manifests, playing_with_neon, manual_chunks, and operational_document_embeddings)
ARCHIVE_MODULES: Dict[str, Dict[str, Any]] = {
    "crime_reports": {
        "label": "Crime Registry (Bundled w/ Suspect Lock-up & Statements)",
        "db": "main",
        "table": "crime_reports",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {"case_ref": "sd_ref", "occurrence_date": "date"},
        "bundle_children": [
            {
                "table": "suspect_lockup",
                "embed_key": "_embedded_suspect_lockup",
                "fk_candidates": ("crime_report_id", "report_id", "case_id", "crime_id"),
                "ref_candidates": ("sd_ref", "crb_no", "case_ref"),
            },
            {
                "table": "case_statements",
                "embed_key": "_embedded_case_statements",
                "fk_candidates": ("crime_report_id", "report_id", "case_id", "crime_id"),
                "ref_candidates": ("sd_ref", "crb_no", "case_ref"),
            },
        ],
    },
    "case_statements": {
        "label": "Case Statements (Bundled in Crime Registry — Snapshot Only)",
        "db": "main",
        "table": "case_statements",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": False,
        "aliases": {},
    },
    "lockup_matrix": {
        "label": "Daily Lock-up Matrix (Cell Census)",
        "db": "main",
        "table": "lockup_matrix",
        "date_col": "created_at",
        "delete_col": "sn",
        "admin_only": False,
        "prunable": True,
        "aliases": {"census_date": "date"},
    },
    "suspect_lockup": {
        "label": "Case-Embedded Suspect Lock-up (Bundled in Crime Registry — Snapshot Only)",
        "db": "main",
        "table": "suspect_lockup",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": False,
        "aliases": {"case_ref": "sd_ref"},
    },
    "charge_office_handovers": {
        "label": "Charge Office Handovers",
        "db": "main",
        "table": "charge_office_handovers",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {"handover_date": "date_recorded"},
    },
    "charge_office_shift_handovers": {
        "label": "Charge Office Shift Handovers",
        "db": "main",
        "table": "charge_office_shift_handovers",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "charge_office_shift_states": {
        "label": "Charge Office Shift States (Snapshot Only)",
        "db": "main",
        "table": "charge_office_shift_states",
        "date_col": "updated_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": False,
        "aliases": {},
    },
    "eru_999_incidents": {
        "label": "999 ERU Incidents",
        "db": "main",
        "table": "eru_999_incidents",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "events_management": {
        "label": "Events Management & Clearance",
        "db": "main",
        "table": "events_management",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {"auth_no": "event_auth_no", "request_no": "clearance_request_no"},
    },
    "canine_operations": {
        "label": "Canine Section Operations",
        "db": "main",
        "table": "canine_operations",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {"handler": "handler_name", "k9_name": "dog_name"},
    },
    "operational_statistics": {
        "label": "Disruptive OPS Statistics",
        "db": "main",
        "table": "operational_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "agric_crimes_statistics": {
        "label": "Agricultural Crimes Statistics",
        "db": "main",
        "table": "agric_crimes_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "agricultural_crime_summary": {
        "label": "Agricultural Produce Summary",
        "db": "main",
        "table": "agricultural_crime_summary",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "accidents_statistics": {
        "label": "Traffic & Accidents Statistics",
        "db": "main",
        "table": "accidents_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "fire_statistics": {
        "label": "Fire & Rescue Statistics",
        "db": "main",
        "table": "fire_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "impounded_exhibits": {
        "label": "Impounded Exhibits",
        "db": "main",
        "table": "impounded_exhibits",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "prisoner_property_app": {
        "label": "Prisoner Property",
        "db": "main",
        "table": "prisoner_property_app",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "success_stories": {
        "label": "Success Stories",
        "db": "main",
        "table": "success_stories",
        "date_col": "created_at",
        "delete_col": "sn",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "general_documents": {
        "label": "Documents & Reports",
        "db": "main",
        "table": "general_documents",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "document_archive": {
        "label": "Document Archive",
        "db": "main",
        "table": "document_archive",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "command_templates": {
        "label": "Command Templates",
        "db": "main",
        "table": "command_templates",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "admin_communication": {
        "label": "Command Dispatches & Alerts",
        "db": "main",
        "table": "Admin_Communication",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "communication_reads": {
        "label": "Communication Read Receipts",
        "db": "main",
        "table": "communication_reads",
        "date_col": "read_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "daily_compliance_tracker": {
        "label": "Daily Compliance Tracker",
        "db": "main",
        "table": "daily_compliance_tracker",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "interop_case_links": {
        "label": "Interoperability Case Links",
        "db": "main",
        "table": "interop_case_links",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "interop_transaction_logs": {
        "label": "Interoperability Transaction Logs",
        "db": "main",
        "table": "interop_transaction_logs",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "nominal_roll": {
        "label": "Nominal Roll (Snapshot Only)",
        "db": "main",
        "table": "nominal_roll",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": False,
        "aliases": {},
    },
    "nominal_roll_archive": {
        "label": "Nominal Roll Archive",
        "db": "main",
        "table": "nominal_roll_archive",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": True,
        "aliases": {},
    },
    "establishments": {
        "label": "Establishments (Snapshot Only)",
        "db": "main",
        "table": "establishments",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "prunable": False,
        "aliases": {},
    },
    # ---- Super Admin / Assistant Super Admin Only Tables ----
    "activity_logs": {
        "label": "Activity Logs (Super Admin)",
        "db": "logs",
        "table": "activity_logs",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {"timestamp": "created_at", "actor": "fnum"},
    },
    "audit_logs": {
        "label": "System Audit Logs (Super Admin)",
        "db": "logs",
        "table": "audit_logs",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {},
    },
    "ai_command_logs": {
        "label": "AI Command Console Logs (Super Admin)",
        "db": "main",
        "table": "ai_command_logs",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {},
    },
    "charge_office_desk_sessions": {
        "label": "Charge Office Desk Sessions (Super Admin)",
        "db": "main",
        "table": "charge_office_desk_sessions",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {},
    },
    "modification_requests": {
        "label": "HR Modification Requests (Super Admin)",
        "db": "main",
        "table": "modification_requests",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {},
    },
    "password_resets": {
        "label": "Password Resets (Super Admin)",
        "db": "main",
        "table": "password_resets",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {},
    },
    "password_reset_requests": {
        "label": "Password Reset Requests (Super Admin)",
        "db": "main",
        "table": "password_reset_requests",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": True,
        "aliases": {},
    },
    "export_forensic_ledger": {
        "label": "Export Forensic Ledger (Snapshot Only — Super Admin)",
        "db": "main",
        "table": "export_forensic_ledger",
        "date_col": "exported_at",
        "delete_col": "id",
        "admin_only": True,
        "prunable": False,
        "aliases": {},
    },
    "system_config": {
        "label": "System Configuration (Snapshot Only — Super Admin)",
        "db": "main",
        "table": "system_config",
        "date_col": None,
        "delete_col": "id",
        "admin_only": True,
        "prunable": False,
        "aliases": {},
    },
    "users": {
        "label": "User Accounts (Snapshot Only — Super Admin)",
        "db": "main",
        "table": "users",
        "date_col": "created_at",
        "delete_col": "fnum",
        "admin_only": True,
        "prunable": False,
        "aliases": {},
    },
}


def _resolve_module_key(module: str) -> Tuple[str, Dict[str, Any]]:
    raw = str(module or "").strip()
    if raw in ARCHIVE_MODULES:
        return raw, ARCHIVE_MODULES[raw]
    low = raw.lower()
    if low in ARCHIVE_MODULES:
        return low, ARCHIVE_MODULES[low]
    for k, cfg in ARCHIVE_MODULES.items():
        if str(cfg.get("table", "")).lower() == low:
            return k, cfg
    raise HTTPException(status_code=400, detail=f"Unsupported archive module '{module}'.")


def list_accessible_archive_modules(current_user: models.Users) -> List[Dict[str, Any]]:
    """Returns serialized list of archive modules the current officer is cleared to view/archive."""
    is_apex = is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user)
    items: List[Dict[str, Any]] = []
    for key, cfg in ARCHIVE_MODULES.items():
        if cfg.get("admin_only") and not is_apex:
            continue
        items.append({
            "key": key,
            "label": cfg.get("label") or key.replace("_", " ").title(),
            "table": cfg["table"],
            "db": cfg["db"],
            "admin_only": bool(cfg.get("admin_only", False)),
            "prunable": bool(cfg.get("prunable", True)),
            "bundled_children": [c["table"] for c in cfg.get("bundle_children", [])],
        })
    return sorted(items, key=lambda x: (x["admin_only"], x["label"].lower()))


def _quote_ident(name: str) -> str:
    if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise HTTPException(status_code=400, detail=f"Unsafe SQL identifier '{name}'.")
    return f'"{name}"'


def _resolve_table_runtime_meta(
    db: Session,
    logs_db: Session,
    cfg: Dict[str, Any],
) -> Tuple[Session, str, Optional[str], Optional[str], Optional[str]]:
    """
    Locates the table across main/logs sessions, quotes mixed-case names safely (e.g. "Admin_Communication"),
    and resolves the live date_col (plus its column kind: TEXT | DATE | TIMESTAMP) and primary key delete_col.
    """
    table = cfg["table"]
    primary_sess = logs_db if cfg["db"] == "logs" else db
    fallback_sess = db if primary_sess is logs_db else logs_db

    source_db = None
    insp = None
    for cand in (primary_sess, fallback_sess):
        if cand is None:
            continue
        try:
            cand_insp = sa_inspect(cand.get_bind())
            if cand_insp.has_table(table):
                source_db = cand
                insp = cand_insp
                break
        except Exception:
            continue

    if source_db is None or insp is None:
        raise HTTPException(status_code=404, detail=f"Table '{table}' was not found in NeonDB.")

    cols = insp.get_columns(table)
    col_by_lower = {c["name"].lower(): c for c in cols}

    # Resolve date column dynamically if configured column doesn't exist on this table
    resolved_date_col: Optional[str] = None
    date_col_kind: Optional[str] = None
    pref_date = cfg.get("date_col")
    candidates = ([pref_date] if pref_date else []) + list(_DATE_COL_CANDIDATES)
    for cname in candidates:
        if cname and cname.lower() in col_by_lower:
            cinfo = col_by_lower[cname.lower()]
            resolved_date_col = cinfo["name"]
            t_up = str(cinfo.get("type") or "").upper()
            if "CHAR" in t_up or "TEXT" in t_up or "STRING" in t_up:
                date_col_kind = "TEXT"
            elif "TIMESTAMP" in t_up or "DATETIME" in t_up:
                date_col_kind = "TIMESTAMP"
            elif "DATE" in t_up:
                date_col_kind = "DATE"
            else:
                date_col_kind = "TIMESTAMP"
            break

    # Resolve primary key / delete column dynamically
    resolved_delete_col: Optional[str] = None
    pref_del = cfg.get("delete_col")
    if pref_del and pref_del.lower() in col_by_lower:
        resolved_delete_col = col_by_lower[pref_del.lower()]["name"]
    else:
        pk_cols = (insp.get_pk_constraint(table) or {}).get("constrained_columns") or []
        if pk_cols and pk_cols[0].lower() in col_by_lower:
            resolved_delete_col = col_by_lower[pk_cols[0].lower()]["name"]
        else:
            for fallback_pk in ("id", "sn", "fnum"):
                if fallback_pk in col_by_lower:
                    resolved_delete_col = col_by_lower[fallback_pk]["name"]
                    break
            if not resolved_delete_col and cols:
                resolved_delete_col = cols[0]["name"]

    return source_db, table, resolved_date_col, date_col_kind, resolved_delete_col


def _perms_dict(user: models.Users) -> Dict[str, Any]:
    raw = getattr(user, "permissions", None) or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    return dict(raw) if isinstance(raw, dict) else {}


def is_super_admin_actor(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return role == "SUPER_ADMIN" or "SUPER ADMIN" in pos or "A/2408" in fnum


def is_assistant_super_admin_actor(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return role == "ASSISTANT_SUPER_ADMIN" or "ASSISTANT SUPER ADMIN" in pos


def has_top_tier_archive_base(user: models.Users) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    if role in TOP_TIER_ROLES:
        return True
    return any(marker in pos for marker in TOP_TIER_POSITION_MARKERS)


def has_regional_command_clearance(user: models.Users) -> bool:
    perms = _perms_dict(user)
    return bool(
        perms.get("regional_command_cleared") is True
        or perms.get("kmp_tier_cleared") is True
        or perms.get("bypass_jurisdiction") is True
    )


def is_cold_archive_locked_by_super_admin(target_user: models.Users) -> bool:
    perms = _perms_dict(target_user)
    locks = perms.get("_clearance_locks") or {}
    lock_entry = locks.get(COLD_ARCHIVE_PERM_KEY) or {}
    if perms.get(COLD_ARCHIVE_LOCK_KEY) is True:
        return True
    return (
        str(lock_entry.get("revoked_by_role", "")).strip().upper() == "SUPER_ADMIN"
        or "A/2408" in str(lock_entry.get("revoked_by_fnum", "")).strip().upper()
    )


def resolve_cold_archive_access(user: models.Users) -> Dict[str, Any]:
    """
    Returns access state for Cold Archive (Admin Approvals gated):
      - allowed: bool
      - scope: 'GLOBAL' | 'REGIONAL' | 'DIVISION' | 'STATION' | 'DENIED'
      - locked_by_super_admin: bool
      - modules: list of archivable tables accessible to this officer
    """
    perms = _perms_dict(user)
    locked = is_cold_archive_locked_by_super_admin(user)

    # Super Admin revocation is absolute until Super Admin reinstates it.
    if locked and not is_super_admin_actor(user):
        return {"allowed": False, "scope": "DENIED", "locked_by_super_admin": True, "modules": []}

    if is_super_admin_actor(user) or is_assistant_super_admin_actor(user):
        return {
            "allowed": True,
            "scope": "GLOBAL",
            "locked_by_super_admin": locked,
            "modules": list_accessible_archive_modules(user),
        }

    explicit_grant = perms.get(COLD_ARCHIVE_PERM_KEY) is True
    top_tier = has_top_tier_archive_base(user)

    if not (top_tier or explicit_grant):
        return {"allowed": False, "scope": "DENIED", "locked_by_super_admin": locked, "modules": []}

    if perms.get(COLD_ARCHIVE_PERM_KEY) is False and not top_tier:
        return {"allowed": False, "scope": "DENIED", "locked_by_super_admin": locked, "modules": []}

    scope = str(perms.get("cold_archive_scope") or "").strip().upper()
    if scope not in {"GLOBAL", "REGIONAL", "DIVISION", "STATION"}:
        region = str(getattr(user, "region", "") or "").strip().upper()
        scope = "GLOBAL" if region in {"KMP HEADQUARTERS", "POLICE HEADQUARTERS"} else "REGIONAL"

    return {
        "allowed": True,
        "scope": scope,
        "locked_by_super_admin": locked,
        "modules": list_accessible_archive_modules(user),
    }


def _s3_client():
    bucket = (os.getenv("AWS_BUCKET_NAME") or "").strip()
    if not bucket:
        raise HTTPException(status_code=500, detail="AWS_BUCKET_NAME is not configured.")
    client = boto3.client(
        "s3",
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
        region_name=os.getenv("AWS_REGION"),
    )
    return client, bucket


def ensure_archive_manifest_table(db: Session) -> None:
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS archive_manifests (
                id SERIAL PRIMARY KEY,
                archive_id VARCHAR(64) UNIQUE NOT NULL,
                module VARCHAR(64) NOT NULL,
                period_start DATE NOT NULL,
                period_end DATE NOT NULL,
                region_scope VARCHAR(120) NOT NULL DEFAULT 'ALL',
                record_count INTEGER NOT NULL DEFAULT 0,
                raw_bytes BIGINT NOT NULL DEFAULT 0,
                compressed_bytes BIGINT NOT NULL DEFAULT 0,
                s3_bucket VARCHAR(128) NOT NULL,
                s3_key TEXT NOT NULL,
                schema_version VARCHAR(32) NOT NULL,
                content_sha256 VARCHAR(64) NOT NULL,
                seal_hmac VARCHAR(64) NOT NULL,
                created_by_fnum VARCHAR(64) NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'SEALED',
                created_at TIMESTAMP NOT NULL DEFAULT NOW()
            );
            """
        )
    )
    db.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_archive_manifests_module_period "
            "ON archive_manifests (module, period_start, period_end);"
        )
    )
    db.commit()


def _serialize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = float(v)
        elif isinstance(v, uuid.UUID):
            out[k] = str(v)
        elif isinstance(v, (bytes, bytearray)):
            out[k] = v.hex()
        else:
            out[k] = v
    return out


def _normalize_record(module: str, rec: Dict[str, Any]) -> Dict[str, Any]:
    """Read-time schema shield: maps historical column names to current aliases without mutating S3."""
    aliases = ARCHIVE_MODULES.get(module, {}).get("aliases", {})
    normalized = dict(rec)
    for old_key, new_key in aliases.items():
        if old_key in normalized and new_key not in normalized:
            normalized[new_key] = normalized[old_key]
    return normalized


def _user_region_filter(current_user: models.Users) -> Optional[str]:
    access = resolve_cold_archive_access(current_user)
    if access["scope"] == "GLOBAL":
        return None
    if access["scope"] == "DENIED":
        return "NONE"
    return str(getattr(current_user, "region", "") or "").strip().upper() or "NONE"


def _row_matches_user_scope(
    rec: Dict[str, Any],
    user_region: Optional[str],
    station: Optional[str],
    current_user: Optional[models.Users] = None,
    scope: str = "REGIONAL",
) -> bool:
    if user_region == "NONE":
        return False
    rec_region = str(rec.get("region") or "").strip().upper()
    if user_region and rec_region and rec_region != user_region:
        return False
    if scope == "DIVISION" and current_user is not None:
        user_div = str(getattr(current_user, "division", "") or "").strip().upper()
        rec_div = str(rec.get("division") or "").strip().upper()
        if user_div and rec_div and rec_div != user_div:
            return False
    if scope == "STATION" and current_user is not None:
        user_stn = str(getattr(current_user, "station", "") or "").strip().upper()
        rec_stn = str(rec.get("station") or "").strip().upper()
        if user_stn and rec_stn and rec_stn != user_stn:
            return False
    if station:
        rec_station = str(rec.get("station") or "").strip().upper()
        if station.strip().upper() not in rec_station:
            return False
    return True


def _attach_bundled_children(
    source_db: Session,
    parent_rows: List[Dict[str, Any]],
    serialized_parents: List[Dict[str, Any]],
    parent_pk_col: Optional[str],
    bundle_children: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, int]]:
    """
    Fetches linked child rows (e.g., suspect_lockup, case_statements) for every parent
    crime_reports row, embeds them into the serialized JSONL payload, and returns exact
    child PK lists for atomic post-verification pruning.
    """
    if not parent_rows or not bundle_children:
        return serialized_parents, [], {}

    insp = sa_inspect(source_db.get_bind())
    prune_plan: List[Dict[str, Any]] = []
    bundle_counts: Dict[str, int] = {}

    parent_key_by_lower = {k.lower(): k for k in parent_rows[0].keys()}
    parent_station_key = parent_key_by_lower.get("station")

    for child_spec in bundle_children:
        child_table = child_spec["table"]
        embed_key = child_spec["embed_key"]
        bundle_counts[child_table] = 0

        for item in serialized_parents:
            item[embed_key] = []

        if not insp.has_table(child_table):
            continue

        cols = insp.get_columns(child_table)
        col_by_lower = {c["name"].lower(): c["name"] for c in cols}
        pk_cols = (insp.get_pk_constraint(child_table) or {}).get("constrained_columns") or []
        child_pk = pk_cols[0] if pk_cols else (col_by_lower.get("id") or col_by_lower.get("sn"))

        q_child = _quote_ident(child_table)
        fk_col = next((col_by_lower[c] for c in child_spec.get("fk_candidates", ()) if c in col_by_lower), None)
        ref_col = next((col_by_lower[c] for c in child_spec.get("ref_candidates", ()) if c in col_by_lower), None)
        child_station_col = col_by_lower.get("station")

        matched_child_pks: List[Any] = []
        seen_child_pks = set()

        # Strategy 1: Exact Foreign Key match (crime_report_id / report_id / case_id -> parent.id)
        if fk_col and parent_pk_col:
            parent_ids = [r.get(parent_pk_col) for r in parent_rows if r.get(parent_pk_col) is not None]
            if parent_ids:
                q_fk = _quote_ident(fk_col)
                order_sql = f" ORDER BY {_quote_ident(child_pk)} ASC" if child_pk else ""
                child_rows = (
                    source_db.execute(
                        text(f"SELECT * FROM {q_child} WHERE {q_fk} = ANY(:pids){order_sql}"),
                        {"pids": parent_ids},
                    )
                    .mappings()
                    .all()
                )
                grouped: Dict[Any, List[Dict[str, Any]]] = {}
                for cr in child_rows:
                    cr_dict = dict(cr)
                    grouped.setdefault(cr_dict.get(fk_col), []).append(_serialize_row(cr_dict))
                    if child_pk and cr_dict.get(child_pk) is not None and cr_dict[child_pk] not in seen_child_pks:
                        seen_child_pks.add(cr_dict[child_pk])
                        matched_child_pks.append(cr_dict[child_pk])

                for raw_parent, ser_parent in zip(parent_rows, serialized_parents):
                    pid = raw_parent.get(parent_pk_col)
                    attached = grouped.get(pid, [])
                    ser_parent[embed_key] = attached
                    bundle_counts[child_table] += len(attached)

        # Strategy 2: Case Reference match (sd_ref / crb_no / case_ref) if no FK column exists
        elif ref_col:
            parent_ref_col = next(
                (parent_key_by_lower[k] for k in (ref_col.lower(), "sd_ref", "crb_no", "case_ref") if k in parent_key_by_lower),
                None,
            )
            if parent_ref_col:
                refs = sorted({
                    str(r.get(parent_ref_col) or "").strip().upper()
                    for r in parent_rows
                    if str(r.get(parent_ref_col) or "").strip()
                })
                if refs:
                    q_ref = _quote_ident(ref_col)
                    order_sql = f" ORDER BY {_quote_ident(child_pk)} ASC" if child_pk else ""
                    child_rows = (
                        source_db.execute(
                            text(f"SELECT * FROM {q_child} WHERE UPPER(TRIM({q_ref}::text)) = ANY(:refs){order_sql}"),
                            {"refs": refs},
                        )
                        .mappings()
                        .all()
                    )
                    grouped_ref: Dict[str, List[Dict[str, Any]]] = {}
                    for cr in child_rows:
                        cr_dict = dict(cr)
                        rkey = str(cr_dict.get(ref_col) or "").strip().upper()
                        grouped_ref.setdefault(rkey, []).append(cr_dict)

                    for raw_parent, ser_parent in zip(parent_rows, serialized_parents):
                        rkey = str(raw_parent.get(parent_ref_col) or "").strip().upper()
                        if not rkey:
                            continue
                        p_station = str(raw_parent.get(parent_station_key) or "").strip().upper() if parent_station_key else ""
                        candidates = grouped_ref.get(rkey, [])
                        attached_ser: List[Dict[str, Any]] = []
                        for cr_dict in candidates:
                            if child_station_col and p_station:
                                c_station = str(cr_dict.get(child_station_col) or "").strip().upper()
                                if c_station and c_station != p_station:
                                    continue
                            attached_ser.append(_serialize_row(cr_dict))
                            if child_pk and cr_dict.get(child_pk) is not None and cr_dict[child_pk] not in seen_child_pks:
                                seen_child_pks.add(cr_dict[child_pk])
                                matched_child_pks.append(cr_dict[child_pk])
                        ser_parent[embed_key] = attached_ser
                        bundle_counts[child_table] += len(attached_ser)

        if child_pk and matched_child_pks:
            prune_plan.append({
                "table": child_table,
                "pk_col": child_pk,
                "ids": matched_child_pks,
            })

    return serialized_parents, prune_plan, bundle_counts


def run_cold_archive(
    db: Session,
    logs_db: Session,
    current_user: models.Users,
    module: str,
    period_start: str,
    period_end: str,
    delete_after_verify: bool = False,
) -> Dict[str, Any]:
    module_key, cfg = _resolve_module_key(module)

    if cfg.get("admin_only") and not (is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user)):
        raise HTTPException(
            status_code=403,
            detail=f"Super Admin / Assistant Super Admin clearance required for '{cfg.get('label', module_key)}' archival.",
        )

    if delete_after_verify and not cfg.get("prunable", True):
        raise HTTPException(
            status_code=400,
            detail=f"'{cfg.get('label', module_key)}' is protected as Snapshot-Only. Uncheck 'Prune Neon rows' to archive it safely.",
        )

    ensure_archive_manifest_table(db)

    start_dt = datetime.fromisoformat(f"{period_start}T00:00:00")
    end_dt = datetime.fromisoformat(f"{period_end}T23:59:59")
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="period_end must be on or after period_start.")

    source_db, table, date_col, date_col_kind, delete_col = _resolve_table_runtime_meta(db, logs_db, cfg)
    q_table = _quote_ident(table)
    order_clause = f" ORDER BY {_quote_ident(delete_col)} ASC" if delete_col else ""

    if date_col:
        q_date = _quote_ident(date_col)
        if date_col_kind == "TEXT":
            sql_select = f"SELECT * FROM {q_table} WHERE SUBSTRING({q_date}::text, 1, 10) >= :s AND SUBSTRING({q_date}::text, 1, 10) <= :e{order_clause}"
            bind_params = {"s": period_start, "e": period_end}
        elif date_col_kind == "DATE":
            sql_select = f"SELECT * FROM {q_table} WHERE {q_date} >= :s AND {q_date} <= :e{order_clause}"
            bind_params = {"s": start_dt.date(), "e": end_dt.date()}
        else:
            sql_select = f"SELECT * FROM {q_table} WHERE {q_date} >= :s AND {q_date} <= :e{order_clause}"
            bind_params = {"s": start_dt, "e": end_dt}
    else:
        sql_select = f"SELECT * FROM {q_table}{order_clause}"
        bind_params = {}

    rows = source_db.execute(text(sql_select), bind_params).mappings().all()
    raw_row_dicts = [dict(r) for r in rows]
    serialized = [_serialize_row(r) for r in raw_row_dicts]

    serialized, child_prune_plan, bundled_counts = _attach_bundled_children(
        source_db=source_db,
        parent_rows=raw_row_dicts,
        serialized_parents=serialized,
        parent_pk_col=delete_col,
        bundle_children=cfg.get("bundle_children") or [],
    )

    archive_id = f"KMP-ARC-{uuid.uuid4().hex[:12].upper()}"
    year_part = start_dt.strftime("%Y")
    month_part = start_dt.strftime("%m")
    s3_key = f"{ARCHIVE_PREFIX}/{module_key}/{year_part}/{month_part}/{archive_id}_{period_start}_to_{period_end}.jsonl.gz"

    raw_buf = io.BytesIO()
    for item in serialized:
        raw_buf.write((json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    raw_bytes_data = raw_buf.getvalue()
    raw_sha256 = hashlib.sha256(raw_bytes_data).hexdigest()

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename=f"{archive_id}.jsonl", mode="wb", fileobj=gz_buf, mtime=0) as gz:
        gz.write(raw_bytes_data)
    gz_bytes_data = gz_buf.getvalue()

    created_at_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    claims = {
        "archive_id": archive_id,
        "module": module_key,
        "period_start": period_start,
        "period_end": period_end,
        "record_count": len(serialized),
        "raw_sha256": raw_sha256,
        "schema_version": SCHEMA_VERSION,
        "created_by_fnum": str(current_user.fnum or "").strip().upper(),
        "created_at_utc": created_at_utc,
    }
    seal_hmac = _compute_hmac(claims)

    s3, bucket = _s3_client()
    s3.put_object(
        Bucket=bucket,
        Key=s3_key,
        Body=gz_bytes_data,
        ContentType="application/gzip",
        ServerSideEncryption="AES256",
        Metadata={
            "archive_id": archive_id,
            "module": module_key,
            "raw_sha256": raw_sha256,
            "seal_hmac": seal_hmac,
            "schema_version": SCHEMA_VERSION,
            "created_at_utc": created_at_utc,
        },
    )

    head = s3.head_object(Bucket=bucket, Key=s3_key)
    if head.get("ContentLength", 0) != len(gz_bytes_data):
        raise HTTPException(status_code=502, detail="S3 archive verification failed after upload.")

    region_scope = _user_region_filter(current_user) or "GLOBAL"
    db.execute(
        text(
            """
            INSERT INTO archive_manifests (
                archive_id, module, period_start, period_end, region_scope,
                record_count, raw_bytes, compressed_bytes, s3_bucket, s3_key,
                schema_version, content_sha256, seal_hmac, created_by_fnum, status
            ) VALUES (
                :archive_id, :module, :period_start, :period_end, :region_scope,
                :record_count, :raw_bytes, :compressed_bytes, :s3_bucket, :s3_key,
                :schema_version, :content_sha256, :seal_hmac, :created_by_fnum, 'SEALED'
            )
            """
        ),
        {
            "archive_id": archive_id,
            "module": module_key,
            "period_start": start_dt.date(),
            "period_end": end_dt.date(),
            "region_scope": region_scope,
            "record_count": len(serialized),
            "raw_bytes": len(raw_bytes_data),
            "compressed_bytes": len(gz_bytes_data),
            "s3_bucket": bucket,
            "s3_key": s3_key,
            "schema_version": SCHEMA_VERSION,
            "content_sha256": raw_sha256,
            "seal_hmac": seal_hmac,
            "created_by_fnum": str(current_user.fnum or "").strip().upper(),
        },
    )
    db.commit()

    deleted_count = 0
    child_deleted_counts: Dict[str, int] = {}
    if delete_after_verify and cfg.get("prunable", True) and delete_col and serialized:
        try:
            # 1. Prune bundled child tables first (respects FK constraints)
            for step in child_prune_plan:
                c_res = source_db.execute(
                    text(
                        f"DELETE FROM {_quote_ident(step['table'])} "
                        f"WHERE {_quote_ident(step['pk_col'])} = ANY(:ids)"
                    ),
                    {"ids": step["ids"]},
                )
                child_deleted_counts[step["table"]] = c_res.rowcount or 0

            # 2. Prune verified parent rows
            ids = [r[delete_col] for r in raw_row_dicts if r.get(delete_col) is not None]
            if ids:
                res = source_db.execute(
                    text(f"DELETE FROM {q_table} WHERE {_quote_ident(delete_col)} = ANY(:ids)"),
                    {"ids": ids},
                )
                deleted_count = res.rowcount or 0

            source_db.commit()
        except Exception as prune_err:
            source_db.rollback()
            raise HTTPException(
                status_code=500,
                detail=f"Archive was safely sealed in S3 ({archive_id}), but Neon pruning rolled back: {prune_err}",
            )

    return {
        "status": "sealed",
        "archive_id": archive_id,
        "module": module_key,
        "label": cfg.get("label", module_key),
        "period_start": period_start,
        "period_end": period_end,
        "record_count": len(serialized),
        "bundled_children_counts": bundled_counts,
        "compressed_bytes": len(gz_bytes_data),
        "content_sha256": raw_sha256,
        "seal_hmac_prefix": seal_hmac[:16],
        "s3_key": s3_key,
        "hot_rows_pruned": deleted_count,
        "bundled_children_pruned": child_deleted_counts,
    }


def _download_and_verify_manifest(manifest: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool, str]:
    s3, bucket = _s3_client()
    obj = s3.get_object(Bucket=manifest["s3_bucket"] or bucket, Key=manifest["s3_key"])
    gz_bytes = obj["Body"].read()
    raw_bytes = gzip.decompress(gz_bytes)
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    sha_ok = hmac.compare_digest(actual_sha, str(manifest["content_sha256"]).lower())

    meta = obj.get("Metadata") or {}
    claims = {
        "archive_id": manifest["archive_id"],
        "module": manifest["module"],
        "period_start": str(manifest["period_start"]),
        "period_end": str(manifest["period_end"]),
        "record_count": int(manifest["record_count"]),
        "raw_sha256": manifest["content_sha256"],
        "schema_version": manifest["schema_version"],
        "created_by_fnum": manifest["created_by_fnum"],
        "created_at_utc": meta.get("created_at_utc", ""),
    }
    hmac_ok = bool(meta.get("seal_hmac")) and hmac.compare_digest(
        meta.get("seal_hmac", "").lower(),
        _compute_hmac(claims).lower(),
    )

    records: List[Dict[str, Any]] = []
    for line in raw_bytes.decode("utf-8", errors="replace").splitlines():
        if line.strip():
            records.append(_normalize_record(manifest["module"], json.loads(line)))
    return records, sha_ok, "INTACT" if (sha_ok and (hmac_ok or not meta)) else "SEAL_MISMATCH"


def query_cold_archive(
    db: Session,
    current_user: models.Users,
    module: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
    station: Optional[str] = None,
    limit: int = 200,
) -> Dict[str, Any]:
    ensure_archive_manifest_table(db)
    module_key, cfg = _resolve_module_key(module)

    if cfg.get("admin_only") and not (is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user)):
        raise HTTPException(
            status_code=403,
            detail=f"Super Admin / Assistant Super Admin clearance required for archived '{cfg.get('label', module_key)}'.",
        )

    access = resolve_cold_archive_access(current_user)
    if not access["allowed"]:
        raise HTTPException(status_code=403, detail="Cold Archive access denied.")

    sql = "SELECT * FROM archive_manifests WHERE module = :module"
    params: Dict[str, Any] = {"module": module_key}
    if date_from:
        sql += " AND period_end >= :d_from"
        params["d_from"] = date_from
    if date_to:
        sql += " AND period_start <= :d_to"
        params["d_to"] = date_to
    sql += " ORDER BY period_start DESC, id DESC"

    manifests = [dict(r) for r in db.execute(text(sql), params).mappings().all()]
    user_region = _user_region_filter(current_user)
    needle = (search or "").strip().lower()

    results: List[Dict[str, Any]] = []
    manifest_checks: List[Dict[str, Any]] = []

    for m in manifests:
        records, sha_ok, seal_status = _download_and_verify_manifest(m)
        manifest_checks.append(
            {
                "archive_id": m["archive_id"],
                "period": f"{m['period_start']} to {m['period_end']}",
                "sha256_intact": sha_ok,
                "seal_status": seal_status,
            }
        )
        for rec in records:
            if not _row_matches_user_scope(rec, user_region, station, current_user, access["scope"]):
                continue
            if needle and needle not in json.dumps(rec, ensure_ascii=False).lower():
                continue
            results.append({"_archive_id": m["archive_id"], **rec})
            if len(results) >= limit:
                break
        if len(results) >= limit:
            break

    return {
        "module": module_key,
        "label": cfg.get("label", module_key),
        "scope": access["scope"],
        "count": len(results),
        "manifests_scanned": len(manifest_checks),
        "manifest_integrity": manifest_checks,
        "records": results,
    }
