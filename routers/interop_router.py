# routers/interop_router.py
"""
KMP-CSDMS Inter-Agency Interoperability Router (/api/v1/interop)

Provides RBAC-gated, territorially scoped, idempotent, audit-logged endpoints for:
  1. UPF internal CRMS case-reference synchronization
  2. CID perusal / investigation handoff (with 48-hour custody alert flags)
  3. ODPP PROCAMIS sanction submission (CRB & TAR via NITA-U UGHub VPN/mTLS)
  4. Signed inbound read-only callbacks from:
       - ODPP PROCAMIS / Judiciary ECCMIS (/callbacks/court-status)
       - UPF CID / CRMS (/callbacks/cid-status)
       - Uganda Prisons Service UPS (/callbacks/prison-status)
  5. Closed-loop Court Exhibit Disposal Order confirmation synced to impounded_exhibits
  6. Scoped case correlation dashboard, lookup by crime_report_id or escalated ref,
     caller clearance probe (/my-access), and gateway readiness probe (/health)

Default mode is SAFE STUB / DRY-RUN (`INTEROP_ENABLED=false`) so this router
can run in production without transmitting live data before MOUs, SLAs, and
NITA-U UGHub VPN credentials are provisioned.
"""

import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app import models
from app.database import get_db, get_logs_db
from app.models import InteropCaseLink, InteropTransactionLog, get_eat_time
from auth import get_current_user
from routers.activity_logger import record_neon_activity
from services.interop_access import (
    InteropAccess,
    _expand_unit_variants,
    apply_interop_scope,
    assert_case_in_interop_scope,
    build_station_code,
    detect_ref_type,
    resolve_interop_access,
)

router = APIRouter(
    prefix="/api/v1/interop",
    tags=["Inter-Agency Interoperability (CRMS / CID / ODPP / ECCMIS / UPS)"],
)

EAT_TZ = timezone(timedelta(hours=3))

# Prohibited fields under Cap 97 data minimization (never emit in metadata handoffs)
PROHIBITED_METADATA_KEYS = {
    "nin",
    "tin",
    "bank_account",
    "account_number",
    "salary",
    "payroll",
    "password",
    "password_hash",
    "otp",
    "ipps_secret",
}

PROSECUTABLE_ODPP_REF_TYPES = {"CRB", "TAR"}

_INTEROP_UNIVERSAL_KILL_ACTIVE = False

TOP_TIER_INTEROP_POSITIONS = (
    "PRINCIPAL SUPER ADMIN",
    "SUPER ADMIN",
    "ASSISTANT SUPER ADMIN",
    "KMP COMMANDER",
    "DEPUTY KMP COMMANDER",
    "COMD KMP",
    "KMP ADMIN",
    "KMP ADMIN OFFICER",
    "ADMIN KMP",
    "DIRECTOR OPS",
    "DIRECTOR OPERATIONS",
    "DIRECTOR CID",
    "DIRECTOR CI",
    "DIRECTOR CT",
)

REGIONAL_TIER_ROLES = {
    "RPC",
    "DEPUTY_RPC",
    "D_RPC",
    "DEPUTY COMMANDER",
    "REGIONAL_ADMIN",
    "SYSTEM_MANAGER",
    "ASSISTANT_SYSTEM_MANAGER",
}

REGIONAL_TIER_POSITIONS = (
    "RPC",
    "D/RPC",
    "DEP RPC",
    "DEPUTY RPC",
    "REGIONAL COMMANDER",
    "DEPUTY COMMANDER",
    "REGIONAL HR",
    "HR OFFICER",
    "HUMAN RESOURCE",
    "REGIONAL ADMIN",
    "REGIONAL DATA",
)


def _normalize_interop_region(val: Optional[str]) -> str:
    raw = str(val or "").strip().upper()
    if raw in {"KMP", "KMP HQ", "KMP HQS", "KMP HEADQUATERS"}:
        return "KMP HEADQUARTERS"
    if raw in {"NAGURU", "POLICE HQ", "UPF HQ"}:
        return "POLICE HEADQUARTERS"
    return raw


def _region_query_variants(region_val: Optional[str]) -> List[str]:
    raw = str(region_val or "").strip().upper()
    norm = _normalize_interop_region(raw)
    variants = {v for v in (raw, norm) if v}
    if norm == "KMP HEADQUARTERS":
        variants.update({"KMP", "KMP HQ", "KMP HQS", "KMP HEADQUATERS"})
    elif norm == "POLICE HEADQUARTERS":
        variants.update({"NAGURU", "POLICE HQ", "UPF HQ"})
    return list(variants)


def _normalize_interop_station(val: Optional[str]) -> str:
    raw = str(val or "").strip().upper()
    cleaned = re.sub(
        r"\b(POLICE\s+STATION|POL\s+STN|P/STN|DIVISION|DIV)\b",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if cleaned in {"OLD KLA", "OK", "OLD K", "O/K"}:
        return "OLD KAMPALA"
    return cleaned or raw


def _expand_interop_station_variants(station_val: str) -> List[str]:
    raw = str(station_val or "").strip().upper()
    norm = _normalize_interop_station(raw)
    variants = {raw, norm}

    aliases = {
        "OLD KAMPALA": {
            "OLD KAMPALA", "OLD KLA", "OK", "OLD K", "O/K",
            "OLD KAMPALA DIVISION", "OLD KAMPALA POLICE STATION",
        },
        "KAWEMPE": {"KAWEMPE", "KAWEMPE POLICE STATION", "KAWEMPE DIVISION"},
    }
    for canonical, group in aliases.items():
        if raw in group or norm == canonical:
            variants.update(group)

    try:
        variants.update(str(v).strip().upper() for v in _expand_unit_variants({raw, norm}) if v)
    except Exception:
        pass

    expanded = set()
    for v in list(variants):
        if not v:
            continue
        expanded.add(v)
        for suffix in (" POLICE STATION", " POL STN", " P/STN", " DIVISION", " DIV"):
            if v.endswith(suffix):
                expanded.add(v[: -len(suffix)].strip())
            else:
                expanded.add(f"{v}{suffix}")
    return [v for v in expanded if v]


def _resolve_effective_interop_scope(user, access: Optional[InteropAccess] = None) -> str:
    """
    Returns 'GLOBAL', 'REGIONAL', 'DIVISION', or 'STATION':
      - GLOBAL: Super Admin, Assistant Super Admin, A/2408, IGP/DIGP, Top-Tier KMP Command
      - REGIONAL: RPCs, Deputy RPCs, Regional HR / HR Officers, Regional Admins
      - DIVISION / STATION: Falls back to access.scope
    """
    if not user:
        return access.scope if access else "STATION"

    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()

    # 1. Super Admin & Top-Tier Command -> ALL REGIONS
    if (
        "A/2408" in fnum
        or role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "IGP", "DIGP"}
        or any(kw in pos for kw in TOP_TIER_INTEROP_POSITIONS)
    ):
        return "GLOBAL"

    # 2. RPCs, Regional HR & Regional Admins -> OWN REGION
    if (
        role in REGIONAL_TIER_ROLES
        or any(kw in pos for kw in REGIONAL_TIER_POSITIONS)
    ):
        return "REGIONAL"

    # 3. Respect existing GLOBAL/REGIONAL/DIVISION/STATION from resolve_interop_access
    if access and access.scope in {"GLOBAL", "ALL", "KMP_ALL"}:
        return "GLOBAL"
    return access.scope if access else "STATION"


def _apply_effective_interop_scope(db: Session, current_user, access: InteropAccess, query, model):
    """Applies unified effective scope so Super Admin/Top-Tier bypass stale REGIONAL rules."""
    effective_scope = _resolve_effective_interop_scope(current_user, access)
    if effective_scope == "GLOBAL":
        return query, effective_scope
    if effective_scope == "REGIONAL":
        user_reg = _normalize_interop_region(getattr(current_user, "region", ""))
        if not user_reg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Jurisdiction Error: Your account has no assigned region for Interop access.",
            )
        return (
            query.filter(func.upper(func.trim(model.region)).in_(_region_query_variants(user_reg))),
            effective_scope,
        )
    return apply_interop_scope(db, current_user, access, query, model), effective_scope


def _assert_effective_case_scope(
    db: Session,
    current_user,
    access: InteropAccess,
    case_region: Optional[str],
    case_division: Optional[str],
    case_station: Optional[str],
) -> str:
    """Validates single-case access against unified effective scope."""
    effective_scope = _resolve_effective_interop_scope(current_user, access)
    if effective_scope == "GLOBAL":
        return effective_scope
    if effective_scope == "REGIONAL":
        user_reg = _normalize_interop_region(getattr(current_user, "region", ""))
        target_reg = _normalize_interop_region(case_region)
        if not user_reg or (target_reg and target_reg != user_reg):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Jurisdiction Denied: Your regional clearance is restricted to {user_reg or 'your assigned region'}.",
            )
        return effective_scope
    assert_case_in_interop_scope(db, current_user, access, case_region, case_division, case_station)
    return effective_scope


