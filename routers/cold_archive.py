from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity
from services.cold_archive import (
    ARCHIVE_MODULES,
    ensure_archive_manifest_table,
    is_assistant_super_admin_actor,
    is_super_admin_actor,
    query_cold_archive,
    resolve_cold_archive_access,
    run_cold_archive,
)

router = APIRouter(prefix="/api/v1/archive", tags=["Cold Archive"])


class ArchiveRunRequest(BaseModel):
    module: str = Field(..., description="e.g. activity_logs, crime_reports, lockups, charge_office_handovers")
    period_start: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_end: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    delete_after_verify: bool = False


def _require_cold_archive_access(current_user: models.Users, logs_db: Session, action_label: str) -> dict:
    access = resolve_cold_archive_access(current_user)
    if not access["allowed"]:
        detail = (
            "Cold Archive access is locked by Super Admin revocation; only Super Admin can reinstate it."
            if access["locked_by_super_admin"]
            else "Clearance Denied: Cold Archive is restricted to Top-Tier Command or Regional-cleared officers in Admin Approvals."
        )
        record_neon_activity(
            logs_db=logs_db,
            fnum=current_user.fnum,
            action_type="COLD_ARCHIVE_DENIED",
            module="SECURITY_VAULT",
            target_id=action_label,
            changes_summary=f"Denied {current_user.fnum} ({current_user.role}) {action_label}: {detail}",
        )
        raise HTTPException(status_code=403, detail=detail)
    return access


@router.get("/access")
def get_cold_archive_access(current_user: models.Users = Depends(get_current_user)):
    access = resolve_cold_archive_access(current_user)
    return {
        "allowed": access["allowed"],
        "scope": access["scope"],
        "locked_by_super_admin": access["locked_by_super_admin"],
        "can_archive_audit_logs": is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user),
    }


@router.get("/manifests")
def list_manifests(
    module: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    _require_cold_archive_access(current_user, logs_db, "LIST_MANIFESTS")
    ensure_archive_manifest_table(db)

    sql = "SELECT * FROM archive_manifests"
    params = {}
    if module:
        if module not in ARCHIVE_MODULES:
            raise HTTPException(status_code=400, detail="Unknown archive module.")
        sql += " WHERE module = :module"
        params["module"] = module
    sql += " ORDER BY period_start DESC, id DESC LIMIT 200"
    rows = [dict(r) for r in db.execute(text(sql), params).mappings().all()]
    if not (is_super_admin_actor(current_user) or is_assistant_super_admin_actor(current_user)):
        rows = [r for r in rows if r.get("module") != "activity_logs"]
    return {"manifests": rows}


@router.post("/run")
def trigger_archive(
    req: ArchiveRunRequest,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    _require_cold_archive_access(current_user, logs_db, "SEAL_ARCHIVE")
    result = run_cold_archive(
        db=db,
        logs_db=logs_db,
        current_user=current_user,
        module=req.module,
        period_start=req.period_start,
        period_end=req.period_end,
        delete_after_verify=req.delete_after_verify,
    )
    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="COLD_ARCHIVE_SEALED",
        module="SECURITY_VAULT",
        target_id=result["archive_id"],
        changes_summary=(
            f"Sealed {result['record_count']} {req.module} records ({req.period_start}..{req.period_end}) "
            f"to S3; pruned {result['hot_rows_pruned']} hot rows."
        ),
    )
    return result


@router.get("/query")
def query_archive(
    module: str = Query(...),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    _require_cold_archive_access(current_user, logs_db, "QUERY_ARCHIVE")
    result = query_cold_archive(
        db=db,
        current_user=current_user,
        module=module,
        date_from=date_from,
        date_to=date_to,
        search=search,
        station=station,
        limit=limit,
    )
    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="COLD_ARCHIVE_QUERY",
        module="SECURITY_VAULT",
        target_id=module,
        changes_summary=(
            f"Queried Cold Archive [{module}] ({date_from or 'ALL'}..{date_to or 'ALL'}, "
            f"station={station or 'ALL'}, search={search or 'NONE'}) -> {result['count']} record(s), "
            f"manifests={result['manifests_scanned']}."
        ),
    )
    return result
