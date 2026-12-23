# routers/disciplinary_records.py
import json
import re
from datetime import datetime, date
from typing import Optional, List, Dict, Any
import pytz
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, or_, text

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

router = APIRouter(prefix="/api/v1/disciplinary-records", tags=["Disciplinary Records"])

EAT_TZ = pytz.timezone("Africa/Nairobi")
_SCHEMA_VERIFIED = False
_EMPTY_REF_TOKENS = {"", "N/A", "NA", "NIL", "NONE", "-", "--", "NULL"}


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


def _resolve_disciplinary_capabilities(user) -> Dict[str, Any]:
    """
    Two-tier RBAC for Disciplinary Records:
    1. Access (View & Log NEW): Top Tier Command at all levels (PHQ, KMP HQ, Regional, Division/Station).
    2. Edit / Append UPDATE: Strictly restricted to KMP Commander, Deputy KMP Commander,
       KMP Admin, KMP CID Commander (plus Super Admin).
    """
    if not user or _is_charge_office_user(user):
        return {
            "can_access": False,
            "can_create": False,
            "can_edit": False,
            "scope": "NONE",
            "tier": "RESTRICTED",
        }

    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    reg = str(getattr(user, "region", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    perms = _parse_perms(user)
    is_ro = _is_read_only_observer(user)

    # Explicitly exclude non-command support/data roles from auto top-tier clearance
    is_support_staff = any(
        m in pos for m in ("DATA OFFICER", "DATA ASSISTANT", "SOCO", "COORDINATOR")
    )

    is_super = fnum == "A/2408" or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}

    # Regional KMP titles (e.g. "KMP South Commander", "Deputy Commander KMP North")
    is_kmp_sub_region_title = any(
        d in pos for d in ("KMP NORTH", "KMP SOUTH", "KMP EAST")
    )

    # ---- KMP HQ EDIT AUTHORITY (Strictly KMP Commander, Deputy, Admin, KMP CID Commander) ----
    is_kmp_commander = (
        not is_kmp_sub_region_title
        and (
            "KMP COMMANDER" in pos
            or "COMD KMP" in pos
            or "COMMANDER KMP" in pos
        )
    )
    is_kmp_deputy = (
        not is_kmp_sub_region_title
        and (
            "DEPUTY KMP COMMANDER" in pos
            or "DEP KMP COMMANDER" in pos
            or "D/COMD KMP" in pos
            or ("DEPUTY" in pos and "KMP" in pos and "COMMANDER" in pos)
        )
    )
    is_kmp_admin = (
        "KMP ADMIN" in pos
        or "ADMIN KMP" in pos
        or (role == "ADMIN" and reg == "KMP HEADQUARTERS" and not is_support_staff)
    )
    is_kmp_cid_commander = (
        "KMP CID COMMANDER" in pos
        or "CID COMMANDER KMP" in pos
        or "KMP CID COMDR" in pos
        or ("KMP" in pos and "CID" in pos and ("COMMANDER" in pos or "COMDR" in pos))
    )

    can_edit = bool(
        not is_ro
        and (is_super or is_kmp_commander or is_kmp_deputy or is_kmp_admin or is_kmp_cid_commander)
    )

    # ---- TOP TIER ACCESS AT ALL LEVELS ----
    is_phq_top_tier = (
        not is_support_staff
        and any(
            m in pos
            for m in (
                "IGP",
                "DIGP",
                "AIGP",
                "DIRECTOR OPS",
                "DIRECTOR OPERATIONS",
                "DIRECTOR CT",
                "DIRECTOR CI",
                "DIRECTOR CID",
                "DIRECTOR HRM",
                "DIRECTOR LOGISTICS",
                "SYSTEM MANAGER",
            )
        )
    )

    is_kmp_hq_top_tier = (
        not is_support_staff
        and (
            is_kmp_commander
            or is_kmp_deputy
            or is_kmp_admin
            or is_kmp_cid_commander
            or any(
                m in pos
                for m in (
                    "KMP CI COMMANDER",
                    "KMP OPERATIONS COMMANDER",
                    "KMP TRAFFIC",
                    "KMP 999 ERU COMMANDER",
                )
            )
        )
    )

    is_regional_top_tier = (
        not is_support_staff
        and (
            role in {"RPC", "DEPUTY_RPC", "D_RPC", "REGIONAL_ADMIN", "DEPUTY COMMANDER"}
            or is_kmp_sub_region_title
            or any(
                m in pos
                for m in (
                    "RPC",
                    "DEPUTY RPC",
                    "D/RPC",
                    "REGIONAL COMMANDER",
                    "REGIONAL ADMIN",
                )
            )
        )
    )

    is_div_station_top_tier = (
        not is_support_staff
        and (
            role in {"DPC", "DIVISION_ADMIN", "STATION_ADMIN"}
            or any(
                m in pos
                for m in (
                    "DPC",
                    "DIVISION COMMANDER",
                    "DIV COMDR",
                    "OC STATION",
                    "OC STN",
                    "OC DIV",
                )
            )
        )
    )

    explicit_grant = perms.get("acc_disciplinary") is True
    explicit_revoke = perms.get("acc_disciplinary") is False

    can_access = False if explicit_revoke else bool(
        is_super
        or is_phq_top_tier
        or is_kmp_hq_top_tier
        or is_regional_top_tier
        or is_div_station_top_tier
        or explicit_grant
    )

    if is_super or is_phq_top_tier or is_kmp_hq_top_tier or perms.get("global_open") is True or perms.get("global_observer") is True:
        scope = "GLOBAL"
    elif is_regional_top_tier:
        scope = "REGIONAL"
    else:
        scope = "STATION"

    if is_super:
        tier = "SUPER_ADMIN"
    elif can_edit:
        tier = "KMP_TOP_TIER_EDIT"
    elif is_phq_top_tier:
        tier = "PHQ_TOP_TIER"
    elif is_kmp_hq_top_tier:
        tier = "KMP_HQ_COMMANDER"
    elif is_regional_top_tier:
        tier = "REGIONAL_TOP_TIER"
    elif is_div_station_top_tier:
        tier = "DIVISION_STATION_TOP_TIER"
    elif explicit_grant:
        tier = "AUTHORIZED_TOP_TIER"
    else:
        tier = "RESTRICTED"

    return {
        "can_access": can_access,
        "can_create": bool(can_access and not is_ro),
        "can_edit": can_edit,
        "scope": scope if can_access else "NONE",
        "tier": tier,
    }


def _station_variants(station: Optional[str]) -> List[str]:
    raw = str(station or "").strip().upper()
    if not raw:
        return []
    base = raw
    for suffix in (" POLICE STATION", " STATION", " DIVISION", " DIV", " HEADQUARTERS", " HQ"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].strip()
    return [v for v in {raw, base, f"{base} STATION", f"{base} POLICE STATION", f"{base} DIVISION", f"{base} DIV"} if v]


def _clean_ref(val: Optional[str]) -> Optional[str]:
    """Normalizes DOR / DCR / CRB references and converts N/A-style placeholders to None."""
    if val is None:
        return None
    cleaned = re.sub(r"\s+", " ", str(val).strip().upper())
    cleaned = re.sub(r"\s*/\s*", "/", cleaned)
    return None if cleaned in _EMPTY_REF_TOKENS else cleaned


def _check_duplicate_refs(
    db: Session,
    region: str,
    station: str,
    dor: Optional[str],
    dcr: Optional[str],
    crb: Optional[str],
    exclude_root_id: Optional[int] = None,
) -> None:
    """
    Strictly prevents duplicate DOR, DCR, or CRB within the same Region + Station.
    Allows identical numbers across different stations or regions.
    Excludes the record's own version chain (exclude_root_id) during append-only updates.
    """
    M = models.DisciplinaryRecord
    reg_up = (region or "").strip().upper()
    stn_variants = _station_variants(station)
    if not reg_up or not stn_variants:
        return

    checks = [
        ("DOR", M.dor, dor),
        ("DCR", M.dcr, dcr),
        ("CRB", M.crb, crb),
    ]
    for label, col_attr, ref_val in checks:
        if not ref_val:
            continue
        compact_ref = ref_val.replace(" ", "")
        q = db.query(M).filter(
            func.upper(M.region) == reg_up,
            func.upper(M.station).in_(stn_variants),
            col_attr.isnot(None),
            func.replace(func.upper(col_attr), " ", "") == compact_ref,
        )
        if exclude_root_id is not None:
            q = q.filter(func.coalesce(M.root_record_id, M.id) != exclude_root_id)

        existing = q.order_by(M.id.desc()).first()
        if existing:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Duplicate Rejected ({label}): '{ref_val}' is already recorded in "
                    f"{reg_up} / {existing.station} under S/N #{existing.sn} "
                    f"({existing.f_num} {existing.rank} {existing.name}). "
                    f"Identical {label} numbers are only allowed across different stations or regions."
                ),
            )