def _can_toggle_interop_kill(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().upper()
    pos = str(getattr(user, "position", "") or "").strip().upper()
    fnum = str(getattr(user, "fnum", "") or "").strip().upper()
    if role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"} or "A/2408" in fnum:
        return True
    if "KMP COMMANDER" in pos or "DEPUTY KMP COMMANDER" in pos:
        return True
    if "KMP" in pos and "CID" in pos:
        return True
    return False


# ====================================================================
# 1. ENVIRONMENT CONFIGURATION (NO HARDCODED SECRETS)
# ====================================================================
def _env_bool(key: str, default: bool = False) -> bool:
    return os.getenv(key, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _get_config() -> Dict[str, Any]:
    return {
        "interop_enabled": _env_bool("INTEROP_ENABLED", False),
        "crms_enabled": _env_bool("INTEROP_CRMS_ENABLED", False),
        "cid_enabled": _env_bool("INTEROP_CID_ENABLED", False),
        "ughub_enabled": _env_bool("INTEROP_UGHUB_ENABLED", False),
        "fallback_export_enabled": _env_bool("INTEROP_FALLBACK_EXPORT_ENABLED", True),
        "crms_base_url": os.getenv("CRMS_API_BASE_URL", "").rstrip("/"),
        "ughub_base_url": os.getenv("UGHUB_BASE_URL", "").rstrip("/"),
        "ughub_api_token": os.getenv("UGHUB_API_TOKEN", ""),
        "webhook_hmac_secret": os.getenv("INTEROP_WEBHOOK_HMAC_SECRET", ""),
        "mtls_required": _env_bool("INTEROP_MTLS_REQUIRED", True),
        "http_timeout_sec": float(os.getenv("INTEROP_HTTP_TIMEOUT_SEC", "12.0")),
        "client_cert_path": os.getenv("UGHUB_CLIENT_CERT_PATH", ""),
        "client_key_path": os.getenv("UGHUB_CLIENT_KEY_PATH", ""),
        "ca_bundle_path": os.getenv("UGHUB_CA_BUNDLE_PATH", ""),
        "custody_warn_hours": int(os.getenv("INTEROP_CUSTODY_WARN_HOURS", "36")),
        "custody_limit_hours": int(os.getenv("INTEROP_CUSTODY_LIMIT_HOURS", "48")),
    }


def _to_naive_eat(dt: Optional[datetime]) -> Optional[datetime]:
    """Converts aware datetimes to naive EAT for uniform PostgreSQL storage."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(EAT_TZ).replace(tzinfo=None)
    return dt


def _ref_variants(ref_val: Optional[str]) -> List[str]:
    """Builds uppercase match variants for SD / CRB / GEF / DEF / CRR / TAR references."""
    raw = str(ref_val or "").strip().upper()
    if not raw:
        return []
    variants = {raw}
    stripped_sd = re.sub(r"^SD\s*REF\s*:\s*", "", raw).strip()
    if stripped_sd and stripped_sd != raw:
        variants.update({stripped_sd, f"SD REF: {stripped_sd}", f"SD REF:{stripped_sd}"})
    elif detect_ref_type(raw) == "SD" and not raw.startswith("SD REF"):
        bare = re.sub(r"^SD[\s/:]+", "", raw).strip()
        if bare:
            variants.update({bare, f"SD REF: {bare}", f"SD REF:{bare}", f"SD/{bare}"})
    no_colon = re.sub(r":\s*", " ", raw).strip()
    variants.add(no_colon)
    return list(variants)


def _officer_signature(user) -> str:
    fnum = str(getattr(user, "fnum", "") or "").strip()
    rank = str(getattr(user, "rank", "") or "").strip()
    name = str(getattr(user, "name", "") or "").strip()
    return f"{fnum} {rank} {name}".strip().upper() or "UNKNOWN OFFICER"


# ====================================================================
# 2. PYDANTIC SCHEMAS (v2 WITH v1 BACKWARDS COMPATIBILITY)
# ====================================================================
class CorrelationKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    crime_report_id: Optional[int] = Field(default=None, ge=1)
    kmp_sd_ref: Optional[str] = Field(default=None, min_length=3, max_length=64, examples=["SD/01/18/12/2026"])
    origin_ref: Optional[str] = Field(default=None, min_length=3, max_length=64)
    current_ref: Optional[str] = Field(default=None, min_length=3, max_length=64)
    ref_type: Optional[Literal["SD", "CRB", "GEF", "DEF", "CRR", "TAR", "CID"]] = None
    station_code: Optional[str] = Field(default=None, min_length=3, max_length=40, examples=["KMP-SOUTH-NSANGI"])
    crms_ref: Optional[str] = Field(default=None, max_length=64)
    cid_crb_no: Optional[str] = Field(default=None, max_length=64, examples=["NSG/CRB/0000/2026"])
    procamis_case_id: Optional[str] = Field(default=None, max_length=80)
    eccmis_file_no: Optional[str] = Field(default=None, max_length=80)

    @field_validator(
        "kmp_sd_ref",
        "origin_ref",
        "current_ref",
        "station_code",
        "crms_ref",
        "cid_crb_no",
        "procamis_case_id",
        "eccmis_file_no",
        mode="before",
    )
    @classmethod
    def normalize_ids(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip().upper()
        return s or None

    @model_validator(mode="after")
    def ensure_reference_consistency(self):
        primary_origin = self.origin_ref or self.kmp_sd_ref or self.current_ref or self.cid_crb_no
        if not primary_origin and not self.crime_report_id and not self.eccmis_file_no and not self.procamis_case_id:
            raise ValueError("At least one case reference (`kmp_sd_ref`, `current_ref`, `origin_ref`, or `crime_report_id`) is required.")
        if primary_origin:
            self.origin_ref = primary_origin
            self.kmp_sd_ref = self.kmp_sd_ref or primary_origin
            self.current_ref = self.current_ref or self.kmp_sd_ref or primary_origin
            if not self.ref_type:
                self.ref_type = detect_ref_type(self.current_ref)  # type: ignore
            if self.ref_type == "CRB" and not self.cid_crb_no:
                self.cid_crb_no = self.current_ref
        return self


class CustodyFlag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suspects_in_custody: int = Field(default=0, ge=0, le=500)
    hours_since_arrest: Optional[int] = Field(default=None, ge=0, le=10000)
    overstay_warning: bool = False
    approaching_48h_warning: bool = False


class CaseHandoffPayload(BaseModel):
    """Minimized inter-agency case packet conforming to kmp_case_handoff_v1/v2."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0", "2.0"] = "1.0"
    correlation: CorrelationKeys
    stage: Literal[
        "STATION_REGISTERED",
        "SYNCED_TO_CRMS",
        "HANDED_TO_CID",
        "SUBMITTED_TO_ODPP_FOR_SANCTION",
    ]
    offence_category: str = Field(..., min_length=2, max_length=120)
    custody_flag: CustodyFlag = Field(default_factory=CustodyFlag)
    exhibit_count: int = Field(default=0, ge=0, le=1000)
    eru_999_ref: Optional[str] = Field(default=None, max_length=64)
    cctv_clip_ref: Optional[str] = Field(default=None, max_length=80)
    region: Optional[str] = Field(default=None, max_length=40)
    division: Optional[str] = Field(default=None, max_length=80)
    station_name: Optional[str] = Field(default=None, max_length=80)
    dispatched_by_fnum: str = Field(..., min_length=2, max_length=40)
    dispatched_at_eat: str = Field(
        default_factory=lambda: datetime.now(EAT_TZ).isoformat(timespec="seconds")
    )
    checksum_sha256: Optional[str] = Field(default=None, max_length=64)

    @field_validator("offence_category", "dispatched_by_fnum")
    @classmethod
    def uppercase_required_fields(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("region", "division", "station_name", mode="before")
    @classmethod
    def uppercase_location(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip().upper()
        return s or None


class CourtStatusCallbackPayload(BaseModel):
    """Inbound read-only status update from ODPP PROCAMIS / Judiciary ECCMIS via UGHub."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0", "2.0"] = "1.0"
    source_system: Literal["ODPP_PROCAMIS", "JUDICIARY_ECCMIS", "UPF_CRMS"]
    correlation: CorrelationKeys
    new_stage: Literal[
        "SYNCED_TO_CRMS",
        "HANDED_TO_CID",
        "SUBMITTED_TO_ODPP_FOR_SANCTION",
        "RETURNED_BY_ODPP",
        "FILED_IN_ECCMIS",
        "COURT_HEARING_SCHEDULED",
        "DISPOSED",
    ]
    odpp_decision: Optional[Literal["SANCTIONED", "DECLINED", "RETURNED_FOR_INQUIRY", "UNDER_REVIEW"]] = None
    odpp_sanctioned_at: Optional[datetime] = None
    court_name: Optional[str] = Field(default=None, max_length=120)
    next_hearing_date: Optional[datetime] = None
    custody_outcome: Optional[
        Literal["REMANDED", "BAILED", "DISCHARGED", "CONVICTED", "ACQUITTED", "RELEASED_ON_BOND"]
    ] = None
    exhibit_disposal_order: Optional[str] = Field(default=None, max_length=160)
    disposal_order_type: Optional[
        Literal["RETURN_TO_OWNER", "FORFEIT_TO_STATE", "DESTROY", "AUCTION", "RETAIN_PENDING_APPEAL"]
    ] = None
    disposal_order_ref: Optional[str] = Field(default=None, max_length=100)
    disposal_order_date: Optional[datetime] = None
    feedback_note: Optional[str] = Field(default=None, max_length=500)
    event_timestamp_eat: str
    checksum_sha256: Optional[str] = Field(default=None, max_length=64)


class CidStatusCallbackPayload(BaseModel):
    """Inbound read-only investigation milestone update from UPF CID / CRMS."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0", "2.0"] = "2.0"
    source_system: Literal["UPF_CRMS", "UPF_CID"] = "UPF_CID"
    correlation: CorrelationKeys
    cid_status: Literal[
        "TAKEN_OVER",
        "IO_ASSIGNED",
        "UNDER_INQUIRY",
        "FORWARDED_TO_ODPP",
        "RETURNED_FOR_INQUIRY",
        "PUT_AWAY",
        "CLOSED",
    ]
    assigned_io_ref: Optional[str] = Field(default=None, max_length=120)
    new_stage: Optional[
        Literal["SYNCED_TO_CRMS", "HANDED_TO_CID", "SUBMITTED_TO_ODPP_FOR_SANCTION", "RETURNED_BY_ODPP", "DISPOSED"]
    ] = None
    note: Optional[str] = Field(default=None, max_length=500)
    event_timestamp_eat: str
    checksum_sha256: Optional[str] = Field(default=None, max_length=64)


class PrisonStatusCallbackPayload(BaseModel):
    """Inbound read-only remand, production warrant & release update from Uganda Prisons Service (UPS)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0", "2.0"] = "2.0"
    source_system: Literal["PRISONS_UPS"] = "PRISONS_UPS"
    correlation: CorrelationKeys
    prison_facility: str = Field(..., min_length=2, max_length=120)
    prison_remand_no: Optional[str] = Field(default=None, max_length=80)
    prison_custody_status: Literal[
        "REMANDED",
        "TRANSFERRED",
        "RELEASED_BAIL",
        "SERVING_SENTENCE",
        "DISCHARGED",
        "ESCAPED_ALERT",
    ]
    remand_expiry_date: Optional[datetime] = None
    next_production_date: Optional[datetime] = None
    note: Optional[str] = Field(default=None, max_length=500)
    event_timestamp_eat: str
    checksum_sha256: Optional[str] = Field(default=None, max_length=64)


class ExhibitDisposalConfirmPayload(BaseModel):
    """Physical execution confirmation for a Court Exhibit Disposal Order."""

    model_config = ConfigDict(extra="forbid")

    execution_action: Literal[
        "RETURNED TO OWNER",
        "FORFEITED TO STATE",
        "DESTROYED",
        "AUCTIONED",
        "RETAINED PENDING APPEAL",
    ]
    disposal_proof_ref: str = Field(..., min_length=3, max_length=160)
    exhibit_ids: Optional[List[int]] = None
    remarks: Optional[str] = Field(default=None, max_length=400)


class InteropDispatchResponse(BaseModel):
    status: str
    mode: str
    target_system: str
    idempotency_key: str
    case_link_id: Optional[int] = None
    crime_report_id: Optional[int] = None
    kmp_sd_ref: str
    origin_ref: Optional[str] = None
    current_ref: Optional[str] = None
    ref_type: Optional[str] = None
    station_code: str
    current_stage: str
    delivery_channel: str
    payload_sha256: str
    external_reference: Optional[str] = None
    fallback_recommended: bool = False
    message: str


# ====================================================================
# 3. INTEGRITY, OPSEC & CORRELATION HELPERS
# ====================================================================
def compute_payload_checksum(payload_dict: Dict[str, Any]) -> str:
    """Computes deterministic SHA-256 hash excluding `checksum_sha256`."""
    cleaned = {k: v for k, v in payload_dict.items() if k != "checksum_sha256"}
    canonical = json.dumps(cleaned, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _assert_no_prohibited_fields(data: Any, path: str = "") -> None:
    """Enforces Cap 97 minimization guard against accidental PII/HR leaks."""
    if isinstance(data, dict):
        for k, v in data.items():
            if str(k).strip().lower() in PROHIBITED_METADATA_KEYS:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"OPSEC/Cap 97 guard blocked prohibited field `{path}{k}` from inter-agency payload.",
                )
            _assert_no_prohibited_fields(v, f"{path}{k}.")
    elif isinstance(data, list):
        for item in data:
            _assert_no_prohibited_fields(item, f"{path}[].")


def _apply_custody_flags(flag: CustodyFlag, cfg: Dict[str, Any]) -> CustodyFlag:
    if flag.hours_since_arrest is not None and flag.suspects_in_custody > 0:
        flag.approaching_48h_warning = flag.hours_since_arrest >= cfg["custody_warn_hours"]
        flag.overstay_warning = flag.hours_since_arrest >= cfg["custody_limit_hours"]
    return flag


def _infer_station_from_code(station_code: Optional[str]) -> Optional[str]:
    code = str(station_code or "").strip().upper()
    if not code:
        return None
    parts = [p for p in re.split(r"[-_]+", code) if p]
    if len(parts) >= 3 and parts[0] == "KMP" and parts[1] in {"N", "S", "E", "NORTH", "SOUTH", "EAST", "HQ"}:
        return " ".join(parts[2:])
    return parts[-1] if parts else code


def _hydrate_payload_hierarchy(db: Session, payload: CaseHandoffPayload) -> None:
    """Hydrates region/division/station_name and deterministic station_code from Crime_Reports when linked."""
    if payload.correlation.crime_report_id:
        report = (
            db.query(models.Crime_Reports)
            .filter(models.Crime_Reports.id == payload.correlation.crime_report_id)
            .first()
        )
        if report:
            if not payload.region and report.region:
                payload.region = str(report.region).strip().upper()
            if not payload.station_name and report.station:
                payload.station_name = str(report.station).strip().upper()
            if not payload.correlation.current_ref and report.sd_ref:
                payload.correlation.current_ref = str(report.sd_ref).strip().upper()
            if not payload.correlation.kmp_sd_ref and report.sd_ref:
                payload.correlation.kmp_sd_ref = str(report.sd_ref).strip().upper()
            if not payload.correlation.origin_ref and report.sd_ref:
                payload.correlation.origin_ref = str(report.sd_ref).strip().upper()

    if not payload.station_name and payload.correlation.station_code:
        payload.station_name = _infer_station_from_code(payload.correlation.station_code)

    if not payload.division and payload.station_name:
        est = (
            db.query(models.Establishments.division)
            .filter(
                or_(
                    func.upper(func.trim(models.Establishments.station)) == payload.station_name,
                    func.upper(func.trim(models.Establishments.sub_station)) == payload.station_name,
                    func.upper(func.trim(models.Establishments.post)) == payload.station_name,
                )
            )
            .first()
        )
        if est and est[0]:
            payload.division = str(est[0]).strip().upper()

    if not payload.correlation.station_code:
        payload.correlation.station_code = build_station_code(
            payload.region or "KMP",
            payload.station_name or "HQ",
        )


def _find_case_link_for_callback(db: Session, corr: CorrelationKeys) -> Optional[InteropCaseLink]:
    """Resolves a case across crime_report_id, external IDs, origin_ref, or escalated current_ref."""
    if corr.crime_report_id:
        link = db.query(InteropCaseLink).filter(InteropCaseLink.crime_report_id == corr.crime_report_id).first()
        if link:
            return link

    for col_name, val in (
        ("eccmis_file_no", corr.eccmis_file_no),
        ("procamis_case_id", corr.procamis_case_id),
        ("cid_crb_no", corr.cid_crb_no),
        ("crms_ref", corr.crms_ref),
    ):
        if val:
            link = db.query(InteropCaseLink).filter(func.upper(getattr(InteropCaseLink, col_name)) == val).first()
            if link:
                return link

    ref_pool = set()
    for r in (corr.kmp_sd_ref, corr.origin_ref, corr.current_ref, corr.cid_crb_no):
        ref_pool.update(_ref_variants(r))

    if ref_pool:
        q = db.query(InteropCaseLink).filter(
            or_(
                func.upper(InteropCaseLink.kmp_sd_ref).in_(list(ref_pool)),
                func.upper(InteropCaseLink.origin_ref).in_(list(ref_pool)),
                func.upper(InteropCaseLink.current_ref).in_(list(ref_pool)),
                func.upper(InteropCaseLink.cid_crb_no).in_(list(ref_pool)),
            )
        )
        if corr.station_code:
            scoped = q.filter(func.upper(InteropCaseLink.station_code) == corr.station_code).first()
            if scoped:
                return scoped
        return q.first()

    return None


def _find_matching_exhibits(
    db: Session,
    link: InteropCaseLink,
    exhibit_ids: Optional[List[int]] = None,
) -> List[models.Impounded_Exhibits]:
    """Matches Impounded_Exhibits rows across original SD and escalated CRB/GEF/DEF/CRR/TAR references."""
    ExhibitModel = models.Impounded_Exhibits
    ref_pool = set()
    for r in (link.current_ref, link.origin_ref, link.kmp_sd_ref, link.cid_crb_no):
        ref_pool.update(_ref_variants(r))
    if not ref_pool:
        return []

    q = db.query(ExhibitModel).filter(func.upper(func.trim(ExhibitModel.case_no)).in_(list(ref_pool)))
    if link.station_name:
        stn_variants = _expand_unit_variants({link.station_name})
        if stn_variants:
            q = q.filter(func.upper(func.trim(ExhibitModel.station)).in_(list(stn_variants)))
    if exhibit_ids:
        q = q.filter(ExhibitModel.id.in_(exhibit_ids))
    return q.order_by(ExhibitModel.id.asc()).all()


def _serialize_case_link(
    link: InteropCaseLink,
    recent_txs: Optional[List[InteropTransactionLog]] = None,
    exhibits: Optional[List[models.Impounded_Exhibits]] = None,
    access: Optional[InteropAccess] = None,
    effective_scope: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "case_link_id": link.id,
        "crime_report_id": link.crime_report_id,
        "hierarchy": {
            "region": link.region,
            "division": link.division,
            "station_name": link.station_name,
            "station_code": link.station_code,
        },
        "correlation": {
            "kmp_sd_ref": link.kmp_sd_ref,
            "origin_ref": link.origin_ref or link.kmp_sd_ref,
            "current_ref": link.current_ref or link.kmp_sd_ref,
            "ref_type": link.ref_type or detect_ref_type(link.current_ref or link.kmp_sd_ref),
            "ref_history": link.ref_history or [],
            "station_code": link.station_code,
            "crms_ref": link.crms_ref,
            "cid_crb_no": link.cid_crb_no,
            "procamis_case_id": link.procamis_case_id,
            "eccmis_file_no": link.eccmis_file_no,
        },
        "offence_category": link.offence_category,
        "current_stage": link.current_stage,
        "delivery_channel": link.delivery_channel,
        "custody_flag": {
            "suspects_in_custody": link.suspects_in_custody,
            "hours_since_arrest": link.hours_since_arrest,
            "overstay_warning": link.overstay_warning,
        },
        "cid_status": {
            "status": link.cid_status,
            "assigned_io_ref": link.assigned_io_ref,
            "last_action_at": link.cid_last_action_at.isoformat() if link.cid_last_action_at else None,
        },
        "odpp_status": {
            "decision": link.odpp_decision,
            "sanctioned_at": link.odpp_sanctioned_at.isoformat() if link.odpp_sanctioned_at else None,
            "feedback_note": link.odpp_feedback_note,
        },
        "court_status": {
            "court_name": link.court_name,
            "next_hearing_date": link.next_hearing_date.isoformat() if link.next_hearing_date else None,
            "custody_outcome": link.custody_outcome,
            "exhibit_disposal_order": link.exhibit_disposal_order,
            "odpp_feedback_note": link.odpp_feedback_note,
        },
        "prison_status": {
            "prison_facility": link.prison_facility,
            "prison_remand_no": link.prison_remand_no,
            "custody_status": link.prison_custody_status,
            "remand_expiry_date": link.remand_expiry_date.isoformat() if link.remand_expiry_date else None,
            "next_production_date": link.next_production_date.isoformat() if link.next_production_date else None,
        },
        "exhibit_disposal": {
            "exhibit_count": link.exhibit_count,
            "status": link.exhibit_disposal_status or "NONE",
            "order_type": link.disposal_order_type,
            "order_ref": link.disposal_order_ref,
            "order_date": link.disposal_order_date.isoformat() if link.disposal_order_date else None,
            "order_text": link.exhibit_disposal_order,
            "proof_ref": link.disposal_proof_ref,
            "executed_by": link.disposal_executed_by,
            "executed_at": link.disposal_executed_at.isoformat() if link.disposal_executed_at else None,
        },
        "updated_at": link.updated_at.isoformat() if link.updated_at else None,
    }

    if exhibits is not None:
        out["linked_exhibits"] = [
            {
                "id": ex.id,
                "category": ex.category,
                "reg_no": ex.reg_no,
                "type_make": ex.type_make,
                "colour": ex.colour,
                "case_no": ex.case_no,
                "status": ex.status,
                "unit_responsible": ex.unit_responsible,
                "date_impounded": ex.date_impounded,
                "date_cleared": ex.date_cleared,
                "comment": ex.comment,
            }
            for ex in exhibits
        ]

    if recent_txs is not None:
        out["recent_transactions"] = [
            {
                "id": t.id,
                "direction": t.direction,
                "source_system": t.source_system,
                "target_system": t.target_system,
                "status": t.status,
                "external_reference": t.external_reference,
                "payload_sha256": t.payload_sha256,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in recent_txs
        ]

    if access is not None:
        out["caller_access"] = {
            "tier": access.tier,
            "scope": effective_scope or access.scope,
            "can_dispatch": access.can_dispatch,
            "can_execute_disposal": access.can_execute_disposal,
            "portfolio_filter": access.portfolio_filter,
            "via_escalation": access.via_escalation,
        }

    return out


async def verify_inbound_callback_signature(
    request: Request,
    x_ughub_signature: Optional[str] = Header(default=None, alias="X-UGHub-Signature"),
    x_client_cert_dn: Optional[str] = Header(default=None, alias="X-Client-Cert-DN"),
) -> bytes:
    """
    Verifies inbound callbacks from NITA-U UGHub / UPF internal ESB via:
      - HMAC-SHA256 signature (`X-UGHub-Signature: sha256=<hex>`)
      - Optional reverse-proxy mTLS client certificate assertion (`X-Client-Cert-DN`)
    """
    cfg = _get_config()
    raw_body = await request.body()

    secret = cfg["webhook_hmac_secret"]
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Inbound callback secret (`INTEROP_WEBHOOK_HMAC_SECRET`) is not configured.",
        )

    if cfg["mtls_required"] and not x_client_cert_dn:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="mTLS client certificate DN header (`X-Client-Cert-DN`) is required.",
        )

    if not x_ughub_signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing `X-UGHub-Signature` HMAC header.",
        )

    provided_hex = x_ughub_signature.removeprefix("sha256=").strip().lower()
    expected_hex = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided_hex, expected_hex):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid HMAC signature on inbound interoperability callback.",
        )

    return raw_body


def _upsert_case_link(db: Session, payload: CaseHandoffPayload, checksum: str) -> InteropCaseLink:
    link = _find_case_link_for_callback(db, payload.correlation)

    origin_ref = payload.correlation.origin_ref or payload.correlation.kmp_sd_ref or ""
    current_ref = payload.correlation.current_ref or origin_ref
    ref_type = payload.correlation.ref_type or detect_ref_type(current_ref)
    station_code = payload.correlation.station_code or build_station_code(
        payload.region or "KMP",
        payload.station_name or "HQ",
    )

    if not link:
        link = InteropCaseLink(
            crime_report_id=payload.correlation.crime_report_id,
            kmp_sd_ref=origin_ref,
            origin_ref=origin_ref,
            current_ref=current_ref,
            ref_type=ref_type,
            ref_history=[],
            station_code=station_code,
            region=payload.region,
            division=payload.division,
            station_name=payload.station_name,
            offence_category=payload.offence_category,
            current_stage=payload.stage,
            created_by_fnum=payload.dispatched_by_fnum,
        )
        db.add(link)
        db.flush()
    else:
        if payload.correlation.crime_report_id and not link.crime_report_id:
            link.crime_report_id = payload.correlation.crime_report_id
        if payload.region and not link.region:
            link.region = payload.region
        if payload.division and not link.division:
            link.division = payload.division
        if payload.station_name and not link.station_name:
            link.station_name = payload.station_name
        if not link.origin_ref:
            link.origin_ref = link.kmp_sd_ref or origin_ref

        # Track reference progression if current_ref advanced (e.g., SD -> CRB/GEF/DEF/CRR/TAR)
        if current_ref and link.current_ref and current_ref != link.current_ref:
            history = list(link.ref_history or [])
            history.append({
                "from": link.current_ref,
                "to": current_ref,
                "ref_type": ref_type,
                "reason": f"UPDATED_DURING_{payload.stage}",
                "actor_fnum": payload.dispatched_by_fnum,
                "upgraded_at": datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT"),
            })
            link.ref_history = history
            flag_modified(link, "ref_history")
            link.current_ref = current_ref
            link.ref_type = ref_type
        elif not link.current_ref:
            link.current_ref = current_ref
            link.ref_type = ref_type

    # Preserve non-null correlation IDs
    if payload.correlation.crms_ref:
        link.crms_ref = payload.correlation.crms_ref
    if payload.correlation.cid_crb_no:
        link.cid_crb_no = payload.correlation.cid_crb_no
    elif ref_type == "CRB" and not link.cid_crb_no:
        link.cid_crb_no = current_ref
    if payload.correlation.procamis_case_id:
        link.procamis_case_id = payload.correlation.procamis_case_id
    if payload.correlation.eccmis_file_no:
        link.eccmis_file_no = payload.correlation.eccmis_file_no

    link.offence_category = payload.offence_category
    link.current_stage = payload.stage
    link.suspects_in_custody = payload.custody_flag.suspects_in_custody
    link.hours_since_arrest = payload.custody_flag.hours_since_arrest
    link.overstay_warning = payload.custody_flag.overstay_warning
    link.exhibit_count = payload.exhibit_count
    if payload.eru_999_ref:
        link.eru_999_ref = payload.eru_999_ref
    if payload.cctv_clip_ref:
        link.cctv_clip_ref = payload.cctv_clip_ref
    link.last_payload_sha256 = checksum
    db.flush()
    return link


async def _dispatch_to_gateway(
    *,
    db: Session,
    logs_db: Session,
    current_user,
    payload: CaseHandoffPayload,
    target_system: str,
    gateway_url: str,
    gateway_enabled: bool,
    endpoint_path: str,
    idempotency_key: str,
    delivery_channel: str,
) -> InteropDispatchResponse:
    cfg = _get_config()

    # 1. Idempotency check
    existing_tx = (
        db.query(InteropTransactionLog)
        .filter(InteropTransactionLog.idempotency_key == idempotency_key)
        .first()
    )
    if existing_tx:
        link = db.query(InteropCaseLink).filter(InteropCaseLink.id == existing_tx.case_link_id).first()
        return InteropDispatchResponse(
            status=existing_tx.status,
            mode="IDEMPOTENT_REPLAY",
            target_system=existing_tx.target_system,
            idempotency_key=idempotency_key,
            case_link_id=link.id if link else None,
            crime_report_id=link.crime_report_id if link else payload.correlation.crime_report_id,
            kmp_sd_ref=link.kmp_sd_ref if link else (payload.correlation.kmp_sd_ref or ""),
            origin_ref=link.origin_ref if link else payload.correlation.origin_ref,
            current_ref=link.current_ref if link else payload.correlation.current_ref,
            ref_type=link.ref_type if link else payload.correlation.ref_type,
            station_code=link.station_code if link else (payload.correlation.station_code or ""),
            current_stage=link.current_stage if link else payload.stage,
            delivery_channel=link.delivery_channel if link else delivery_channel,
            payload_sha256=existing_tx.payload_sha256,
            external_reference=existing_tx.external_reference,
            fallback_recommended=existing_tx.status == "FALLBACK_EXPORT",
            message="Duplicate submission ignored safely; returning prior transaction result.",
        )

    # 2. Enforce OPSEC & custody calculations + canonical checksum
    payload.custody_flag = _apply_custody_flags(payload.custody_flag, cfg)
    raw_dict = payload.model_dump(mode="json")
    _assert_no_prohibited_fields(raw_dict)
    checksum = compute_payload_checksum(raw_dict)
    payload.checksum_sha256 = checksum
    raw_dict["checksum_sha256"] = checksum

    link = _upsert_case_link(db, payload, checksum)

    tx_status = "QUEUED_STUB"
    mode = "SAFE_STUB"
    http_code: Optional[int] = None
    ext_ref: Optional[str] = None
    err_detail: Optional[str] = None
    fallback_recommended = False
    message = (
        f"Recorded locally in safe stub mode (`{target_system}` gateway disabled pending MOU/VPN provisioning)."
    )

    # 3. Live transmission only when BOTH global INTEROP_ENABLED and gateway flag are true
    if cfg["interop_enabled"] and gateway_enabled and gateway_url:
        mode = "LIVE_TRANSMISSION"
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key,
            "X-KMP-Payload-SHA256": checksum,
        }
        if cfg["ughub_api_token"]:
            headers["Authorization"] = f"Bearer {cfg['ughub_api_token']}"

        cert = None
        if cfg["client_cert_path"] and cfg["client_key_path"]:
            cert = (cfg["client_cert_path"], cfg["client_key_path"])
        verify: Any = cfg["ca_bundle_path"] if cfg["ca_bundle_path"] else True

        try:
            async with httpx.AsyncClient(
                timeout=cfg["http_timeout_sec"],
                cert=cert,
                verify=verify,
            ) as client:
                resp = await client.post(gateway_url, json=raw_dict, headers=headers)
            http_code = resp.status_code
            if 200 <= resp.status_code < 300:
                body = resp.json() if resp.content else {}
                ext_ref = body.get("external_reference") or body.get("case_id") or body.get("crms_ref")
                tx_status = "SENT"
                link.delivery_channel = delivery_channel
                message = f"Dispatched successfully to {target_system} ({delivery_channel})."
            else:
                tx_status = "FALLBACK_EXPORT" if cfg["fallback_export_enabled"] else "ERROR"
                fallback_recommended = cfg["fallback_export_enabled"]
                err_detail = resp.text[:500]
                link.delivery_channel = "FALLBACK_AES256_DOSSIER" if fallback_recommended else delivery_channel
                message = f"{target_system} returned HTTP {resp.status_code}; use AES-256 encrypted dossier fallback."
        except Exception as exc:
            tx_status = "FALLBACK_EXPORT" if cfg["fallback_export_enabled"] else "ERROR"
            fallback_recommended = cfg["fallback_export_enabled"]
            err_detail = str(exc)[:500]
            link.delivery_channel = "FALLBACK_AES256_DOSSIER" if fallback_recommended else delivery_channel
            message = f"{target_system} unreachable ({type(exc).__name__}); queued for AES-256 encrypted dossier fallback."
    else:
        link.delivery_channel = "PENDING"

    tx_log = InteropTransactionLog(
        case_link_id=link.id,
        direction="OUTBOUND",
        source_system="KMP-CSDMS",
        target_system=target_system,
        endpoint_path=endpoint_path,
        idempotency_key=idempotency_key,
        payload_sha256=checksum,
        payload_metadata=raw_dict,
        status=tx_status,
        http_status_code=http_code,
        external_reference=ext_ref,
        error_detail=err_detail,
        actor_fnum=str(getattr(current_user, "fnum", payload.dispatched_by_fnum)).upper(),
    )
    db.add(tx_log)
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=getattr(current_user, "fnum", "SYSTEM"),
        action_type="INTEROP_DISPATCH",
        module="INTEROP_GATEWAY",
        target_id=link.current_ref or link.kmp_sd_ref,
        changes_summary=(
            f"Target={target_system} | Mode={mode} | Status={tx_status} | "
            f"Ref={link.current_ref or link.kmp_sd_ref} ({link.ref_type}) | "
            f"Station={link.station_code} | SHA256={checksum[:12]}..."
        ),
    )

    return InteropDispatchResponse(
        status=tx_status,
        mode=mode,
        target_system=target_system,
        idempotency_key=idempotency_key,
        case_link_id=link.id,
        crime_report_id=link.crime_report_id,
        kmp_sd_ref=link.kmp_sd_ref,
        origin_ref=link.origin_ref,
        current_ref=link.current_ref,
        ref_type=link.ref_type,
        station_code=link.station_code,
        current_stage=link.current_stage,
        delivery_channel=link.delivery_channel,
        payload_sha256=checksum,
        external_reference=ext_ref,
        fallback_recommended=fallback_recommended,
        message=message,
    )


def _enforce_dispatch_access(db: Session, current_user, payload: CaseHandoffPayload) -> InteropAccess:
    if _INTEROP_UNIVERSAL_KILL_ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="INTEROP UNIVERSAL KILL ACTIVE: All inter-agency dispatches are temporarily suspended by High Command.",
        )
    access = resolve_interop_access(current_user)
    if not access.can_dispatch:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Clearance Denied: Your {access.tier} tier has read-only Interoperability oversight and cannot dispatch cases.",
        )
    _hydrate_payload_hierarchy(db, payload)
    _assert_effective_case_scope(
        db,
        current_user,
        access,
        payload.region,
        payload.division,
        payload.station_name,
    )
    return access


# ====================================================================
# 4. HEALTH & CALLER CLEARANCE PROBES
# ====================================================================
@router.get("/health")
async def interop_health():
    """Readiness probe reporting enabled gateways without exposing secrets."""
    cfg = _get_config()
    return {
        "service": "kmp_csdms_interop_gateway",
        "schema_version": "2.0",
        "interop_enabled": cfg["interop_enabled"] and not _INTEROP_UNIVERSAL_KILL_ACTIVE,
        "universal_kill_active": _INTEROP_UNIVERSAL_KILL_ACTIVE,
        "gateways": {
            "upf_crms": {"enabled": cfg["crms_enabled"], "configured": bool(cfg["crms_base_url"])},
            "cid_queue": {"enabled": cfg["cid_enabled"], "mode": "INTERNAL_UPF"},
            "ughub_odpp_procamis": {"enabled": cfg["ughub_enabled"], "configured": bool(cfg["ughub_base_url"])},
            "judiciary_eccmis_callbacks": {"enabled": bool(cfg["webhook_hmac_secret"])},
            "prisons_ups_callbacks": {"enabled": bool(cfg["webhook_hmac_secret"])},
            "fallback_aes256_export": {"enabled": cfg["fallback_export_enabled"]},
        },
        "mtls_required_for_callbacks": cfg["mtls_required"],
        "checked_at_eat": datetime.now(EAT_TZ).isoformat(timespec="seconds"),
    }


@router.get("/my-access")
def get_my_interop_access(current_user=Depends(get_current_user)):
    """Returns the authenticated officer's resolved Interop clearance (or HTTP 403 if unauthorized)."""
    access = resolve_interop_access(current_user)
    effective_scope = _resolve_effective_interop_scope(current_user, access)
    is_global = effective_scope == "GLOBAL"
    user_reg = _normalize_interop_region(getattr(current_user, "region", ""))
    return {
        "allowed": True,
        "tier": access.tier,
        "scope": effective_scope,
        "is_global": is_global,
        "user_region": user_reg or None,
        "can_dispatch": access.can_dispatch,
        "can_execute_disposal": access.can_execute_disposal,
        "portfolio_filter": access.portfolio_filter,
        "via_escalation": access.via_escalation,
        "region": getattr(current_user, "region", None),
        "division": getattr(current_user, "division", None),
        "station": getattr(current_user, "station", None),
    }


@router.get("/kill-switch/status")
def get_interop_kill_status(current_user=Depends(get_current_user)):
    if not _can_toggle_interop_kill(current_user):
        raise HTTPException(status_code=403, detail="Insufficient clearance to view Interop Kill Switch.")
    return {
        "interop_kill_active": _INTEROP_UNIVERSAL_KILL_ACTIVE,
        "checked_at_eat": datetime.now(EAT_TZ).isoformat(timespec="seconds"),
    }


@router.post("/kill-switch/toggle")
def toggle_interop_kill_switch(
    logs_db: Session = Depends(get_logs_db),
    current_user=Depends(get_current_user),
):
    global _INTEROP_UNIVERSAL_KILL_ACTIVE
    if not _can_toggle_interop_kill(current_user):
        raise HTTPException(
            status_code=403,
            detail="SECURITY RESTRICTION: Only Super Admin, KMP Commander, or KMP CID can toggle the Universal Interop Kill Switch.",
        )

    _INTEROP_UNIVERSAL_KILL_ACTIVE = not _INTEROP_UNIVERSAL_KILL_ACTIVE
    state_label = "KILLED" if _INTEROP_UNIVERSAL_KILL_ACTIVE else "RESTORED"

    record_neon_activity(
        logs_db=logs_db,
        fnum=getattr(current_user, "fnum", "UNKNOWN"),
        action_type="INTEROP_KILL_SWITCH",
        module="INTEROP_GATEWAY",
        target_id="UNIVERSAL",
        changes_summary=f"Universal Interop Kill Switch set to {state_label} by {_officer_signature(current_user)}",
    )

    return {
        "interop_kill_active": _INTEROP_UNIVERSAL_KILL_ACTIVE,
        "message": (
            "🛑 Interoperability KILLED globally across all external gateways."
            if _INTEROP_UNIVERSAL_KILL_ACTIVE
            else "✅ Interoperability global kill lifted."
        ),
    }


# ====================================================================
# 5. OUTBOUND DISPATCH ENDPOINTS (CRMS / CID / ODPP)
# ====================================================================
@router.post("/crms/sync", response_model=InteropDispatchResponse)
async def sync_case_to_crms(
    payload: CaseHandoffPayload,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user=Depends(get_current_user),
):
    """Synchronizes station-level case reference & offence category upward into UPF CRMS."""
    _enforce_dispatch_access(db, current_user, payload)
    cfg = _get_config()
    active_ref = payload.correlation.current_ref or payload.correlation.kmp_sd_ref or ""
    idem = idempotency_key or f"CRMS-{payload.correlation.station_code}-{active_ref}-{payload.stage}"
    target_url = f"{cfg['crms_base_url']}/cases/sync" if cfg["crms_base_url"] else ""
    return await _dispatch_to_gateway(
        db=db,
        logs_db=logs_db,
        current_user=current_user,
        payload=payload,
        target_system="UPF_CRMS",
        gateway_url=target_url,
        gateway_enabled=cfg["crms_enabled"],
        endpoint_path="/api/v1/interop/crms/sync",
        idempotency_key=idem,
        delivery_channel="INTERNAL_API",
    )


@router.post("/cid/handoff", response_model=InteropDispatchResponse)
async def handoff_case_to_cid(
    payload: CaseHandoffPayload,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user=Depends(get_current_user),
):
    """Hands off station case metadata, exhibit count, and 48-hour custody alert flags to CID."""
    _enforce_dispatch_access(db, current_user, payload)
    cfg = _get_config()
    active_ref = payload.correlation.current_ref or payload.correlation.kmp_sd_ref or ""
    idem = idempotency_key or f"CID-{payload.correlation.station_code}-{active_ref}-{uuid.uuid4().hex[:8]}"
    target_url = f"{cfg['crms_base_url']}/cid/handoff" if cfg["crms_base_url"] else ""
    return await _dispatch_to_gateway(
        db=db,
        logs_db=logs_db,
        current_user=current_user,
        payload=payload,
        target_system="CID",
        gateway_url=target_url,
        gateway_enabled=cfg["cid_enabled"],
        endpoint_path="/api/v1/interop/cid/handoff",
        idempotency_key=idem,
        delivery_channel="INTERNAL_API",
    )


@router.post("/odpp/submit-sanction", response_model=InteropDispatchResponse)
async def submit_case_to_odpp_procamis(
    payload: CaseHandoffPayload,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user=Depends(get_current_user),
):
    """
    Submits a sanitized case handoff packet to ODPP PROCAMIS via NITA-U UGHub VPN/mTLS.
    Requires a CID CRB number (or an escalated TAR traffic prosecution reference).
    """
    _enforce_dispatch_access(db, current_user, payload)
    active_ref = payload.correlation.current_ref or payload.correlation.kmp_sd_ref or ""
    ref_type = payload.correlation.ref_type or detect_ref_type(active_ref)

    if not payload.correlation.cid_crb_no and ref_type not in PROSECUTABLE_ODPP_REF_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CID CRB number (`correlation.cid_crb_no`) or escalated CRB/TAR reference is required before submitting to ODPP PROCAMIS.",
        )

    prosecution_ref = payload.correlation.cid_crb_no or active_ref
    cfg = _get_config()
    idem = idempotency_key or f"ODPP-{prosecution_ref}-{payload.stage}"
    target_url = f"{cfg['ughub_base_url']}/odpp/procamis/v1/sanction-requests" if cfg["ughub_base_url"] else ""
    return await _dispatch_to_gateway(
        db=db,
        logs_db=logs_db,
        current_user=current_user,
        payload=payload,
        target_system="ODPP_PROCAMIS",
        gateway_url=target_url,
        gateway_enabled=cfg["ughub_enabled"],
        endpoint_path="/api/v1/interop/odpp/submit-sanction",
        idempotency_key=idem,
        delivery_channel="UGHUB_VPN",
    )


# ====================================================================
# 6. SIGNED INBOUND CALLBACKS (ODPP/ECCMIS, CID/CRMS, PRISONS/UPS)
# ====================================================================
@router.post("/callbacks/court-status")
async def receive_court_or_odpp_callback(
    request: Request,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    raw_body: bytes = Depends(verify_inbound_callback_signature),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
):
    """
    Inbound read-only status callback from ODPP PROCAMIS or Judiciary ECCMIS via NITA-U UGHub.
    Updates court file number, ODPP sanction decision, hearing date, custody outcome,
    and flags matching Impounded Exhibits when a Court Exhibit Disposal Order arrives.
    """
    try:
        data = json.loads(raw_body.decode("utf-8"))
        cb = CourtStatusCallbackPayload.model_validate(data)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid callback payload: {str(exc)}",
        )

    _assert_no_prohibited_fields(data)
    checksum = compute_payload_checksum(data)
    if cb.checksum_sha256 and not hmac.compare_digest(cb.checksum_sha256.lower(), checksum):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payload SHA-256 checksum mismatch.")

    idem = idempotency_key or f"CB-{cb.source_system}-{checksum[:24]}"
    if db.query(InteropTransactionLog).filter(InteropTransactionLog.idempotency_key == idem).first():
        return {"status": "ACKNOWLEDGED_DUPLICATE", "idempotency_key": idem}

    link = _find_case_link_for_callback(db, cb.correlation)
    if not link:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown case correlation {cb.correlation.current_ref or cb.correlation.kmp_sd_ref}.",
        )

    if cb.correlation.crms_ref:
        link.crms_ref = cb.correlation.crms_ref
    if cb.correlation.cid_crb_no:
        link.cid_crb_no = cb.correlation.cid_crb_no
    if cb.correlation.procamis_case_id:
        link.procamis_case_id = cb.correlation.procamis_case_id
    if cb.correlation.eccmis_file_no:
        link.eccmis_file_no = cb.correlation.eccmis_file_no

    link.current_stage = cb.new_stage
    if cb.odpp_decision:
        link.odpp_decision = cb.odpp_decision
    if cb.odpp_sanctioned_at:
        link.odpp_sanctioned_at = _to_naive_eat(cb.odpp_sanctioned_at)
    if cb.court_name:
        link.court_name = cb.court_name
    if cb.next_hearing_date:
        link.next_hearing_date = _to_naive_eat(cb.next_hearing_date)
    if cb.custody_outcome:
        link.custody_outcome = cb.custody_outcome
    if cb.feedback_note:
        link.odpp_feedback_note = cb.feedback_note

    # Closed-loop Court Exhibit Disposal Order intake (flags exhibits; never auto-deletes)
    exhibits_flagged = 0
    has_disposal_order = bool(cb.exhibit_disposal_order or cb.disposal_order_type or cb.disposal_order_ref)
    if has_disposal_order:
        if cb.exhibit_disposal_order:
            link.exhibit_disposal_order = cb.exhibit_disposal_order
        if cb.disposal_order_type:
            link.disposal_order_type = cb.disposal_order_type
        if cb.disposal_order_ref:
            link.disposal_order_ref = cb.disposal_order_ref
        if cb.disposal_order_date:
            link.disposal_order_date = _to_naive_eat(cb.disposal_order_date)
        if link.exhibit_disposal_status != "EXECUTED":
            link.exhibit_disposal_status = "ORDER_RECEIVED"

        order_summary = cb.disposal_order_type or cb.exhibit_disposal_order or "COURT ORDER"
        order_ref_txt = cb.disposal_order_ref or link.eccmis_file_no or "ECCMIS"
        flag_note = f"[COURT DISPOSAL ORDER PENDING EXECUTION: {order_summary} | Ref: {order_ref_txt}]"
        for ex in _find_matching_exhibits(db, link):
            cur_status = str(ex.status or "").strip().upper()
            if cur_status not in {"RETURNED TO OWNER", "FORFEITED TO STATE", "DESTROYED", "AUCTIONED", "CLEARED"}:
                ex.status = "DISPOSAL ORDER PENDING"
            prev_comment = str(ex.comment or "").strip()
            if flag_note not in prev_comment:
                ex.comment = f"{prev_comment} {flag_note}".strip() if prev_comment and prev_comment != "NIL" else flag_note
            exhibits_flagged += 1

    link.last_payload_sha256 = checksum

    db.add(
        InteropTransactionLog(
            case_link_id=link.id,
            direction="INBOUND",
            source_system=cb.source_system,
            target_system="KMP-CSDMS",
            endpoint_path="/api/v1/interop/callbacks/court-status",
            idempotency_key=idem,
            payload_sha256=checksum,
            payload_metadata=data,
            status="ACKNOWLEDGED",
            http_status_code=200,
            external_reference=cb.correlation.eccmis_file_no or cb.correlation.procamis_case_id,
            actor_fnum=f"SYSTEM:{cb.source_system}",
        )
    )
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=f"SYSTEM:{cb.source_system}",
        action_type="INTEROP_CALLBACK",
        module="INTEROP_GATEWAY",
        target_id=link.current_ref or link.kmp_sd_ref,
        changes_summary=(
            f"Source={cb.source_system} | Stage={cb.new_stage} | ECCMIS={link.eccmis_file_no or 'N/A'} | "
            f"Custody={cb.custody_outcome or 'UNCHANGED'} | ExhibitsFlagged={exhibits_flagged}"
        ),
    )

    return {
        "status": "ACKNOWLEDGED",
        "case_link_id": link.id,
        "kmp_sd_ref": link.kmp_sd_ref,
        "current_ref": link.current_ref,
        "station_code": link.station_code,
        "new_stage": link.current_stage,
        "exhibits_flagged": exhibits_flagged,
        "idempotency_key": idem,
    }


