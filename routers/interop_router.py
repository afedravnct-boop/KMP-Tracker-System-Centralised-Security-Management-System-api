# routers/interop_router.py
"""
KMP-CSDMS Inter-Agency Interoperability Router (/api/v1/interop)

Provides idempotent, audit-logged gateway endpoints for:
  1. UPF internal CRMS case-reference synchronization
  2. CID perusal / investigation handoff (with 48-hour custody alert flags)
  3. ODPP PROCAMIS sanction submission (via NITA-U UGHub VPN/mTLS)
  4. Judiciary ECCMIS / ODPP read-only status callbacks (hearing dates, bail/remand)
  5. Cross-agency case correlation lookup & gateway readiness probe

Default mode is SAFE STUB / DRY-RUN (`INTEROP_ENABLED=false`) so this router
can be mounted immediately without transmitting live data before MOUs, SLAs,
and NITA-U UGHub VPN credentials are provisioned.
"""

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity

try:
    from models.interop_models import InteropCaseLink, InteropTransactionLog
except ImportError:
    from app.models import InteropCaseLink, InteropTransactionLog  # type: ignore


router = APIRouter(
    prefix="/api/v1/interop",
    tags=["Inter-Agency Interoperability (CRMS / CID / ODPP / ECCMIS)"],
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


# ====================================================================
# 2. PYDANTIC SCHEMAS (kmp_case_handoff_v1 & court_status_callback_v1)
# ====================================================================
class CorrelationKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kmp_sd_ref: str = Field(..., min_length=3, max_length=64, examples=["SD/01/18/12/2026"])
    station_code: str = Field(..., min_length=3, max_length=40, examples=["KMP-S-NSANGI"])
    crms_ref: Optional[str] = Field(default=None, max_length=64)
    cid_crb_no: Optional[str] = Field(default=None, max_length=64, examples=["NSG/CRB/0000/2026"])
    procamis_case_id: Optional[str] = Field(default=None, max_length=80)
    eccmis_file_no: Optional[str] = Field(default=None, max_length=80)

    @field_validator("kmp_sd_ref", "station_code", mode="before")
    @classmethod
    def normalize_required_ids(cls, v: Any) -> str:
        return str(v or "").strip().upper()

    @field_validator("crms_ref", "cid_crb_no", "procamis_case_id", "eccmis_file_no", mode="before")
    @classmethod
    def normalize_optional_ids(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip().upper()
        return s or None


class CustodyFlag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suspects_in_custody: int = Field(default=0, ge=0, le=500)
    hours_since_arrest: Optional[int] = Field(default=None, ge=0, le=10000)
    overstay_warning: bool = False
    approaching_48h_warning: bool = False


class CaseHandoffPayload(BaseModel):
    """Minimized inter-agency case packet conforming to kmp_case_handoff_v1."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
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
    station_name: Optional[str] = Field(default=None, max_length=80)
    dispatched_by_fnum: str = Field(..., min_length=2, max_length=40)
    dispatched_at_eat: str = Field(
        default_factory=lambda: datetime.now(EAT_TZ).isoformat(timespec="seconds")
    )
    checksum_sha256: Optional[str] = Field(default=None, max_length=64)

    @field_validator("offence_category")
    @classmethod
    def uppercase_offence(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("dispatched_by_fnum")
    @classmethod
    def uppercase_fnum(cls, v: str) -> str:
        return v.strip().upper()


class CourtStatusCallbackPayload(BaseModel):
    """Inbound read-only status update from ODPP PROCAMIS / Judiciary ECCMIS via UGHub."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    source_system: Literal["ODPP_PROCAMIS", "JUDICIARY_ECCMIS", "UPF_CRMS"]
    correlation: CorrelationKeys
    new_stage: Literal[
        "SYNCED_TO_CRMS",
        "RETURNED_BY_ODPP",
        "FILED_IN_ECCMIS",
        "COURT_HEARING_SCHEDULED",
        "DISPOSED",
    ]
    court_name: Optional[str] = Field(default=None, max_length=120)
    next_hearing_date: Optional[datetime] = None
    custody_outcome: Optional[Literal["REMANDED", "BAILED", "DISCHARGED", "CONVICTED", "RELEASED_ON_BOND"]] = None
    exhibit_disposal_order: Optional[str] = Field(default=None, max_length=160)
    feedback_note: Optional[str] = Field(default=None, max_length=500)
    event_timestamp_eat: str
    checksum_sha256: Optional[str] = Field(default=None, max_length=64)


class InteropDispatchResponse(BaseModel):
    status: str
    mode: str
    target_system: str
    idempotency_key: str
    kmp_sd_ref: str
    station_code: str
    current_stage: str
    delivery_channel: str
    payload_sha256: str
    external_reference: Optional[str] = None
    fallback_recommended: bool = False
    message: str


# ====================================================================
# 3. INTEGRITY, OPSEC & AUTHENTICATION HELPERS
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


def _require_interop_operator(current_user) -> None:
    role = (getattr(current_user, "role", "") or "").strip().upper()
    perms = getattr(current_user, "permissions", None) or {}
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except Exception:
            perms = {}
    allowed_roles = {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN", "ADMIN", "RPC", "DEPUTY_RPC"}
    if role in allowed_roles or perms.get("interop_dispatch") is True or perms.get("can_approve") is True:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Clearance Denied: Inter-agency case dispatch requires command/admin or `interop_dispatch` clearance.",
    )


def _enforce_station_scope(current_user, station_code: str) -> None:
    role = (getattr(current_user, "role", "") or "").strip().upper()
    if role in {"SUPER_ADMIN", "ASSISTANT_SUPER_ADMIN"}:
        return
    user_station = (getattr(current_user, "station", "") or "").strip().upper()
    if not user_station or user_station in ("KMP HEADQUARTERS", "POLICE HEADQUARTERS"):
        return
    if user_station.replace(" ", "-") not in station_code.upper().replace(" ", "-"):
        # Allow RPC/divisional review only if caller explicitly holds regional scope
        if role not in {"RPC", "DEPUTY_RPC", "ADMIN"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Scope Denied: Officer from {user_station} cannot dispatch for {station_code}.",
            )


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
    link = (
        db.query(InteropCaseLink)
        .filter(
            InteropCaseLink.kmp_sd_ref == payload.correlation.kmp_sd_ref,
            InteropCaseLink.station_code == payload.correlation.station_code,
        )
        .first()
    )
    if not link:
        link = InteropCaseLink(
            kmp_sd_ref=payload.correlation.kmp_sd_ref,
            station_code=payload.correlation.station_code,
            region=payload.region,
            station_name=payload.station_name,
            offence_category=payload.offence_category,
            current_stage=payload.stage,
            created_by_fnum=payload.dispatched_by_fnum,
        )
        db.add(link)
        db.flush()

    # Preserve non-null correlation IDs
    if payload.correlation.crms_ref:
        link.crms_ref = payload.correlation.crms_ref
    if payload.correlation.cid_crb_no:
        link.cid_crb_no = payload.correlation.cid_crb_no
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
            kmp_sd_ref=link.kmp_sd_ref if link else payload.correlation.kmp_sd_ref,
            station_code=link.station_code if link else payload.correlation.station_code,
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
        target_id=payload.correlation.kmp_sd_ref,
        changes_summary=(
            f"Target={target_system} | Mode={mode} | Status={tx_status} | "
            f"Station={payload.correlation.station_code} | SHA256={checksum[:12]}..."
        ),
    )

    return InteropDispatchResponse(
        status=tx_status,
        mode=mode,
        target_system=target_system,
        idempotency_key=idempotency_key,
        kmp_sd_ref=link.kmp_sd_ref,
        station_code=link.station_code,
        current_stage=link.current_stage,
        delivery_channel=link.delivery_channel,
        payload_sha256=checksum,
        external_reference=ext_ref,
        fallback_recommended=fallback_recommended,
        message=message,
    )


# ====================================================================
# 4. INTEROPERABILITY ENDPOINTS
# ====================================================================
@router.get("/health")
async def interop_health():
    """Readiness probe reporting enabled gateways without exposing secrets."""
    cfg = _get_config()
    return {
        "service": "kmp_csdms_interop_gateway",
        "schema_version": "1.0",
        "interop_enabled": cfg["interop_enabled"],
        "gateways": {
            "upf_crms": {"enabled": cfg["crms_enabled"], "configured": bool(cfg["crms_base_url"])},
            "cid_queue": {"enabled": cfg["cid_enabled"], "mode": "INTERNAL_UPF"},
            "ughub_odpp_procamis": {"enabled": cfg["ughub_enabled"], "configured": bool(cfg["ughub_base_url"])},
            "fallback_aes256_export": {"enabled": cfg["fallback_export_enabled"]},
        },
        "mtls_required_for_callbacks": cfg["mtls_required"],
        "checked_at_eat": datetime.now(EAT_TZ).isoformat(timespec="seconds"),
    }


@router.post("/crms/sync", response_model=InteropDispatchResponse)
async def sync_case_to_crms(
    payload: CaseHandoffPayload,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user=Depends(get_current_user),
):
    """Synchronizes station-level SD reference & offence category upward into UPF CRMS."""
    _require_interop_operator(current_user)
    _enforce_station_scope(current_user, payload.correlation.station_code)
    cfg = _get_config()
    idem = idempotency_key or f"CRMS-{payload.correlation.station_code}-{payload.correlation.kmp_sd_ref}-{payload.stage}"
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
    _require_interop_operator(current_user)
    _enforce_station_scope(current_user, payload.correlation.station_code)
    cfg = _get_config()
    idem = idempotency_key or f"CID-{payload.correlation.station_code}-{payload.correlation.kmp_sd_ref}-{uuid.uuid4().hex[:8]}"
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
    Falls back cleanly to recommending AES-256 encrypted dossier export for offices not yet onboarded.
    """
    _require_interop_operator(current_user)
    _enforce_station_scope(current_user, payload.correlation.station_code)
    if not payload.correlation.cid_crb_no:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CID CRB number (`correlation.cid_crb_no`) is required before submitting to ODPP PROCAMIS.",
        )
    cfg = _get_config()
    idem = idempotency_key or f"ODPP-{payload.correlation.cid_crb_no}-{payload.stage}"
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
    Updates court case number, next hearing date, bail/remand outcome, and exhibit disposal orders.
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payload SHA-256 checksum mismatch.",
        )

    idem = idempotency_key or f"CB-{cb.source_system}-{checksum[:24]}"
    existing = (
        db.query(InteropTransactionLog)
        .filter(InteropTransactionLog.idempotency_key == idem)
        .first()
    )
    if existing:
        return {"status": "ACKNOWLEDGED_DUPLICATE", "idempotency_key": idem}

    link = (
        db.query(InteropCaseLink)
        .filter(
            InteropCaseLink.kmp_sd_ref == cb.correlation.kmp_sd_ref,
            InteropCaseLink.station_code == cb.correlation.station_code,
        )
        .first()
    )
    if not link:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown case correlation {cb.correlation.kmp_sd_ref} @ {cb.correlation.station_code}.",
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
    if cb.court_name:
        link.court_name = cb.court_name
    if cb.next_hearing_date:
        link.next_hearing_date = cb.next_hearing_date
    if cb.custody_outcome:
        link.custody_outcome = cb.custody_outcome
    if cb.exhibit_disposal_order:
        link.exhibit_disposal_order = cb.exhibit_disposal_order
    if cb.feedback_note:
        link.odpp_feedback_note = cb.feedback_note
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
        target_id=link.kmp_sd_ref,
        changes_summary=(
            f"Source={cb.source_system} | Stage={cb.new_stage} | "
            f"ECCMIS={link.eccmis_file_no or 'N/A'} | Custody={cb.custody_outcome or 'UNCHANGED'}"
        ),
    )

    return {
        "status": "ACKNOWLEDGED",
        "kmp_sd_ref": link.kmp_sd_ref,
        "station_code": link.station_code,
        "new_stage": link.current_stage,
        "idempotency_key": idem,
    }


@router.get("/cases/{station_code}/{kmp_sd_ref:path}/status")
async def get_case_interop_status(
    station_code: str,
    kmp_sd_ref: str,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Returns cross-agency correlation mapping and recent transaction history for a case."""
    _enforce_station_scope(current_user, station_code)
    link = (
        db.query(InteropCaseLink)
        .filter(
            InteropCaseLink.station_code == station_code.strip().upper(),
            InteropCaseLink.kmp_sd_ref == kmp_sd_ref.strip().upper(),
        )
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="No interoperability correlation link found for this SD Ref.")

    recent_txs: List[InteropTransactionLog] = (
        db.query(InteropTransactionLog)
        .filter(InteropTransactionLog.case_link_id == link.id)
        .order_by(InteropTransactionLog.created_at.desc())
        .limit(15)
        .all()
    )

    return {
        "correlation": {
            "kmp_sd_ref": link.kmp_sd_ref,
            "station_code": link.station_code,
            "crms_ref": link.crms_ref,
            "cid_crb_no": link.cid_crb_no,
            "procamis_case_id": link.procamis_case_id,
            "eccmis_file_no": link.eccmis_file_no,
        },
        "current_stage": link.current_stage,
        "delivery_channel": link.delivery_channel,
        "custody_flag": {
            "suspects_in_custody": link.suspects_in_custody,
            "hours_since_arrest": link.hours_since_arrest,
            "overstay_warning": link.overstay_warning,
        },
        "court_status": {
            "court_name": link.court_name,
            "next_hearing_date": link.next_hearing_date.isoformat() if link.next_hearing_date else None,
            "custody_outcome": link.custody_outcome,
            "exhibit_disposal_order": link.exhibit_disposal_order,
            "odpp_feedback_note": link.odpp_feedback_note,
        },
        "recent_transactions": [
            {
                "id": t.id,
                "direction": t.direction,
                "source_system": t.source_system,
                "target_system": t.target_system,
                "status": t.status,
                "external_reference": t.external_reference,
                "payload_sha256": t.payload_sha256,
                "created_at": t.created_at.isoformat(),
            }
            for t in recent_txs
        ],
    }