def _ensure_disciplinary_table(db: Session) -> None:
    """Idempotent table and scoped unique-index setup so NeonDB is always ready on deploy."""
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

        index_ddls = [
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_disc_reg_stn_dor_latest
            ON disciplinary_records (UPPER(region), UPPER(station), UPPER(dor))
            WHERE is_latest = TRUE AND dor IS NOT NULL AND TRIM(dor) <> ''
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_disc_reg_stn_dcr_latest
            ON disciplinary_records (UPPER(region), UPPER(station), UPPER(dcr))
            WHERE is_latest = TRUE AND dcr IS NOT NULL AND TRIM(dcr) <> ''
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_disc_reg_stn_crb_latest
            ON disciplinary_records (UPPER(region), UPPER(station), UPPER(crb))
            WHERE is_latest = TRUE AND crb IS NOT NULL AND TRIM(crb) <> ''
            """,
        ]
        for idx_sql in index_ddls:
            try:
                db.execute(text(idx_sql))
                db.commit()
            except Exception as idx_err:
                db.rollback()
                print(f"⚠️ Disciplinary unique index warning: {idx_err}")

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
@router.get("/my-capabilities")
def get_disciplinary_capabilities(
    current_user: models.Users = Depends(get_current_user),
):
    caps = _resolve_disciplinary_capabilities(current_user)
    if not caps["can_access"]:
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Disciplinary Records are strictly restricted to Top Tier Command at all levels.",
        )
    return caps


@router.get("/lookup-officer")
def lookup_officer_from_nominal_roll(
    f_num: str = Query(..., min_length=2),
    db: Session = Depends(get_db),
    current_user: models.Users = Depends(get_current_user),
):
    """Auto-fills Rank, Name, Region, Station/Unit from Nominal Roll using Force Number."""
    caps = _resolve_disciplinary_capabilities(current_user)
    if not caps["can_access"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Top Tier Command access required.")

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
    caps = _resolve_disciplinary_capabilities(current_user)
    if not caps["can_access"]:
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Disciplinary Records are strictly restricted to Top Tier Command at all levels.",
        )

    _ensure_disciplinary_table(db)
    M = models.DisciplinaryRecord
    q = db.query(M)

    if caps["scope"] == "GLOBAL":
        if region and region.strip().upper() not in ("", "ALL", "ALL REGIONS"):
            q = q.filter(func.upper(M.region) == region.strip().upper())
        if station and station.strip().upper() not in ("", "ALL", "ALL STATIONS"):
            st_vars = _station_variants(station)
            q = q.filter(or_(func.upper(M.station).in_(st_vars), func.upper(M.unit).in_(st_vars)))
    elif caps["scope"] == "REGIONAL":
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
    caps = _resolve_disciplinary_capabilities(current_user)
    if not caps["can_create"]:
        raise HTTPException(
            status_code=403,
            detail="Clearance Denied: Only authorized Top Tier Commanders can log new disciplinary records.",
        )

    _ensure_disciplinary_table(db)
    eat_now = now_eat()

    final_region = (
        (payload.region or getattr(current_user, "region", "") or "KMP HEADQUARTERS").strip().upper()
        if caps["scope"] == "GLOBAL"
        else (getattr(current_user, "region", "") or payload.region or "KMP HEADQUARTERS").strip().upper()
    )
    final_station = (
        (payload.station or payload.unit or getattr(current_user, "station", "") or "").strip().upper()
        if caps["scope"] in {"GLOBAL", "REGIONAL"}
        else (getattr(current_user, "station", "") or payload.station or payload.unit).strip().upper()
    )

    try:
        charged_dt = date.fromisoformat(payload.date_charged.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Date Charged. Use YYYY-MM-DD.")

    clean_dor = _clean_ref(payload.dor)
    clean_dcr = _clean_ref(payload.dcr)
    clean_crb = _clean_ref(payload.crb)

    if not any((clean_dor, clean_dcr, clean_crb)):
        raise HTTPException(
            status_code=400,
            detail="At least one unique reference number (DOR, DCR, or CRB) is required to register a disciplinary record.",
        )

    _check_duplicate_refs(
        db=db,
        region=final_region,
        station=final_station,
        dor=clean_dor,
        dcr=clean_dcr,
        crb=clean_crb,
    )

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
        dor=clean_dor,
        dcr=clean_dcr,
        crb=clean_crb,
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

    try:
        db.add(obj)
        db.flush()
        obj.sn = obj.id
        obj.root_record_id = obj.id
        db.commit()
        db.refresh(obj)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Rejected: DOR/DCR/CRB reference already exists for {final_region} / {final_station}.",
        )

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
    Append-only UPDATE: Strictly restricted to KMP Commander, Deputy KMP Commander,
    KMP Admin, and KMP CID Commander (plus Super Admin).
    Preserves the original record (v1) and all prior versions untouched.
    """
    caps = _resolve_disciplinary_capabilities(current_user)
    if not caps["can_edit"]:
        raise HTTPException(
            status_code=403,
            detail=(
                "Edit Restricted: Modifying or updating disciplinary records is strictly restricted to "
                "KMP Commander, Deputy KMP Commander, KMP Admin, and KMP CID Commander."
            ),
        )

    _ensure_disciplinary_table(db)
    M = models.DisciplinaryRecord
    target = db.query(M).filter(M.id == record_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Original disciplinary record not found.")

    try:
        charged_dt = date.fromisoformat(payload.date_charged.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Date Charged. Use YYYY-MM-DD.")

    root_id = target.root_record_id or target.id
    upd_region = (payload.region or target.region).strip().upper()
    upd_station = (payload.station or target.station).strip().upper()
    clean_dor = _clean_ref(payload.dor)
    clean_dcr = _clean_ref(payload.dcr)
    clean_crb = _clean_ref(payload.crb)

    if not any((clean_dor, clean_dcr, clean_crb)):
        raise HTTPException(
            status_code=400,
            detail="At least one unique reference number (DOR, DCR, or CRB) is required.",
        )

    _check_duplicate_refs(
        db=db,
        region=upd_region,
        station=upd_station,
        dor=clean_dor,
        dcr=clean_dcr,
        crb=clean_crb,
        exclude_root_id=root_id,
    )

    max_ver = (
        db.query(func.max(M.version_no))
        .filter(or_(M.root_record_id == root_id, M.id == root_id))
        .scalar()
        or target.version_no
        or 1
    )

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
        region=upd_region,
        station=upd_station,
        unit=payload.unit.strip().upper(),
        dor=clean_dor,
        dcr=clean_dcr,
        crb=clean_crb,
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

    try:
        # Release is_latest on prior versions and flush BEFORE inserting new_ver
        db.query(M).filter(or_(M.root_record_id == root_id, M.id == root_id)).update(
            {M.is_latest: False}, synchronize_session=False
        )
        db.flush()

        db.add(new_ver)
        db.flush()
        new_ver.sn = new_ver.id
        db.commit()
        db.refresh(new_ver)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate Rejected: DOR/DCR/CRB reference already exists for {upd_region} / {upd_station}.",
        )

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