@router.post("/callbacks/cid-status")
async def receive_cid_status_callback(
    request: Request,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    raw_body: bytes = Depends(verify_inbound_callback_signature),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
):
    """Inbound read-only CID / CRMS investigation milestone callback (IO assignment, CRB issuance, inquiries)."""
    try:
        data = json.loads(raw_body.decode("utf-8"))
        cb = CidStatusCallbackPayload.model_validate(data)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid CID callback payload: {str(exc)}",
        )

    _assert_no_prohibited_fields(data)
    checksum = compute_payload_checksum(data)
    if cb.checksum_sha256 and not hmac.compare_digest(cb.checksum_sha256.lower(), checksum):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payload SHA-256 checksum mismatch.")

    idem = idempotency_key or f"CB-CID-{checksum[:24]}"
    if db.query(InteropTransactionLog).filter(InteropTransactionLog.idempotency_key == idem).first():
        return {"status": "ACKNOWLEDGED_DUPLICATE", "idempotency_key": idem}

    link = _find_case_link_for_callback(db, cb.correlation)
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown case correlation for CID update.")

    if cb.correlation.crms_ref:
        link.crms_ref = cb.correlation.crms_ref
    if cb.correlation.cid_crb_no:
        link.cid_crb_no = cb.correlation.cid_crb_no
    link.cid_status = cb.cid_status
    if cb.assigned_io_ref:
        link.assigned_io_ref = cb.assigned_io_ref.strip().upper()
    link.cid_last_action_at = get_eat_time()
    if cb.new_stage:
        link.current_stage = cb.new_stage
    if cb.note and not link.odpp_feedback_note:
        link.odpp_feedback_note = cb.note
    link.last_payload_sha256 = checksum

    db.add(
        InteropTransactionLog(
            case_link_id=link.id,
            direction="INBOUND",
            source_system=cb.source_system,
            target_system="KMP-CSDMS",
            endpoint_path="/api/v1/interop/callbacks/cid-status",
            idempotency_key=idem,
            payload_sha256=checksum,
            payload_metadata=data,
            status="ACKNOWLEDGED",
            http_status_code=200,
            external_reference=cb.correlation.cid_crb_no or cb.correlation.crms_ref,
            actor_fnum=f"SYSTEM:{cb.source_system}",
        )
    )
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=f"SYSTEM:{cb.source_system}",
        action_type="INTEROP_CALLBACK",
        module="INTEROP_GATEWAY",
        target_id=link.current_ref or link.kmp_sd_ref,
        changes_summary=f"Source={cb.source_system} | CIDStatus={cb.cid_status} | IO={link.assigned_io_ref or 'N/A'}",
    )

    return {
        "status": "ACKNOWLEDGED",
        "case_link_id": link.id,
        "cid_status": link.cid_status,
        "cid_crb_no": link.cid_crb_no,
        "idempotency_key": idem,
    }


