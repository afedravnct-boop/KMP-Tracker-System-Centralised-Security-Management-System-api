import gzip
import hashlib
import hmac
import io
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import boto3
from fastapi import HTTPException
from sqlalchemy import text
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

# Explicit allowlist of modules that can be archived/queried safely.
ARCHIVE_MODULES: Dict[str, Dict[str, Any]] = {
    "activity_logs": {
        "db": "logs",
        "table": "activity_logs",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": True,
        "aliases": {"timestamp": "created_at", "actor": "fnum"},
    },
    "crime_reports": {
        "db": "main",
        "table": "crime_reports",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {"case_ref": "sd_ref", "occurrence_date": "date"},
    },
    "lockup_matrix": {
        "db": "main",
        "table": "lockup_matrix",
        "date_col": "created_at",
        "delete_col": "sn",
        "admin_only": False,
        "aliases": {"census_date": "date"},
    },
    "charge_office_handovers": {
        "db": "main",
        "table": "charge_office_handovers",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {"handover_date": "date_recorded"},
    },
    "eru_999_incidents": {
        "db": "main",
        "table": "eru_999_incidents",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {},
    },
    "operational_statistics": {
        "db": "main",
        "table": "operational_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {},
    },
    "impounded_exhibits": {
        "db": "main",
        "table": "impounded_exhibits",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {},
    },
    "success_stories": {
        "db": "main",
        "table": "success_stories",
        "date_col": "created_at",
        "delete_col": "sn",
        "admin_only": False,
        "aliases": {},
    },
    "accidents_statistics": {
        "db": "main",
        "table": "accidents_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {},
    },
    "fire_statistics": {
        "db": "main",
        "table": "fire_statistics",
        "date_col": "created_at",
        "delete_col": "id",
        "admin_only": False,
        "aliases": {},
    },
}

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
    """
    perms = _perms_dict(user)
    locked = is_cold_archive_locked_by_super_admin(user)

    # Super Admin revocation is absolute until Super Admin reinstates it.
    if locked and not is_super_admin_actor(user):
        return {"allowed": False, "scope": "DENIED", "locked_by_super_admin": True}

    if is_super_admin_actor(user) or is_assistant_super_admin_actor(user):
        return {"allowed": True, "scope": "GLOBAL", "locked_by_super_admin": locked}

    explicit_grant = perms.get(COLD_ARCHIVE_PERM_KEY) is True
    top_tier = has_top_tier_archive_base(user)
    reg_cleared = has_regional_command_clearance(user)

    if not (top_tier or (explicit_grant and reg_cleared)):
        return {"allowed": False, "scope": "DENIED", "locked_by_super_admin": locked}

    if perms.get(COLD_ARCHIVE_PERM_KEY) is False and not top_tier:
        return {"allowed": False, "scope": "DENIED", "locked_by_super_admin": locked}

    scope = str(perms.get("cold_archive_scope") or "").strip().upper()
    if scope not in {"GLOBAL", "REGIONAL", "DIVISION", "STATION"}:
        region = str(getattr(user, "region", "") or "").strip().upper()
        scope = "GLOBAL" if region in {"KMP HEADQUARTERS", "POLICE HEADQUARTERS"} else "REGIONAL"

    return {"allowed": True, "scope": scope, "locked_by_super_admin": locked}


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


def run_cold_archive(
    db: Session,
    logs_db: Session,
    current_user: models.Users,
    module: str,
    period_start: str,
    period_end: str,
    delete_after_verify: bool = False,
) -> Dict[str, Any]:
    cfg = ARCHIVE_MODULES.get(module)
    if not cfg:
        raise HTTPException(status_code=400, detail=f"Unsupported archive module '{module}'.")

    if cfg["admin_only"] and not (is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user)):
        raise HTTPException(status_code=403, detail="Super Admin / Assistant Super Admin clearance required for audit log archival.")

    ensure_archive_manifest_table(db)

    source_db = logs_db if cfg["db"] == "logs" else db
    table = cfg["table"]
    date_col = cfg["date_col"]
    delete_col = cfg["delete_col"]

    start_dt = datetime.fromisoformat(f"{period_start}T00:00:00")
    end_dt = datetime.fromisoformat(f"{period_end}T23:59:59")
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="period_end must be on or after period_start.")

    rows = (
        source_db.execute(
            text(f"SELECT * FROM {table} WHERE {date_col} >= :s AND {date_col} <= :e ORDER BY {delete_col} ASC"),
            {"s": start_dt, "e": end_dt},
        )
        .mappings()
        .all()
    )
    serialized = [_serialize_row(dict(r)) for r in rows]

    archive_id = f"KMP-ARC-{uuid.uuid4().hex[:12].upper()}"
    year_part = start_dt.strftime("%Y")
    month_part = start_dt.strftime("%m")
    s3_key = f"{ARCHIVE_PREFIX}/{module}/{year_part}/{month_part}/{archive_id}_{period_start}_to_{period_end}.jsonl.gz"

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
        "module": module,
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
            "module": module,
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
            "module": module,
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
    if delete_after_verify and serialized:
        ids = [r[delete_col] for r in rows if r.get(delete_col) is not None]
        if ids:
            res = source_db.execute(
                text(f"DELETE FROM {table} WHERE {delete_col} = ANY(:ids)"),
                {"ids": ids},
            )
            source_db.commit()
            deleted_count = res.rowcount or 0

    return {
        "status": "sealed",
        "archive_id": archive_id,
        "module": module,
        "period_start": period_start,
        "period_end": period_end,
        "record_count": len(serialized),
        "compressed_bytes": len(gz_bytes_data),
        "content_sha256": raw_sha256,
        "seal_hmac_prefix": seal_hmac[:16],
        "s3_key": s3_key,
        "hot_rows_pruned": deleted_count,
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
    cfg = ARCHIVE_MODULES.get(module)
    if not cfg:
        raise HTTPException(status_code=400, detail=f"Unsupported archive module '{module}'.")

    if cfg["admin_only"] and not (is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user)):
        raise HTTPException(status_code=403, detail="Super Admin / Assistant Super Admin clearance required for archived audit logs.")

    access = resolve_cold_archive_access(current_user)
    if not access["allowed"]:
        raise HTTPException(status_code=403, detail="Cold Archive access denied.")

    sql = "SELECT * FROM archive_manifests WHERE module = :module"
    params: Dict[str, Any] = {"module": module}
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
        "module": module,
        "scope": access["scope"],
        "count": len(results),
        "manifests_scanned": len(manifest_checks),
        "manifest_integrity": manifest_checks,
        "records": results,
    }
