# routers/disciplinary_records.py
import json
from datetime import datetime, date
from typing import Optional, List
import pytz
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func, or_, text

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1/disciplinary-records", tags=["Disciplinary Records"])

EAT_TZ = pytz.timezone("Africa/Nairobi")
_SCHEMA_VERIFIED = False


def now_eat() -> datetime:
    return datetime.now(EAT_TZ).replace(tzinfo=None)


def format_officer_sig(user) -> str:
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    rank = str(getattr(user, "rank", "") or "").strip().upper()
    name = str(getattr(user, "name", "") or "").strip().upper()
    return " ".join(part for part in (fnum, rank, name) if part) or "UNKNOWN OFFICER"


def _parse_perms(user) -> dict:
    perms = getattr(user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    return perms if isinstance(perms, dict) else {}


def _is_charge_office_user(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    return (
        role in {"CHARGE_OFFICE", "STATION_CHARGE_OFFICE", "CO_DESK"}
        or "CHARGE OFFICE" in pos
        or fnum.startswith("CO-")
        or fnum.startswith("CO_")
    )


def _is_read_only_observer(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    perms = _parse_perms(user)
    return perms.get("global_observer") is True and perms.get("global_open") is not True and role != "SUPER_ADMIN"


def _is_global_viewer(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    reg = str(getattr(user, "region", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = _parse_perms(user)
    return (
        fnum == "A/2408"
        or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "ADMIN"}
        or reg in {"KMP HEADQUARTERS", "POLICE HEADQUARTERS"}
        or perms.get("global_open") is True
        or perms.get("global_observer") is True
        or perms.get("view_global_roster") is True
    )


def _is_regional_viewer(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    return (
        role in {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "ASSISTANT_REGIONAL_ADMIN", "DEPUTY COMMANDER"}
        or any(m in pos for m in ("RPC", "DEPUTY RPC", "REGIONAL COMMANDER", "REGIONAL HR", "REGIONAL ADMIN", "REGIONAL DATA"))
    )


def _station_variants(station: Optional[str]) -> List[str]:
    raw = str(station or "").strip().upper()
    if not raw:
        return []
    base = raw
    for suffix in (" POLICE STATION", " STATION", " DIVISION", " DIV", " HEADQUARTERS", " HQ"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].strip()
    return [v for v in {raw, base, f"{base} STATION", f"{base} POLICE STATION", f"{base} DIVISION", f"{base} DIV"} if v]


def _ensure_disciplinary_table(db: Session) -> None:
    """Idempotent table creation so NeonDB is always ready on deploy."""
    global _SCHEMA_VERIFIED
    if _SCHEMA_VERIFIED:
        return
    try:
        db.execute(text("""
            CREATE TABLE IF NOT EXISTS disciplinary_records (
                id SERIAL PRIMARY KEY,
                sn INTEGER,
                root_record_id INTEGER,
                parent_record_id INTEGER,
                version_no INTEGER NOT NULL DEFAULT 1,
                entry_mode VARCHAR(20) NOT NULL DEFAULT 'NEW',
                is_latest BOOLEAN NOT NULL DEFAULT TRUE,
                f_num VARCHAR(64) NOT NULL,
                rank VARCHAR(64) NOT NULL,
                name VARCHAR(180) NOT NULL,
                region VARCHAR(120) NOT NULL,
                station VARCHAR(140) NOT NULL,
                unit VARCHAR(160) NOT NULL,
                dor VARCHAR(120),
                dcr VARCHAR(120),
                crb VARCHAR(120),
                offence TEXT NOT NULL,
                date_charged DATE NOT NULL,
                status_decision VARCHAR(160) NOT NULL,
                remarks TEXT,
                entered_by VARCHAR(180) NOT NULL,
                entered_by_fnum VARCHAR(64) NOT NULL,
                date_recorded DATE NOT NULL,
                time_recorded VARCHAR(32) NOT NULL,
                created_at TIMESTAMP NOT NULL
            )
        """))
        db.commit()
        _SCHEMA_VERIFIED = True
    except Exception as e:
        db.rollback()
        print(f"⚠️ Disciplinary table check warning: {e}")


def _serialize(obj) -> dict:
    out = {}
    for col in obj.__table__.columns:
        val = getattr(obj, col.key)
        out[col.key] = val.isoformat() if isinstance(val, (datetime, date)) else val
    return out


# ===================== PAYLOADS =====================
class DisciplinaryPayload(BaseModel):
    f_num: str
    rank: str
    name: str
    region: Optional[str] = None
    station: Optional[str] = None
    unit: str
    dor: Optional[str] = None
    dcr: Optional[str] = None
    crb: Optional[str] = None
    offence: str
    date_charged: str  # YYYY-MM-DD
    status_decision: str
    remarks: Optional[str] = None


# ===================== ROUTES =====================
@router.get("/lookup-officer")
def lookup_officer_from_nominal_roll(
    f_num: str = Query(..., min_length=2),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Auto-fills Rank, Name, Region, Station/Unit from Nominal Roll using Force Number."""
    if _is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Access Denied for Charge Office accounts.")

    clean_fnum = f_num.strip().upper()
    NomModel = getattr(models, "Nominal_Roll", None) or getattr(models, "NominalRoll", None)
    if not NomModel or not hasattr(NomModel, "__table__"):
        return {"found": False}

    cols = {c.key for c in NomModel.__table__.columns}
    fnum_cols = [c for c in ("fnum", "f_num", "force_no", "file_no", "ipps") if c in cols]
    if not fnum_cols:
        return {"found": False}

    row = db.query(NomModel).filter(
        or_(*[func.upper(getattr(NomModel, c)) == clean_fnum for c in fnum_cols])
    ).first()
    if not row:
        return {"found": False}

    return {
        "found": True,
        "f_num": clean_fnum,
        "rank": str(getattr(row, "rank", "") or "").strip().upper(),
        "name": str(getattr(row, "name", "") or getattr(row, "full_name", "") or "").strip().upper(),
        "region": str(getattr(row, "region", "") or "").strip().upper(),
        "station": str(getattr(row, "station", "") or getattr(row, "division", "") or "").strip().upper(),
        "unit": str(getattr(row, "unit", "") or getattr(row, "station", "") or getattr(row, "department", "") or "").strip().upper(),
    }


@router.get("")
def list_disciplinary_records(
    region: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    date_field: str = Query(default="date_charged"),  # date_charged | date_recorded
    latest_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    if _is_charge_office_user(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Disciplinary Records are restricted to HR / Command personnel.")

    _ensure_disciplinary_table(db)
    M = models.DisciplinaryRecord
    q = db.query(M)

    # Jurisdiction scoping matching Nominal Roll / KMP hierarchy
    if _is_global_viewer(current_user):
        if region and region.strip().upper() not in ("", "ALL", "ALL REGIONS"):
            q = q.filter(func.upper(M.region) == region.strip().upper())
        if station and station.strip().upper() not in ("", "ALL", "ALL STATIONS"):
            st_vars = _station_variants(station)
            q = q.filter(or_(func.upper(M.station).in_(st_vars), func.upper(M.unit).in_(st_vars)))
    elif _is_regional_viewer(current_user):
        u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
        q = q.filter(func.upper(M.region) == u_reg)
        if station and station.strip().upper() not in ("", "ALL", "ALL STATIONS"):
            st_vars = _station_variants(station)
            q = q.filter(or_(func.upper(M.station).in_(st_vars), func.upper(M.unit).in_(st_vars)))
    else:
        u_stn = str(getattr(current_user, "station", "") or "").strip().upper()
        if u_stn:
            st_vars = _station_variants(u_stn)
            q = q.filter(or_(func.upper(M.station).in_(st_vars), func.upper(M.unit).in_(st_vars)))

    if latest_only:
        q = q.filter(M.is_latest == True)

    target_date_col = M.date_recorded if date_field == "date_recorded" else M.date_charged
    if date_from:
        try:
            q = q.filter(target_date_col >= date.fromisoformat(date_from.strip()))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_from format. Use YYYY-MM-DD.")
    if date_to:
        try:
            q = q.filter(target_date_col <= date.fromisoformat(date_to.strip()))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_to format. Use YYYY-MM-DD.")

    if search and search.strip():
        pat = f"%{search.strip().upper()}%"
        q = q.filter(or_(
            func.upper(M.f_num).like(pat),
            func.upper(M.rank).like(pat),
            func.upper(M.name).like(pat),
            func.upper(M.unit).like(pat),
            func.upper(M.station).like(pat),
            func.upper(M.region).like(pat),
            func.upper(func.coalesce(M.dor, "")).like(pat),
            func.upper(func.coalesce(M.dcr, "")).like(pat),
            func.upper(func.coalesce(M.crb, "")).like(pat),
            func.upper(M.offence).like(pat),
            func.upper(M.status_decision).like(pat),
            func.upper(M.entered_by).like(pat),
        ))

    rows = q.order_by(M.id.desc()).all()
    return [_serialize(r) for r in rows]


@router.post("", status_code=201)
def create_disciplinary_record(
    payload: DisciplinaryPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    if _is_charge_office_user(current_user) or _is_read_only_observer(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Read-only or unauthorized account.")

    _ensure_disciplinary_table(db)
    eat_now = now_eat()
    is_global = _is_global_viewer(current_user)

    final_region = (
        (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
        if is_global
        else (getattr(current_user, "region", "") or payload.region or "KMP HEADQUARTERS").strip().upper()
    )
    final_station = (
        (payload.station or payload.unit or getattr(current_user, "station", "") or "").strip().upper()
        if (is_global or _is_regional_viewer(current_user))
        else (getattr(current_user, "station", "") or payload.station or payload.unit).strip().upper()
    )

    try:
        charged_dt = date.fromisoformat(payload.date_charged.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Date Charged. Use YYYY-MM-DD.")

    entered_sig = format_officer_sig(current_user)
    obj = models.DisciplinaryRecord(
        version_no=1,
        entry_mode="NEW",
        is_latest=True,
        f_num=payload.f_num.strip().upper(),
        rank=payload.rank.strip().upper(),
        name=payload.name.strip().upper(),
        region=final_region,
        station=final_station,
        unit=payload.unit.strip().upper(),
        dor=(payload.dor or "").strip().upper() or None,
        dcr=(payload.dcr or "").strip().upper() or None,
        crb=(payload.crb or "").strip().upper() or None,
        offence=payload.offence.strip().upper(),
        date_charged=charged_dt,
        status_decision=payload.status_decision.strip().upper(),
        remarks=(payload.remarks or "").strip() or None,
        entered_by=entered_sig,
        entered_by_fnum=str(current_user.fnum or "").strip().upper(),
        date_recorded=eat_now.date(),
        time_recorded=eat_now.strftime("%H:%M:%S EAT"),
        created_at=eat_now,
    )
    db.add(obj)
    db.flush()
    obj.sn = obj.id
    obj.root_record_id = obj.id
    db.commit()
    db.refresh(obj)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="CREATE",
        module="DISCIPLINARY_RECORDS",
        target_id=str(obj.sn),
        changes_summary=(
            f"Logged NEW disciplinary record #{obj.sn} for {obj.f_num} {obj.rank} {obj.name} "
            f"({obj.unit}) — DOR: {obj.dor or 'N/A'}, DCR: {obj.dcr or 'N/A'}, Status: {obj.status_decision}."
        ),
    )
    return _serialize(obj)


@router.post("/{record_id}/update", status_code=201)
def append_disciplinary_update(
    record_id: int,
    payload: DisciplinaryPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Append-only UPDATE: Preserves the original record (v1) and all prior versions untouched.
    Inserts a new linked UPDATE row (v2, v3, ...) under the same root_record_id.
    """
    if _is_charge_office_user(current_user) or _is_read_only_observer(current_user):
        raise HTTPException(status_code=403, detail="Clearance Denied: Read-only or unauthorized account.")

    _ensure_disciplinary_table(db)
    M = models.DisciplinaryRecord
    target = db.query(M).filter(M.id == record_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Original disciplinary record not found.")

    # Enforce jurisdiction check on updates
    if not _is_global_viewer(current_user):
        if _is_regional_viewer(current_user):
            u_reg = str(getattr(current_user, "region", "") or "").strip().upper()
            if str(target.region or "").strip().upper() != u_reg:
                raise HTTPException(status_code=403, detail="Access Denied: Record belongs to another region.")
        else:
            u_vars = set(_station_variants(getattr(current_user, "station", "")))
            if u_vars and str(target.station or "").strip().upper() not in u_vars:
                raise HTTPException(status_code=403, detail="Access Denied: Record belongs to another station.")

    try:
        charged_dt = date.fromisoformat(payload.date_charged.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Date Charged. Use YYYY-MM-DD.")

    root_id = target.root_record_id or target.id
    max_ver = db.query(func.max(M.version_no)).filter(M.root_record_id == root_id).scalar() or target.version_no or 1

    # Only update the is_latest pointer — original data fields remain 100% intact
    db.query(M).filter(M.root_record_id == root_id).update({M.is_latest: False}, synchronize_session=False)

    eat_now = now_eat()
    entered_sig = format_officer_sig(current_user)

    new_ver = M(
        root_record_id=root_id,
        parent_record_id=target.id,
        version_no=max_ver + 1,
        entry_mode="UPDATE",
        is_latest=True,
        f_num=payload.f_num.strip().upper(),
        rank=payload.rank.strip().upper(),
        name=payload.name.strip().upper(),
        region=(payload.region or target.region).strip().upper(),
        station=(payload.station or target.station).strip().upper(),
        unit=payload.unit.strip().upper(),
        dor=(payload.dor or "").strip().upper() or None,
        dcr=(payload.dcr or "").strip().upper() or None,
        crb=(payload.crb or "").strip().upper() or None,
        offence=payload.offence.strip().upper(),
        date_charged=charged_dt,
        status_decision=payload.status_decision.strip().upper(),
        remarks=(payload.remarks or "").strip() or None,
        entered_by=entered_sig,
        entered_by_fnum=str(current_user.fnum or "").strip().upper(),
        date_recorded=eat_now.date(),
        time_recorded=eat_now.strftime("%H:%M:%S EAT"),
        created_at=eat_now,
    )
    db.add(new_ver)
    db.flush()
    new_ver.sn = new_ver.id
    db.commit()
    db.refresh(new_ver)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="UPDATE",
        module="DISCIPLINARY_RECORDS",
        target_id=str(new_ver.sn),
        changes_summary=(
            f"Appended UPDATE v{new_ver.version_no} (S/N #{new_ver.sn}, original #{root_id}) "
            f"for {new_ver.f_num} {new_ver.rank} {new_ver.name} — Status: {new_ver.status_decision}."
        ),
    )
    return _serialize(new_ver)