@router.post("/callbacks/prison-status")
async def receive_prison_status_callback(
    request: Request,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    raw_body: bytes = Depends(verify_inbound_callback_signature),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
):
    """Inbound read-only Uganda Prisons Service (UPS) remand, transfer, production warrant & release callback."""
    try:
        data = json.loads(raw_body.decode("utf-8"))
        cb = PrisonStatusCallbackPayload.model_validate(data)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid Prison callback payload: {str(exc)}",
        )

    _assert_no_prohibited_fields(data)
    checksum = compute_payload_checksum(data)
    if cb.checksum_sha256 and not hmac.compare_digest(cb.checksum_sha256.lower(), checksum):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payload SHA-256 checksum mismatch.")

    idem = idempotency_key or f"CB-UPS-{checksum[:24]}"
    if db.query(InteropTransactionLog).filter(InteropTransactionLog.idempotency_key == idem).first():
        return {"status": "ACKNOWLEDGED_DUPLICATE", "idempotency_key": idem}

    link = _find_case_link_for_callback(db, cb.correlation)
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown case correlation for Prisons update.")

    link.prison_facility = cb.prison_facility.strip().upper()
    if cb.prison_remand_no:
        link.prison_remand_no = cb.prison_remand_no.strip().upper()
    link.prison_custody_status = cb.prison_custody_status
    if cb.remand_expiry_date:
        link.remand_expiry_date = _to_naive_eat(cb.remand_expiry_date)
    if cb.next_production_date:
        link.next_production_date = _to_naive_eat(cb.next_production_date)
    if cb.prison_custody_status in {"REMANDED", "DISCHARGED"} and not link.custody_outcome:
        link.custody_outcome = cb.prison_custody_status
    link.last_payload_sha256 = checksum

    db.add(
        InteropTransactionLog(
            case_link_id=link.id,
            direction="INBOUND",
            source_system="PRISONS_UPS",
            target_system="KMP-CSDMS",
            endpoint_path="/api/v1/interop/callbacks/prison-status",
            idempotency_key=idem,
            payload_sha256=checksum,
            payload_metadata=data,
            status="ACKNOWLEDGED",
            http_status_code=200,
            external_reference=link.prison_remand_no,
            actor_fnum="SYSTEM:PRISONS_UPS",
        )
    )
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum="SYSTEM:PRISONS_UPS",
        action_type="INTEROP_CALLBACK",
        module="INTEROP_GATEWAY",
        target_id=link.current_ref or link.kmp_sd_ref,
        changes_summary=(
            f"UPS={link.prison_facility} | Status={link.prison_custody_status} | "
            f"RemandNo={link.prison_remand_no or 'N/A'}"
        ),
    )

    return {
        "status": "ACKNOWLEDGED",
        "case_link_id": link.id,
        "prison_facility": link.prison_facility,
        "prison_custody_status": link.prison_custody_status,
        "idempotency_key": idem,
    }


# ====================================================================
# 7. CLOSED-LOOP EXHIBIT DISPOSAL ORDER CONFIRMATION
# ====================================================================
@router.post("/cases/{case_link_id}/exhibit-disposal/confirm")
def confirm_exhibit_disposal_execution(
    case_link_id: int,
    payload: ExhibitDisposalConfirmPayload,
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user=Depends(get_current_user),
):
    """
    Confirms physical execution of a Court Exhibit Disposal Order, updates matching
    Impounded_Exhibits rows (status, date_cleared, audit comment), and records an
    outbound compliance receipt for Judiciary ECCMIS / CID.
    """
    access = resolve_interop_access(current_user)
    if not access.can_execute_disposal:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Clearance Denied: Your appointment cannot execute Court Exhibit Disposal Orders.",
        )

    link = db.query(InteropCaseLink).filter(InteropCaseLink.id == case_link_id).first()
    if not link:
        raise HTTPException(status_code=404, detail="Interoperability case link not found.")

    _assert_effective_case_scope(db, current_user, access, link.region, link.division, link.station_name)

    if link.exhibit_disposal_status == "NONE" and not link.exhibit_disposal_order and not link.disposal_order_ref:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No Court Exhibit Disposal Order is on file for this case.",
        )

    now_eat = get_eat_time()
    today_str = now_eat.strftime("%Y-%m-%d")
    officer_sig = _officer_signature(current_user)
    proof_clean = payload.disposal_proof_ref.strip().upper()
    order_ref_txt = link.disposal_order_ref or link.eccmis_file_no or "COURT_ORDER"

    matched_exhibits = _find_matching_exhibits(db, link, payload.exhibit_ids)
    updated_ids: List[int] = []
    exec_note = (
        f"[DISPOSAL EXECUTED {today_str}: {payload.execution_action} | "
        f"Order: {order_ref_txt} | Proof: {proof_clean} | By: {officer_sig}]"
    )
    if payload.remarks:
        exec_note += f" ({payload.remarks.strip()})"

    for ex in matched_exhibits:
        ex.status = payload.execution_action
        ex.date_cleared = today_str
        prev_comment = str(ex.comment or "").strip()
        ex.comment = f"{prev_comment} {exec_note}".strip() if prev_comment and prev_comment != "NIL" else exec_note
        updated_ids.append(ex.id)

    link.exhibit_disposal_status = "EXECUTED"
    link.disposal_proof_ref = proof_clean
    link.disposal_executed_by = officer_sig
    link.disposal_executed_at = now_eat

    receipt_meta = {
        "case_link_id": link.id,
        "current_ref": link.current_ref or link.kmp_sd_ref,
        "eccmis_file_no": link.eccmis_file_no,
        "disposal_order_ref": order_ref_txt,
        "execution_action": payload.execution_action,
        "disposal_proof_ref": proof_clean,
        "exhibits_updated_ids": updated_ids,
        "executed_by": officer_sig,
        "executed_at_eat": now_eat.isoformat(timespec="seconds"),
    }
    checksum = compute_payload_checksum(receipt_meta)
    idem = f"DISP-EXEC-{link.id}-{uuid.uuid4().hex[:10]}"

    db.add(
        InteropTransactionLog(
            case_link_id=link.id,
            direction="OUTBOUND",
            source_system="KMP-CSDMS",
            target_system="JUDICIARY_ECCMIS",
            endpoint_path=f"/api/v1/interop/cases/{link.id}/exhibit-disposal/confirm",
            idempotency_key=idem,
            payload_sha256=checksum,
            payload_metadata=receipt_meta,
            status="QUEUED_STUB",
            external_reference=order_ref_txt,
            actor_fnum=str(getattr(current_user, "fnum", "UNKNOWN")).strip().upper(),
        )
    )
    db.commit()

    record_neon_activity(
        logs_db=logs_db,
        fnum=getattr(current_user, "fnum", "UNKNOWN"),
        action_type="EXHIBIT_DISPOSAL_EXECUTED",
        module="INTEROP_GATEWAY",
        target_id=link.current_ref or link.kmp_sd_ref,
        changes_summary=(
            f"Executed Court Exhibit Disposal ({payload.execution_action}) for {link.current_ref or link.kmp_sd_ref} "
            f"| Proof={proof_clean} | ExhibitsUpdated={len(updated_ids)}"
        ),
    )

    return {
        "status": "EXECUTED",
        "case_link_id": link.id,
        "exhibit_disposal_status": link.exhibit_disposal_status,
        "execution_action": payload.execution_action,
        "disposal_proof_ref": proof_clean,
        "exhibits_updated_count": len(updated_ids),
        "exhibits_updated_ids": updated_ids,
        "executed_by": officer_sig,
        "executed_at": now_eat.isoformat(),
    }


# ====================================================================
# 8. SCOPED CASE LOOKUP & OVERSIGHT DASHBOARD ENDPOINTS
# ====================================================================
@router.get("/cases")
def list_scoped_interop_cases(
    region: Optional[str] = Query(default=None),
    division: Optional[str] = Query(default=None),
    station: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    ref_type: Optional[str] = Query(default=None),
    disposal_status: Optional[str] = Query(default=None),
    prison_status: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Returns territorially scoped Interop cases for authorized Command, CID, CI, CFPU, and Traffic tiers."""
    access = resolve_interop_access(current_user)
    query, effective_scope = _apply_effective_interop_scope(
        db, current_user, access, db.query(InteropCaseLink), InteropCaseLink
    )

    # Specialist portfolio filters (unless Admin elevated with interop_portfolio_all)
    if access.portfolio_filter == "TRAFFIC":
        query = query.filter(
            or_(
                func.upper(InteropCaseLink.ref_type) == "TAR",
                InteropCaseLink.offence_category.ilike("%TRAFFIC%"),
                InteropCaseLink.offence_category.ilike("%ACCIDENT%"),
            )
        )
    elif access.portfolio_filter == "CFPU":
        query = query.filter(
            or_(
                InteropCaseLink.offence_category.ilike("%CHILD%"),
                InteropCaseLink.offence_category.ilike("%FAMILY%"),
                InteropCaseLink.offence_category.ilike("%DOMESTIC%"),
                InteropCaseLink.offence_category.ilike("%DEFILEMENT%"),
                InteropCaseLink.offence_category.ilike("%CFPU%"),
                InteropCaseLink.offence_category.ilike("%JUVENILE%"),
            )
        )

    if region and region.strip().upper() not in {"ALL", "ALL REGIONS"}:
        query = query.filter(
            func.upper(func.trim(InteropCaseLink.region)).in_(_region_query_variants(region))
        )
    if division and division.strip().upper() not in {"ALL", "ALL DIVISIONS"}:
        query = query.filter(func.upper(InteropCaseLink.division) == division.strip().upper())
    if station and station.strip().upper() not in {"ALL", "ALL STATIONS"}:
        stn_vars = _expand_unit_variants({station})
        query = query.filter(func.upper(InteropCaseLink.station_name).in_(list(stn_vars)))
    if stage and stage.strip().upper() != "ALL":
        query = query.filter(func.upper(InteropCaseLink.current_stage) == stage.strip().upper())
    if ref_type and ref_type.strip().upper() != "ALL":
        query = query.filter(func.upper(InteropCaseLink.ref_type) == ref_type.strip().upper())
    if disposal_status and disposal_status.strip().upper() != "ALL":
        query = query.filter(func.upper(InteropCaseLink.exhibit_disposal_status) == disposal_status.strip().upper())
    if prison_status and prison_status.strip().upper() != "ALL":
        query = query.filter(func.upper(InteropCaseLink.prison_custody_status) == prison_status.strip().upper())
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                InteropCaseLink.kmp_sd_ref.ilike(term),
                InteropCaseLink.origin_ref.ilike(term),
                InteropCaseLink.current_ref.ilike(term),
                InteropCaseLink.cid_crb_no.ilike(term),
                InteropCaseLink.procamis_case_id.ilike(term),
                InteropCaseLink.eccmis_file_no.ilike(term),
                InteropCaseLink.prison_remand_no.ilike(term),
                InteropCaseLink.offence_category.ilike(term),
                InteropCaseLink.station_name.ilike(term),
            )
        )

    rows = query.order_by(InteropCaseLink.updated_at.desc()).limit(limit).all()
    return {
        "count": len(rows),
        "caller_access": {
            "tier": access.tier,
            "scope": effective_scope,
            "is_global": effective_scope == "GLOBAL",
            "can_dispatch": access.can_dispatch,
            "can_execute_disposal": access.can_execute_disposal,
            "portfolio_filter": access.portfolio_filter,
        },
        "cases": [_serialize_case_link(row) for row in rows],
    }


@router.get("/cases/by-report/{crime_report_id}")
def get_case_interop_by_report_id(
    crime_report_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Primary UI lookup anchored on Crime_Reports.id so SD -> CRB/GEF/DEF/CRR/TAR escalations never break links."""
    access = resolve_interop_access(current_user)
    link = db.query(InteropCaseLink).filter(InteropCaseLink.crime_report_id == crime_report_id).first()
    if not link:
        raise HTTPException(status_code=404, detail="No interoperability correlation link found for this crime report.")

    effective_scope = _assert_effective_case_scope(
        db, current_user, access, link.region, link.division, link.station_name
    )

    recent_txs = (
        db.query(InteropTransactionLog)
        .filter(InteropTransactionLog.case_link_id == link.id)
        .order_by(InteropTransactionLog.created_at.desc())
        .limit(20)
        .all()
    )
    exhibits = _find_matching_exhibits(db, link)
    return _serialize_case_link(
        link,
        recent_txs=recent_txs,
        exhibits=exhibits,
        access=access,
        effective_scope=effective_scope,
    )


@router.get("/cases/{station_code}/{kmp_sd_ref:path}/status")
async def get_case_interop_status(
    station_code: str,
    kmp_sd_ref: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Returns cross-agency correlation mapping, CID/Court/Prisons status, exhibits, and audit trail."""
    access = resolve_interop_access(current_user)
    clean_code = station_code.strip().upper()
    ref_vars = _ref_variants(kmp_sd_ref)

    link = (
        db.query(InteropCaseLink)
        .filter(
            func.upper(InteropCaseLink.station_code) == clean_code,
            or_(
                func.upper(InteropCaseLink.kmp_sd_ref).in_(ref_vars),
                func.upper(InteropCaseLink.origin_ref).in_(ref_vars),
                func.upper(InteropCaseLink.current_ref).in_(ref_vars),
                func.upper(InteropCaseLink.cid_crb_no).in_(ref_vars),
            ),
        )
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="No interoperability correlation link found for this reference.")

    effective_scope = _assert_effective_case_scope(
        db, current_user, access, link.region, link.division, link.station_name
    )

    recent_txs = (
        db.query(InteropTransactionLog)
        .filter(InteropTransactionLog.case_link_id == link.id)
        .order_by(InteropTransactionLog.created_at.desc())
        .limit(20)
        .all()
    )
    exhibits = _find_matching_exhibits(db, link)
    return _serialize_case_link(
        link,
        recent_txs=recent_txs,
        exhibits=exhibits,
        access=access,
        effective_scope=effective_scope,
    )


@router.get("/hierarchy")
def get_interop_hierarchy(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Returns server-scoped Region -> Division -> Station/Post hierarchy for the Interop Gateway."""
    access = resolve_interop_access(current_user)
    effective_scope = _resolve_effective_interop_scope(current_user, access)
    is_global = effective_scope == "GLOBAL"
    user_reg = _normalize_interop_region(getattr(current_user, "region", ""))
    user_div = str(getattr(current_user, "division", "") or "").strip().upper()
    user_stn = _normalize_interop_station(getattr(current_user, "station", ""))

    # region -> division -> set(stations)
    tree: Dict[str, Dict[str, set]] = {}

    def _add(reg_val: Optional[str], div_val: Optional[str], stn_val: Optional[str]):
        r = _normalize_interop_region(reg_val)
        s = _normalize_interop_station(stn_val)
        d = str(div_val or "").strip().upper() or s
        if not r or not s or s in {"ALL", "ALL STATIONS", "N/A", "NONE", "NIL"}:
            return
        if not is_global:
            if not user_reg or r != user_reg:
                return
            if effective_scope == "DIVISION" and user_div and d != user_div and s != user_div:
                return
            if effective_scope == "STATION" and user_stn and s != user_stn:
                return
        tree.setdefault(r, {}).setdefault(d, set()).add(s)

    # 1. Primary source: Establishments
    EstModel = getattr(models, "Establishments", None)
    if EstModel:
        for row in db.query(EstModel).all():
            r = getattr(row, "region", None)
            d = getattr(row, "division", None)
            for field in ("station", "sub_station", "post"):
                val = getattr(row, field, None)
                if val:
                    _add(r, d, val)

    # 2. Merge active Crime_Reports stations so every logged case is reachable
    Report = getattr(models, "Crime_Reports", None)
    if Report:
        rep_rows = (
            db.query(Report.region, Report.station)
            .filter(Report.region.isnot(None), Report.station.isnot(None))
            .distinct()
            .all()
        )
        for r, s in rep_rows:
            _add(r, None, s)

    # 3. Ensure caller's own station is always present
    if user_reg and user_stn:
        _add(user_reg, user_div or user_stn, user_stn)

    regions = sorted(tree.keys())
    hierarchy = {
        r: {d: sorted(stns) for d, stns in sorted(divs.items())}
        for r, divs in sorted(tree.items())
    }
    divisions_by_region = {r: sorted(divs.keys()) for r, divs in hierarchy.items()}
    stations_by_region = {
        r: sorted({s for stns in divs.values() for s in stns})
        for r, divs in hierarchy.items()
    }

    return {
        "scope": effective_scope,
        "is_global": is_global,
        "user_region": user_reg or None,
        "regions": regions,
        "hierarchy": hierarchy,
        "divisions_by_region": divisions_by_region,
        "stations_by_region": stations_by_region,
    }


@router.get("/station-cases")
def get_interop_station_cases(
    station: str = Query(..., min_length=1),
    region: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Returns lightweight SD-reference rows for a single station (no full report blobs)."""
    access = resolve_interop_access(current_user)
    effective_scope = _resolve_effective_interop_scope(current_user, access)
    is_global = effective_scope == "GLOBAL"
    Report = models.Crime_Reports

    stn_variants = _expand_interop_station_variants(station)
    q = db.query(
        Report.id,
        Report.region,
        Report.station,
        Report.sd_ref,
        Report.offence_category,
    ).filter(
        Report.sd_ref.isnot(None),
        func.upper(func.trim(Report.station)).in_(stn_variants),
    )

    if region and region.strip().upper() not in {"", "ALL", "ALL REGIONS"}:
        q = q.filter(func.upper(func.trim(Report.region)).in_(_region_query_variants(region)))

    if not is_global:
        user_reg = _normalize_interop_region(getattr(current_user, "region", ""))
        if not user_reg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Jurisdiction Error: Your account has no assigned region for Interop access.",
            )
        q = q.filter(func.upper(func.trim(Report.region)).in_(_region_query_variants(user_reg)))

        if effective_scope == "STATION":
            user_stn = _normalize_interop_station(getattr(current_user, "station", ""))
            if not user_stn or _normalize_interop_station(station) != user_stn:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Jurisdiction Denied: Your clearance is locked to {user_stn or 'your assigned station'}.",
                )

    rows = q.order_by(Report.id.desc()).limit(limit).all()
    cases = [
        {
            "id": r.id,
            "region": _normalize_interop_region(r.region or region or "KMP HEADQUARTERS"),
            "station": _normalize_interop_station(r.station or station),
            "sd_ref": (r.sd_ref or "").strip().upper(),
            "offence_category": (r.offence_category or "GENERAL CRIME").strip().upper(),
            "station_code": build_station_code(r.region or region or "KMP", r.station or station),
        }
        for r in rows
    ]

    return {"count": len(cases), "cases": cases}
