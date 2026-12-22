# services/export_forensics.py
import hashlib
import hmac
import io
import json
import os
import re
import tempfile
import uuid
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from openpyxl.packaging.core import DocumentProperties
from openpyxl.xml.functions import fromstring, tostring

from sqlalchemy import func
from sqlalchemy.orm import Session
from app import models
from app.core import security

try:
    import pyzipper  # Required to decrypt KMP AES-256 encrypted ZIP exports
except ImportError:
    pyzipper = None

try:
    import olefile  # Optional pure-Python lib for deep legacy .doc/.xls/.ppt inspection
except ImportError:
    olefile = None

try:
    from pypdf import PdfReader  # Optional pure-Python lib for PDF page/metadata extraction
except ImportError:
    PdfReader = None


# ====================================================================
# FORENSIC INSPECTION LIMITS & SIGNATURES
# ====================================================================
MAX_XML_ENTRY_BYTES = 512 * 1024                  # 512 KB cap for XML metadata parsing
MAX_ZIP_ENTRIES = 100                             # Max files inspected inside a single ZIP
MAX_MEMBER_UNCOMPRESSED_BYTES = 25 * 1024 * 1024  # 25 MB per inner file
MAX_TOTAL_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB cumulative per archive
MAX_COMPRESSION_RATIO = 100                       # Zip-bomb guard
MAX_NESTED_DEPTH = 2                              # Nested ZIP recursion limit

OLE2_MAGIC = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")

DANGEROUS_FORMATS = {"EXECUTABLE_PE", "EXECUTABLE_ELF", "SCRIPT_SHELL", "SCRIPT_PHP"}
EXCEL_OOXML_FORMATS = {"XLSX", "XLSM", "XLTX", "XLTM"}
KNOWN_EXTENSIONS_IN_STEM = {
    ".pdf", ".doc", ".docx", ".docm", ".xls", ".xlsx", ".xlsm", ".xlsb",
    ".ppt", ".pptx", ".pptm", ".rtf", ".csv", ".txt", ".zip", ".rar",
    ".7z", ".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".sh",
}
IGNORED_OS_METADATA_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}

ODF_MIME_MAP: Dict[str, Tuple[str, str, Set[str]]] = {
    "application/vnd.oasis.opendocument.text": ("ODT", "OpenDocument Text (.odt)", {".odt"}),
    "application/vnd.oasis.opendocument.spreadsheet": ("ODS", "OpenDocument Spreadsheet (.ods)", {".ods"}),
    "application/vnd.oasis.opendocument.presentation": ("ODP", "OpenDocument Presentation (.odp)", {".odp"}),
    "application/vnd.oasis.opendocument.graphics": ("ODG", "OpenDocument Graphics (.odg)", {".odg"}),
}


# ====================================================================
# EXISTING KMP-CSDMS CRYPTOGRAPHIC SEALING ENGINE (PRESERVED)
# ====================================================================
def _get_signing_key() -> bytes:
    secret = os.getenv("EXPORT_SIGNING_SECRET") or security.SECRET_KEY
    return str(secret).encode("utf-8")


def _get_write_lock_password() -> str:
    """Command-only password that denies saving edits in Excel (viewers open Read-Only)."""
    custom = (os.getenv("EXPORT_WRITE_LOCK_PASSWORD") or "").strip()
    if custom:
        return custom
    return hashlib.sha256(_get_signing_key() + b":kmp-xlsx-write-lock").hexdigest()[:12]


def _excel_legacy_pw_hash(password: str) -> str:
    """ECMA-376 16-bit XOR password hash used by Excel <fileSharing reservationPassword>."""
    pw = password[:15].encode("latin-1", errors="ignore")
    h = 0
    for b in reversed(pw):
        h = ((h >> 14) & 0x01) | ((h << 1) & 0x7FFF)
        h ^= b
    h = ((h >> 14) & 0x01) | ((h << 1) & 0x7FFF)
    h ^= len(pw) ^ 0xCE4B
    return f"{h:04X}"


def _hash_workbook_content(zf: zipfile.ZipFile) -> str:
    """Deterministic SHA-256 over all worksheet XML and shared strings inside an .xlsx."""
    hasher = hashlib.sha256()
    content_entries = sorted(
        name for name in zf.namelist()
        if (name.startswith("xl/worksheets/") and name.endswith(".xml"))
        or name == "xl/sharedStrings.xml"
    )
    for name in content_entries:
        hasher.update(name.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(zf.read(name))
        hasher.update(b"\x00")
    return hasher.hexdigest()


def _canonical_json(obj: Dict[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _compute_hmac(claims: Dict[str, Any]) -> str:
    return hmac.new(_get_signing_key(), _canonical_json(claims), hashlib.sha256).hexdigest()


def _inject_excel_read_only_lock(workbook_xml: bytes, pw_hash: str) -> bytes:
    """
    Injects ECMA-376 <fileSharing readOnlyRecommended="1" reservationPassword="..."/>
    in exact schema position (after <fileVersion/>, before <workbookPr/>) so Excel
    forces Read-Only mode and blocks saving edits without the Command write-lock password.
    """
    xml_str = workbook_xml.decode("utf-8")
    xml_str = re.sub(r"<fileSharing\b[^>]*/>", "", xml_str)
    xml_str = re.sub(r"<fileSharing\b[^>]*>.*?</fileSharing>", "", xml_str, flags=re.DOTALL)

    tag = (
        f'<fileSharing readOnlyRecommended="1" '
        f'userName="KMP-CSDMS SECURITY ENGINE" '
        f'reservationPassword="{pw_hash}"/>'
    )

    if "<fileVersion" in xml_str:
        xml_str = re.sub(r"(<fileVersion\b[^>]*/>)", r"\1" + tag, xml_str, count=1)
    elif "<workbookPr" in xml_str:
        xml_str = xml_str.replace("<workbookPr", tag + "<workbookPr", 1)
    else:
        xml_str = re.sub(r"(<workbook\b[^>]*>)", r"\1" + tag, xml_str, count=1)

    return xml_str.encode("utf-8")


def seal_and_lock_xlsx(
    xlsx_path: str,
    export_name: str,
    export_user_meta: Dict[str, Any],
) -> Tuple[str, str, str]:
    """
    Seals an existing .xlsx file in-place:
      1. Computes content_sha256 across all sheets.
      2. Embeds officer identity, AUTOMATIC_SYSTEM_EXPORT origin, and HMAC-SHA256 seal
         directly into docProps/core.xml (Excel File -> Info / Windows Details).
      3. Injects Excel Read-Only + Write-Reservation lock into xl/workbook.xml.
    Returns (export_id, content_sha256, seal_hmac).
    """
    export_id = f"KMP-EXP-{uuid.uuid4().hex[:12].upper()}"
    fnum = str(export_user_meta.get("exported_by_fnum") or "UNKNOWN").strip().upper()
    rank = str(export_user_meta.get("exported_by_rank") or "").strip().upper()
    name = str(export_user_meta.get("exported_by_name") or "UNKNOWN").strip().upper()
    role = str(export_user_meta.get("exported_by_role") or "").strip().upper()
    position = str(export_user_meta.get("exported_by_position") or "").strip().upper()
    station = str(export_user_meta.get("exported_by_station") or "HQ").strip().upper()
    region = str(export_user_meta.get("exported_by_region") or "KMP").strip().upper()
    exported_at_eat = str(export_user_meta.get("exported_at_eat") or "").strip()

    officer_sig = f"{fnum} {rank} {name}".strip()
    now_utc = datetime.utcnow().replace(microsecond=0)

    file_info = {
        "creator": officer_sig,
        "lastModifiedBy": f"KMP-CSDMS AUTOMATIC SYSTEM ENGINE [{station}]",
        "title": export_name,
        "subject": (
            f"AUTOMATIC SYSTEM EXPORT | Downloaded by: {officer_sig} ({role} - {position}) | "
            f"Unit: {station}, {region} | Timestamp: {exported_at_eat} EAT"
        ),
        "category": "RESTRICTED LAW ENFORCEMENT EXPORT — AUTOMATIC SYSTEM GENERATED",
        "keywords": f"KMP-CSDMS, AUTOMATIC_SYSTEM_EXPORT, {export_id}, {fnum}, {station}, {region}",
        "identifier": export_id,
        "contentStatus": "AUTOMATIC SYSTEM EXPORT (LOCKED & SEALED — DO NOT EDIT)",
    }

    with zipfile.ZipFile(xlsx_path, "r") as zin:
        content_sha256 = _hash_workbook_content(zin)

        claims = {
            "export_id": export_id,
            "export_name": export_name,
            "metadata_origin": "AUTOMATIC_SYSTEM_EXPORT",
            "downloader": {
                "fnum": fnum,
                "rank": rank,
                "name": name,
                "role": role,
                "position": position,
                "station": station,
                "region": region,
            },
            "exported_at_eat": exported_at_eat,
            "created_utc": now_utc.isoformat(),
            "content_sha256": content_sha256,
            "file_info": file_info,
        }
        seal_hmac = _compute_hmac(claims)

        envelope = {
            "system": "KMP-CSDMS FORENSIC METADATA SEAL v1",
            "status": "AUTOMATIC_SYSTEM_EXPORT",
            "warning": "Read-only system metadata. Any modification invalidates the cryptographic seal.",
            "claims": claims,
            "hmac_sha256": seal_hmac,
        }

        props = DocumentProperties(
            creator=file_info["creator"],
            lastModifiedBy=file_info["lastModifiedBy"],
            title=file_info["title"],
            subject=file_info["subject"],
            category=file_info["category"],
            keywords=file_info["keywords"],
            identifier=file_info["identifier"],
            contentStatus=file_info["contentStatus"],
            description=json.dumps(envelope, ensure_ascii=False),
            created=now_utc,
            modified=now_utc,
        )
        new_core_xml = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + tostring(props.to_tree())
        pw_hash = _excel_legacy_pw_hash(_get_write_lock_password())

        tmp_fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
        os.close(tmp_fd)
        try:
            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                wrote_core = False
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "docProps/core.xml":
                        data = new_core_xml
                        wrote_core = True
                    elif item.filename == "xl/workbook.xml":
                        data = _inject_excel_read_only_lock(data, pw_hash)
                    zout.writestr(item, data)

                if not wrote_core:
                    zout.writestr("docProps/core.xml", new_core_xml)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

    os.replace(tmp_path, xlsx_path)
    return export_id, content_sha256, seal_hmac


# ====================================================================
# EXPORT PROVENANCE LEDGER, SIGNED ZIP COMMENT & AUTO-UNLOCK ENGINE
# ====================================================================
def _format_eat_timestamp(ts: Any) -> str:
    if isinstance(ts, datetime):
        return ts.strftime("%d %b %Y at %H:%M:%S EAT")
    text_val = str(ts or "").strip()
    if not text_val:
        return "UNKNOWN DATE"
    return text_val if "EAT" in text_val.upper() else f"{text_val} EAT"


def _build_confirmatory_statement(
    doc_name: str,
    exporter_fnum: str,
    exporter_name: str,
    exporter_station: Optional[str],
    exporter_region: Optional[str],
    export_path: str,
    exported_at: str,
    source_tag: str = "CONFIRMED SYSTEM ORIGIN",
) -> str:
    unit_parts = [p for p in [exporter_station, exporter_region] if p]
    unit_clause = f", {' / '.join(unit_parts)}" if unit_parts else ""
    return (
        f"{source_tag}: This document ({doc_name}) has been verified and found to have been "
        f"downloaded from the KMP Centralised Security Data Management System through the "
        f"account of {exporter_name} (F/No: {exporter_fnum}{unit_clause}) via {export_path} "
        f"on {exported_at}."
    )


def build_signed_zip_comment(
    current_user: models.Users,
    inner_filename: str,
    inner_sha256: str,
    export_module: str,
    export_path: str,
    exported_at_eat: str,
) -> bytes:
    """
    Produces a compact HMAC-signed ZIP archive comment (readable before decryption)
    so authorized inspectors can auto-unlock and trace KMP AES-256 ZIP exports even
    years later or after database archival.
    """
    claims = {
        "system": "KMP-CSDMS",
        "fnum": str(getattr(current_user, "fnum", "") or "").strip().upper(),
        "rank": str(getattr(current_user, "rank", "") or "").strip().upper(),
        "name": str(getattr(current_user, "name", "") or "").strip().upper(),
        "station": str(getattr(current_user, "station", "") or "").strip().upper(),
        "region": str(getattr(current_user, "region", "") or "").strip().upper(),
        "inner_filename": inner_filename,
        "inner_sha256": inner_sha256,
        "export_module": export_module,
        "export_path": export_path,
        "exported_at_eat": exported_at_eat,
    }
    envelope = {"claims": claims, "hmac_sha256": _compute_hmac(claims)}
    return json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _extract_signed_zip_comment(file_bytes: bytes) -> Optional[Dict[str, Any]]:
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
            raw_comment = zf.comment
        if not raw_comment:
            return None
        envelope = json.loads(raw_comment.decode("utf-8", errors="strict"))
        claims = envelope.get("claims")
        provided_hmac = str(envelope.get("hmac_sha256") or "").strip().lower()
        if not isinstance(claims, dict) or not provided_hmac:
            return None
        expected_hmac = _compute_hmac(claims).lower()
        if not hmac.compare_digest(provided_hmac, expected_hmac):
            return None
        return claims
    except Exception:
        return None


def record_export_provenance(
    db: Session,
    current_user: models.Users,
    inner_bytes: bytes,
    inner_filename: str,
    export_module: str,
    export_path: str,
    outer_bytes: Optional[bytes] = None,
    archive_filename: Optional[str] = None,
) -> Optional[Any]:
    """
    Persists a cryptographic export provenance record in `export_forensic_ledger`
    so the Forensic Verifier can auto-unlock AES-256 ZIPs and trace downloads back
    to the exact officer account, export route, date, and time.
    """
    LedgerModel = getattr(models, "ExportForensicLedger", None)
    if LedgerModel is None or db is None:
        return None

    inner_sha = hashlib.sha256(inner_bytes).hexdigest()
    outer_sha = hashlib.sha256(outer_bytes).hexdigest() if outer_bytes else None
    fnum = str(getattr(current_user, "fnum", "") or "UNKNOWN").strip().upper()
    seal_hmac = _compute_hmac({
        "inner_sha256": inner_sha,
        "outer_sha256": outer_sha or "",
        "fnum": fnum,
        "export_path": export_path,
    })

    try:
        row = LedgerModel(
            outer_sha256=outer_sha,
            inner_sha256=inner_sha,
            archive_filename=archive_filename,
            inner_filename=inner_filename,
            exporter_fnum=fnum,
            exporter_rank=getattr(current_user, "rank", None),
            exporter_name=getattr(current_user, "name", None),
            exporter_station=getattr(current_user, "station", None),
            exporter_region=getattr(current_user, "region", None),
            export_module=export_module,
            export_path=export_path,
            seal_hmac=seal_hmac,
        )
        db.add(row)
        db.commit()
        return row
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        print(f"⚠️ Export Provenance Ledger write skipped: {exc}")
        return None


def _lookup_ledger_by_sha(db: Optional[Session], sha_hex: str) -> Optional[Any]:
    LedgerModel = getattr(models, "ExportForensicLedger", None)
    if LedgerModel is None or db is None or not sha_hex:
        return None
    try:
        return (
            db.query(LedgerModel)
            .filter(
                (LedgerModel.outer_sha256 == sha_hex)
                | (LedgerModel.inner_sha256 == sha_hex)
            )
            .order_by(LedgerModel.id.desc())
            .first()
        )
    except Exception:
        return None


def _provenance_from_ledger(ledger: Any, supplied_password: str, match_source: str) -> Dict[str, Any]:
    ts_str = _format_eat_timestamp(getattr(ledger, "exported_at", None))
    officer_sig = " ".join(
        p for p in [getattr(ledger, "exporter_rank", None), getattr(ledger, "exporter_name", None)] if p
    ).strip() or getattr(ledger, "exporter_fnum", "UNKNOWN")
    fnum = str(getattr(ledger, "exporter_fnum", "") or "").strip().upper()
    station = getattr(ledger, "exporter_station", None)
    region = getattr(ledger, "exporter_region", None)
    export_path = getattr(ledger, "export_path", None) or getattr(ledger, "export_module", "SYSTEM_EXPORT")
    doc_name = getattr(ledger, "inner_filename", None) or getattr(ledger, "archive_filename", None) or "Document"

    return {
        "matched": True,
        "match_source": match_source,
        "auto_password": fnum,
        "auto_unlocked": not bool(supplied_password),
        "exporter_fnum": fnum,
        "exporter_name": officer_sig,
        "exporter_station": station,
        "exporter_region": region,
        "export_module": getattr(ledger, "export_module", None),
        "export_path": export_path,
        "exported_at": ts_str,
        "confirmatory_statement": _build_confirmatory_statement(
            doc_name=doc_name,
            exporter_fnum=fnum,
            exporter_name=officer_sig,
            exporter_station=station,
            exporter_region=region,
            export_path=export_path,
            exported_at=ts_str,
            source_tag="CONFIRMED SYSTEM ORIGIN",
        ),
    }


def _provenance_from_kmp_seal(seal: Dict[str, Any], doc_name: str, supplied_password: str) -> Optional[Dict[str, Any]]:
    downloader = seal.get("original_downloader") or {}
    fnum = str(downloader.get("fnum") or "").strip().upper()
    if not fnum:
        return None
    officer_sig = " ".join(p for p in [downloader.get("rank"), downloader.get("name")] if p).strip() or fnum
    station = downloader.get("station")
    region = downloader.get("region")
    ts_str = _format_eat_timestamp(seal.get("exported_at_eat"))
    export_path = seal.get("export_name") or seal.get("export_id") or "KMP_CSDMS_SEALED_EXPORT"

    return {
        "matched": True,
        "match_source": "CRYPTOGRAPHIC_KMP_SEAL",
        "auto_password": fnum,
        "auto_unlocked": not bool(supplied_password),
        "exporter_fnum": fnum,
        "exporter_name": officer_sig,
        "exporter_station": station,
        "exporter_region": region,
        "export_module": "KMP_SEALED_EXPORT",
        "export_path": export_path,
        "exported_at": ts_str,
        "confirmatory_statement": _build_confirmatory_statement(
            doc_name=doc_name,
            exporter_fnum=fnum,
            exporter_name=officer_sig,
            exporter_station=station,
            exporter_region=region,
            export_path=export_path,
            exported_at=ts_str,
            source_tag="CONFIRMED VIA KMP CRYPTOGRAPHIC SEAL",
        ),
    }


def resolve_provenance_and_password(
    db: Optional[Session],
    logs_db: Optional[Session],
    uploaded_bytes: bytes,
    uploaded_filename: str,
    supplied_password: str = "",
) -> Dict[str, Any]:
    """
    Traces a .zip or raw document back to:
      1. `ExportForensicLedger` (exact SHA-256 match on outer ZIP or inner document),
      2. HMAC-signed ZIP archive comment (readable prior to AES-256 decryption),
      3. `Activity_Logs` fallback (for historical exports created before the ledger).
    Returns candidate password (`exporter_fnum`) and official confirmatory statement.
    """
    clean_pwd = (supplied_password or "").strip()
    clean_name = os.path.basename((uploaded_filename or "").replace("\\", "/")).strip()
    file_sha = hashlib.sha256(uploaded_bytes or b"").hexdigest()

    # 1. Exact cryptographic match in ExportForensicLedger
    ledger = _lookup_ledger_by_sha(db, file_sha)
    if ledger:
        return _provenance_from_ledger(ledger, clean_pwd, "EXPORT_FORENSIC_LEDGER")

    # 2. HMAC-signed ZIP comment (works even if DB record was archived/pruned)
    if uploaded_bytes and (uploaded_bytes[:4] in ZIP_MAGICS or zipfile.is_zipfile(io.BytesIO(uploaded_bytes))):
        zip_claims = _extract_signed_zip_comment(uploaded_bytes)
        if zip_claims and zip_claims.get("fnum"):
            fnum = str(zip_claims["fnum"]).strip().upper()
            officer_sig = " ".join(p for p in [zip_claims.get("rank"), zip_claims.get("name")] if p).strip() or fnum
            station = zip_claims.get("station") or None
            region = zip_claims.get("region") or None
            export_path = zip_claims.get("export_path") or zip_claims.get("export_module") or "KMP_ZIP_EXPORT"
            ts_str = _format_eat_timestamp(zip_claims.get("exported_at_eat"))
            doc_name = zip_claims.get("inner_filename") or clean_name or "Archive"
            return {
                "matched": True,
                "match_source": "SIGNED_ZIP_COMMENT",
                "auto_password": fnum,
                "auto_unlocked": not bool(clean_pwd),
                "exporter_fnum": fnum,
                "exporter_name": officer_sig,
                "exporter_station": station,
                "exporter_region": region,
                "export_module": zip_claims.get("export_module"),
                "export_path": export_path,
                "exported_at": ts_str,
                "confirmatory_statement": _build_confirmatory_statement(
                    doc_name=doc_name,
                    exporter_fnum=fnum,
                    exporter_name=officer_sig,
                    exporter_station=station,
                    exporter_region=region,
                    export_path=export_path,
                    exported_at=ts_str,
                    source_tag="CONFIRMED SYSTEM ORIGIN",
                ),
            }

    # 3. Fallback for historical exports: match filename or SD Ref in Activity_Logs
    if logs_db is not None and clean_name:
        try:
            stem = os.path.splitext(clean_name)[0]
            sd_match = re.search(r"SD[_\s-]*REF[_\s-]*(\d+[_\s/-]+\d+[_\s/-]+\d+)", stem, flags=re.IGNORECASE)
            search_tokens = [clean_name, stem]
            if sd_match:
                raw_sd = sd_match.group(1)
                search_tokens.append(raw_sd.replace("_", "/"))
                search_tokens.append(raw_sd)

            log_match = None
            for tok in search_tokens:
                if not tok or len(tok) < 5:
                    continue
                log_match = (
                    logs_db.query(models.Activity_Logs)
                    .filter(
                        models.Activity_Logs.details.ilike(f"%{tok}%"),
                        models.Activity_Logs.fnum.isnot(None),
                        func.upper(models.Activity_Logs.fnum).notin_(["SYSTEM", "SYSTEM_AUTO"]),
                    )
                    .order_by(models.Activity_Logs.id.desc())
                    .first()
                )
                if log_match:
                    break

            if log_match and log_match.fnum:
                fnum = str(log_match.fnum).strip().upper()
                exporter = None
                if db is not None:
                    exporter = (
                        db.query(models.Users)
                        .filter(func.trim(func.upper(models.Users.fnum)) == fnum)
                        .first()
                    )
                officer_sig = (
                    f"{getattr(exporter, 'rank', '') or ''} {getattr(exporter, 'name', '') or ''}".strip()
                    if exporter
                    else fnum
                )
                station = getattr(exporter, "station", None)
                region = getattr(exporter, "region", None)
                ts_str = _format_eat_timestamp(log_match.created_at)

                route_match = re.search(r"Route:\s*([^\s|]+)", str(log_match.details or ""))
                export_path = route_match.group(1) if route_match else (log_match.module or "AUDIT_TRAIL_MATCH")

                return {
                    "matched": True,
                    "match_source": "AUDIT_LOG_TRAIL",
                    "auto_password": fnum,
                    "auto_unlocked": not bool(clean_pwd),
                    "exporter_fnum": fnum,
                    "exporter_name": officer_sig,
                    "exporter_station": station,
                    "exporter_region": region,
                    "export_module": log_match.module,
                    "export_path": export_path,
                    "exported_at": ts_str,
                    "confirmatory_statement": _build_confirmatory_statement(
                        doc_name=clean_name,
                        exporter_fnum=fnum,
                        exporter_name=officer_sig,
                        exporter_station=station,
                        exporter_region=region,
                        export_path=export_path,
                        exported_at=ts_str,
                        source_tag="CONFIRMED VIA AUDIT TRAIL",
                    ),
                }
        except Exception as exc:
            print(f"⚠️ Provenance audit-log lookup warning: {exc}")

    return {
        "matched": False,
        "match_source": None,
        "auto_password": clean_pwd or None,
        "auto_unlocked": False,
        "confirmatory_statement": None,
    }


# ====================================================================
# KMP-CSDMS .XLSX SEAL VERIFIER (INTERNAL HELPER)
# ====================================================================
def _verify_kmp_xlsx_seal(file_bytes: bytes) -> Dict[str, Any]:
    """
    Verifies KMP-CSDMS HMAC metadata seal and worksheet SHA-256 on an Excel OOXML workbook
    (works even when the workbook was deliberately saved with a spoofed extension like .docx or .pdf).
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(file_bytes), "r")
    except zipfile.BadZipFile:
        return {
            "verdict": "INVALID_FILE",
            "is_authentic_system_export": False,
            "metadata_status": "UNREADABLE",
            "detail": "File is not a valid .xlsx Excel archive.",
        }

    with zf:
        if "docProps/core.xml" not in zf.namelist():
            return {
                "verdict": "TAMPERED_METADATA_MISSING",
                "is_authentic_system_export": False,
                "metadata_status": "EDITED_OR_STRIPPED",
                "detail": "File Info metadata (docProps/core.xml) was stripped from this workbook.",
            }

        core_raw = zf.read("docProps/core.xml")
        if re.search(rb"<!(?:DOCTYPE|ENTITY)\b", core_raw, flags=re.IGNORECASE):
            return {
                "verdict": "TAMPERED_METADATA_EDITED",
                "is_authentic_system_export": False,
                "metadata_status": "SUSPICIOUS_XML_DTD",
                "detail": "Rejected unsafe DTD/ENTITY declaration inside docProps/core.xml.",
            }

        props = DocumentProperties.from_tree(fromstring(core_raw))
        actual_content_sha256 = _hash_workbook_content(zf)

    live_file_info = {
        "creator": props.creator or "",
        "lastModifiedBy": props.lastModifiedBy or "",
        "title": props.title or "",
        "subject": props.subject or "",
        "category": props.category or "",
        "keywords": props.keywords or "",
        "identifier": props.identifier or "",
        "contentStatus": props.contentStatus or "",
    }

    try:
        envelope = json.loads(props.description or "")
        claims = envelope["claims"]
        provided_hmac = str(envelope["hmac_sha256"]).strip().lower()
    except Exception:
        return {
            "verdict": "TAMPERED_METADATA_EDITED",
            "is_authentic_system_export": False,
            "metadata_status": "EDITED_OR_NOT_SYSTEM_GENERATED",
            "detail": "Forensic seal inside File Info Comments is missing, overwritten, or not generated by KMP-CSDMS.",
            "current_file_info": live_file_info,
        }

    expected_hmac = _compute_hmac(claims).lower()
    if not hmac.compare_digest(provided_hmac, expected_hmac):
        return {
            "verdict": "TAMPERED_SEAL_BROKEN",
            "is_authentic_system_export": False,
            "metadata_status": "METADATA_FORGED_OR_EDITED",
            "detail": "Cryptographic HMAC seal failed. Someone edited the metadata JSON inside File Info.",
            "claimed_export_id": claims.get("export_id"),
            "current_file_info": live_file_info,
        }

    tampered_metadata_fields = []
    signed_file_info = claims.get("file_info") or {}
    for field_name, expected_val in signed_file_info.items():
        actual_val = live_file_info.get(field_name, "")
        if actual_val != expected_val:
            tampered_metadata_fields.append({
                "field": field_name,
                "expected_system_value": expected_val,
                "current_tampered_value": actual_val,
            })

    if props.created and props.modified and abs((props.modified - props.created).total_seconds()) > 5:
        tampered_metadata_fields.append({
            "field": "modified_timestamp",
            "expected_system_value": props.created.isoformat(),
            "current_tampered_value": props.modified.isoformat(),
        })

    data_edited = actual_content_sha256 != claims.get("content_sha256")
    metadata_edited = len(tampered_metadata_fields) > 0

    if not metadata_edited and not data_edited:
        verdict = "AUTHENTIC_AUTOMATIC_SYSTEM_EXPORT"
        metadata_status = "AUTOMATIC_UNMODIFIED"
        detail = "Cryptographic HMAC seal and worksheet SHA-256 verified intact."
    elif metadata_edited and data_edited:
        verdict = "TAMPERED_METADATA_AND_DATA_EDITED"
        metadata_status = "EDITED"
        detail = "Both File Info metadata and worksheet data were modified after export."
    elif metadata_edited:
        verdict = "TAMPERED_METADATA_EDITED"
        metadata_status = "EDITED"
        detail = "File Info metadata fields were modified after export."
    else:
        verdict = "TAMPERED_WORKSHEET_DATA_EDITED"
        metadata_status = "AUTOMATIC_METADATA_BUT_DATA_MODIFIED"
        detail = "Worksheet data was modified after export (content SHA-256 mismatch)."

    return {
        "verdict": verdict,
        "is_authentic_system_export": (not metadata_edited and not data_edited),
        "metadata_status": metadata_status,
        "detail": detail,
        "metadata_edited": metadata_edited,
        "data_edited": data_edited,
        "export_id": claims.get("export_id"),
        "export_name": claims.get("export_name"),
        "exported_at_eat": claims.get("exported_at_eat"),
        "original_downloader": claims.get("downloader"),
        "tampered_metadata_fields": tampered_metadata_fields,
        "seal_hmac_prefix": expected_hmac[:16],
        "current_file_info": live_file_info,
    }


# ====================================================================
# UNIVERSAL DOCUMENT & ZIPPED-FOLDER FORENSIC INSPECTOR
# ====================================================================
def _max_severity(current: str, candidate: str) -> str:
    return candidate if SEVERITY_RANK.get(candidate, 0) > SEVERITY_RANK.get(current, 0) else current


def _has_path_traversal(entry_name: str) -> bool:
    norm = (entry_name or "").replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return True
    return ".." in norm.split("/")


def _is_os_junk_entry(entry_name: str) -> bool:
    norm = (entry_name or "").replace("\\", "/").lstrip("./")
    parts = [p.lower() for p in norm.split("/") if p]
    if not parts:
        return True
    return parts[0] == "__macosx" or parts[-1] in IGNORED_OS_METADATA_NAMES


def _format_zip_timestamp(dt_tuple: Tuple[int, ...]) -> str:
    try:
        y, m, d, hh, mm, ss = dt_tuple[:6]
        return f"{y:04d}-{m:02d}-{d:02d} {hh:02d}:{mm:02d}:{ss:02d}"
    except Exception:
        return ""


def _safe_parse_xml(xml_bytes: bytes) -> Optional[ET.Element]:
    if not xml_bytes or len(xml_bytes) > MAX_XML_ENTRY_BYTES:
        return None
    if re.search(rb"<!(?:DOCTYPE|ENTITY)\b", xml_bytes, flags=re.IGNORECASE):
        return None
    try:
        return ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None


def _extract_ooxml_docprops(zf: Any, name_map: Dict[str, Any]) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    for prop_key, label in (("docprops/core.xml", "core"), ("docprops/app.xml", "app")):
        info = name_map.get(prop_key)
        if not info or info.file_size > MAX_XML_ENTRY_BYTES or (info.flag_bits & 0x1):
            continue
        try:
            with zf.open(info, "r") as fh:
                raw = fh.read(MAX_XML_ENTRY_BYTES + 1)
            root = _safe_parse_xml(raw)
            if root is None:
                continue
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                val = (elem.text or "").strip()
                if not val:
                    continue
                if label == "core" and tag in {
                    "title", "subject", "creator", "keywords", "lastModifiedBy",
                    "revision", "created", "modified", "description", "category",
                    "identifier", "contentStatus",
                }:
                    meta[tag] = val
                elif label == "app" and tag in {
                    "Application", "AppVersion", "Company", "Pages",
                    "Words", "Slides", "TotalTime",
                }:
                    meta[tag] = val
        except Exception:
            continue
    return meta


def _open_zip_reader(raw_bytes: bytes):
    buf = io.BytesIO(raw_bytes)
    if pyzipper is not None:
        return pyzipper.AESZipFile(buf, "r")
    return zipfile.ZipFile(buf, "r")


def _simple_res(fmt: str, label: str, exts: Set[str], findings: List[str]) -> Dict[str, Any]:
    return {
        "detected_format": fmt,
        "detected_label": label,
        "expected_extensions": exts,
        "has_macros": False,
        "is_encrypted": False,
        "is_archive": False,
        "archive_summary": None,
        "archive_entries": [],
        "metadata": {},
        "findings": findings,
    }


def _inspect_ole2_container(raw_bytes: bytes) -> Dict[str, Any]:
    result = _simple_res(
        "OLE2_GENERIC",
        "Legacy Office / OLE2 Compound Document",
        {".doc", ".xls", ".ppt", ".msg"},
        [],
    )

    if olefile is not None:
        try:
            with olefile.OleFileIO(io.BytesIO(raw_bytes)) as ole:
                streams = ["/".join(s) for s in ole.listdir(streams=True, storages=True)]
                streams_lower = {s.lower() for s in streams}

                if any("vba" in s or "macros" in s for s in streams_lower):
                    result["has_macros"] = True
                    result["findings"].append("Contains embedded legacy VBA Macro streams.")

                if "encryptedpackage" in streams_lower and "encryptioninfo" in streams_lower:
                    result["detected_format"] = "ENCRYPTED_OOXML"
                    result["detected_label"] = "Password-Protected Office OOXML Document (OLE2 Wrapper)"
                    result["expected_extensions"] = {
                        ".docx", ".docm", ".xlsx", ".xlsm", ".xlsb", ".pptx", ".pptm", ".ppsx",
                    }
                    result["is_encrypted"] = True
                    result["findings"].append("Modern Office file is password-encrypted; internal type cannot be confirmed without password.")
                    return result

                if "worddocument" in streams_lower:
                    result["detected_format"] = "DOC_LEGACY"
                    result["detected_label"] = "Legacy Microsoft Word Document (.doc)"
                    result["expected_extensions"] = {".doc", ".dot"}
                elif "workbook" in streams_lower or "book" in streams_lower:
                    result["detected_format"] = "XLS_LEGACY"
                    result["detected_label"] = "Legacy Microsoft Excel Workbook (.xls)"
                    result["expected_extensions"] = {".xls", ".xlt"}
                elif "powerpoint document" in streams_lower:
                    result["detected_format"] = "PPT_LEGACY"
                    result["detected_label"] = "Legacy Microsoft PowerPoint Presentation (.ppt)"
                    result["expected_extensions"] = {".ppt", ".pot", ".pps"}

                try:
                    ole_meta = ole.get_metadata()
                    for field in ("author", "last_saved_by", "creating_application", "title", "subject", "create_time", "last_saved_time"):
                        val = getattr(ole_meta, field, None)
                        if val is not None:
                            result["metadata"][field] = val.decode("utf-8", errors="ignore") if isinstance(val, bytes) else str(val)
                except Exception:
                    pass
                return result
        except Exception as exc:
            result["findings"].append(f"OLE2 container inspection error: {exc}")
            return result

    # Pure-stdlib UTF-16LE directory signature fallback if olefile is not installed
    if "_VBA_PROJECT".encode("utf-16le") in raw_bytes or "Macros".encode("utf-16le") in raw_bytes:
        result["has_macros"] = True
        result["findings"].append("Detected legacy VBA macro stream markers inside OLE2 container.")

    if "EncryptedPackage".encode("utf-16le") in raw_bytes:
        result["detected_format"] = "ENCRYPTED_OOXML"
        result["detected_label"] = "Password-Protected Office OOXML Document (OLE2 Wrapper)"
        result["expected_extensions"] = {".docx", ".docm", ".xlsx", ".xlsm", ".xlsb", ".pptx", ".pptm", ".ppsx"}
        result["is_encrypted"] = True
    elif "WordDocument".encode("utf-16le") in raw_bytes:
        result["detected_format"] = "DOC_LEGACY"
        result["detected_label"] = "Legacy Microsoft Word Document (.doc)"
        result["expected_extensions"] = {".doc", ".dot"}
    elif "Workbook".encode("utf-16le") in raw_bytes or "Book".encode("utf-16le") in raw_bytes:
        result["detected_format"] = "XLS_LEGACY"
        result["detected_label"] = "Legacy Microsoft Excel Workbook (.xls)"
        result["expected_extensions"] = {".xls", ".xlt"}
    elif "PowerPoint Document".encode("utf-16le") in raw_bytes:
        result["detected_format"] = "PPT_LEGACY"
        result["detected_label"] = "Legacy Microsoft PowerPoint Presentation (.ppt)"
        result["expected_extensions"] = {".ppt", ".pot", ".pps"}
    return result


def _inspect_pdf(raw_bytes: bytes, pdf_offset: int) -> Dict[str, Any]:
    result = _simple_res("PDF", "PDF Document (.pdf)", {".pdf"}, [])
    if pdf_offset > 0:
        result["findings"].append(
            f"%PDF- header found at byte offset {pdf_offset} (possible prepended bytes or polyglot file)."
        )

    ver_match = re.search(rb"%PDF-(\d\.\d)", raw_bytes[pdf_offset : pdf_offset + 16])
    if ver_match:
        result["metadata"]["pdf_version"] = ver_match.group(1).decode("ascii", errors="ignore")

    if re.search(rb"/Encrypt\b", raw_bytes):
        result["is_encrypted"] = True
        result["findings"].append("PDF contains /Encrypt dictionary (password-protected / encrypted PDF).")

    if re.search(rb"/(?:JavaScript|JS|OpenAction|Launch|EmbeddedFile)\b", raw_bytes):
        result["findings"].append("PDF contains active objects (/JavaScript, /OpenAction, /Launch, or /EmbeddedFile).")

    if PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            result["metadata"]["pages"] = len(reader.pages)
            result["is_encrypted"] = bool(reader.is_encrypted)
            if not reader.is_encrypted and reader.metadata:
                for k, v in reader.metadata.items():
                    if v is not None:
                        result["metadata"][str(k).lstrip("/")] = str(v)
        except Exception as exc:
            result["findings"].append(f"PDF metadata note: {exc}")
    return result


def _inspect_text_format(raw_bytes: bytes) -> Optional[Dict[str, Any]]:
    sample = raw_bytes[:65536]
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = sample.decode("utf-16", errors="strict")
        except UnicodeDecodeError:
            return None
    else:
        if b"\x00" in sample:
            return None
        try:
            text = sample.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError:
            return None

    if not text.strip():
        return None
    printable_ratio = sum(ch.isprintable() or ch in "\r\n\t" for ch in text) / max(len(text), 1)
    if printable_ratio < 0.85:
        return None

    stripped = text.lstrip()
    low = stripped[:4096].lower()

    if low.startswith("<?php"):
        return _simple_res("SCRIPT_PHP", "PHP Script (.php)", {".php"}, ["Executable PHP script header detected."])
    if low.startswith("#!"):
        return _simple_res("SCRIPT_SHELL", "Shell / Executable Script", {".sh", ".py", ".pl"}, ["File begins with a shebang (#!) executable script header."])
    if "urn:schemas-microsoft-com:office:spreadsheet" in low:
        return _simple_res("EXCEL_2003_XML", "Excel 2003 XML Spreadsheet (.xml/.xls)", {".xml", ".xls"}, ["Detected Excel 2003 SpreadsheetML XML (often saved with .xls extension)."])
    if "schemas.microsoft.com/office/word/2003/wordml" in low:
        return _simple_res("WORD_2003_XML", "Word 2003 XML Document (.xml/.doc)", {".xml", ".doc"}, ["Detected Word 2003 WordprocessingML XML."])
    if low.startswith("<!doctype html") or low.startswith("<html") or "<table" in low[:512]:
        return _simple_res("HTML", "HTML Document (.html)", {".html", ".htm", ".xls", ".doc"}, ["HTML content detected (note: some tools export HTML tables named .xls/.doc)."])
    if low.startswith("<?xml"):
        return _simple_res("XML", "XML Document (.xml)", {".xml"}, [])
    if stripped.startswith(("{", "[")) and stripped.rstrip().endswith(("}", "]")):
        return _simple_res("JSON", "JSON Data File (.json)", {".json"}, [])

    lines = [ln for ln in text.splitlines()[:10] if ln.strip()]
    if len(lines) >= 2 and all("," in ln for ln in lines[:5]):
        return _simple_res("CSV", "CSV Delimited Text (.csv)", {".csv", ".txt"}, [])
    if len(lines) >= 2 and all("\t" in ln for ln in lines[:5]):
        return _simple_res("TSV", "TSV Tab-Delimited Text (.tsv/.txt)", {".tsv", ".txt"}, [])
    return _simple_res("TXT", "Plain Text Document (.txt)", {".txt", ".csv", ".log", ".md"}, [])


def _inspect_zip_members(
    zf: Any,
    zip_password: str,
    depth: int,
    parent_prefix: str,
) -> Dict[str, Any]:
    """Safely unpacks and inspects every file inside a zipped folder in memory."""
    pwd_bytes = zip_password.encode("utf-8") if zip_password else None
    if pwd_bytes:
        try:
            zf.setpassword(pwd_bytes)
        except Exception:
            pass

    infos = [i for i in zf.infolist() if not i.is_dir() and not str(i.filename).endswith("/")]
    entries: List[Dict[str, Any]] = []
    archive_findings: List[str] = []

    summary = {
        "total_files": len(infos),
        "inspected_files": 0,
        "skipped_files": 0,
        "os_junk_skipped": 0,
        "authentic_kmp_exports": 0,
        "tampered_kmp_exports": 0,
        "spoofed_count": 0,
        "macro_count": 0,
        "encrypted_count": 0,
        "executable_count": 0,
        "password_required_count": 0,
        "invalid_password": False,
        "aes_encryption_detected": False,
        "path_traversal_detected": False,
        "worst_severity": "LOW",
    }

    if len(infos) > MAX_ZIP_ENTRIES:
        archive_findings.append(
            f"Archive holds {len(infos)} files; forensic scan capped at the first {MAX_ZIP_ENTRIES} entries."
        )

    total_read_bytes = 0

    for info in infos[:MAX_ZIP_ENTRIES]:
        raw_entry_name = str(info.filename or "")
        full_archive_path = f"{parent_prefix}{raw_entry_name}"
        base_name = os.path.basename(raw_entry_name.replace("\\", "/")) or raw_entry_name
        _, decl_ext = os.path.splitext(base_name)
        decl_ext = decl_ext.lower() or "(none)"

        is_entry_enc = bool((info.flag_bits & 0x1) or info.compress_type == 99)
        if info.compress_type == 99:
            summary["aes_encryption_detected"] = True

        if _is_os_junk_entry(raw_entry_name):
            summary["os_junk_skipped"] += 1
            continue

        if _has_path_traversal(raw_entry_name):
            summary["path_traversal_detected"] = True
            summary["worst_severity"] = _max_severity(summary["worst_severity"], "HIGH")
            archive_findings.append(f"Suspicious path traversal filename inside archive: '{raw_entry_name}'.")

        if is_entry_enc and not pwd_bytes:
            summary["encrypted_count"] += 1
            summary["password_required_count"] += 1
            summary["skipped_files"] += 1
            summary["worst_severity"] = _max_severity(summary["worst_severity"], "MEDIUM")
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": info.file_size,
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "LOCKED_ENCRYPTED_ENTRY",
                "detected_label": "Encrypted entry (enter password to inspect)",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": True,
                "is_authentic_system_export": False,
                "severity": "MEDIUM",
                "verdict": "LOCKED_PASSWORD_REQUIRED",
                "findings": [
                    "Entry is encrypted (AES-256 / ZipCrypto). Enter the archive password (e.g., Force Number for KMP exports)."
                ],
                "metadata": {},
            })
            continue

        if info.compress_type == 99 and pyzipper is None:
            summary["encrypted_count"] += 1
            summary["skipped_files"] += 1
            summary["worst_severity"] = _max_severity(summary["worst_severity"], "MEDIUM")
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": info.file_size,
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "AES_ZIP_UNSUPPORTED",
                "detected_label": "AES-256 encrypted entry (install pyzipper)",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": True,
                "is_authentic_system_export": False,
                "severity": "MEDIUM",
                "verdict": "AES_LIBRARY_MISSING",
                "findings": ["Install 'pyzipper' on the backend to inspect AES-256 encrypted ZIP entries."],
                "metadata": {},
            })
            continue

        if info.file_size > MAX_MEMBER_UNCOMPRESSED_BYTES:
            summary["skipped_files"] += 1
            summary["worst_severity"] = _max_severity(summary["worst_severity"], "HIGH")
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": info.file_size,
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "OVERSIZED_ENTRY",
                "detected_label": "Skipped (exceeds 25 MB per-file limit)",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": is_entry_enc,
                "is_authentic_system_export": False,
                "severity": "HIGH",
                "verdict": "SKIPPED_SIZE_LIMIT",
                "findings": ["Uncompressed file size exceeds the 25 MB in-memory forensic cap."],
                "metadata": {},
            })
            continue

        if (
            info.compress_size > 0
            and info.file_size > 1024 * 1024
            and (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO
        ):
            summary["skipped_files"] += 1
            summary["worst_severity"] = _max_severity(summary["worst_severity"], "CRITICAL")
            archive_findings.append(
                f"Compression anomaly (possible zip bomb) on '{raw_entry_name}' "
                f"({info.file_size} / {info.compress_size} bytes)."
            )
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": info.file_size,
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "SUSPICIOUS_COMPRESSION",
                "detected_label": "Skipped (possible zip-bomb ratio)",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": is_entry_enc,
                "is_authentic_system_export": False,
                "severity": "CRITICAL",
                "verdict": "SKIPPED_ZIP_BOMB_GUARD",
                "findings": [f"Compression ratio exceeded {MAX_COMPRESSION_RATIO}:1 threshold."],
                "metadata": {},
            })
            continue

        if total_read_bytes + info.file_size > MAX_TOTAL_UNCOMPRESSED_BYTES:
            summary["skipped_files"] += 1
            archive_findings.append(
                f"Cumulative archive read cap ({MAX_TOTAL_UNCOMPRESSED_BYTES // (1024 * 1024)} MB) reached; remaining files skipped."
            )
            break

        try:
            with zf.open(info, "r", pwd=pwd_bytes if is_entry_enc else None) as member_fh:
                member_bytes = member_fh.read(MAX_MEMBER_UNCOMPRESSED_BYTES + 1)
        except RuntimeError as rt_err:
            err_msg = str(rt_err).lower()
            summary["skipped_files"] += 1
            if "password" in err_msg:
                summary["invalid_password"] = True
                summary["worst_severity"] = _max_severity(summary["worst_severity"], "MEDIUM")
                entries.append({
                    "archive_path": full_archive_path,
                    "filename": base_name,
                    "declared_extension": decl_ext,
                    "size_bytes": info.file_size,
                    "compressed_size_bytes": info.compress_size,
                    "zip_modified_at": _format_zip_timestamp(info.date_time),
                    "detected_format": "LOCKED_ENCRYPTED_ENTRY",
                    "detected_label": "Incorrect password for encrypted entry",
                    "spoofing_detected": False,
                    "has_macros": False,
                    "is_encrypted": True,
                    "is_authentic_system_export": False,
                    "severity": "MEDIUM",
                    "verdict": "INVALID_PASSWORD",
                    "findings": ["Provided password did not decrypt this archive entry."],
                    "metadata": {},
                })
                continue
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": info.file_size,
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "UNREADABLE_ENTRY",
                "detected_label": "Unreadable ZIP Entry",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": is_entry_enc,
                "is_authentic_system_export": False,
                "severity": "MEDIUM",
                "verdict": "READ_ERROR",
                "findings": [f"Could not read entry: {rt_err}"],
                "metadata": {},
            })
            continue
        except Exception as read_err:
            summary["skipped_files"] += 1
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": info.file_size,
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "UNREADABLE_ENTRY",
                "detected_label": "Unreadable ZIP Entry",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": is_entry_enc,
                "is_authentic_system_export": False,
                "severity": "MEDIUM",
                "verdict": "READ_ERROR",
                "findings": [f"Entry extraction error: {read_err}"],
                "metadata": {},
            })
            continue

        if len(member_bytes) > MAX_MEMBER_UNCOMPRESSED_BYTES:
            summary["skipped_files"] += 1
            summary["worst_severity"] = _max_severity(summary["worst_severity"], "HIGH")
            entries.append({
                "archive_path": full_archive_path,
                "filename": base_name,
                "declared_extension": decl_ext,
                "size_bytes": len(member_bytes),
                "compressed_size_bytes": info.compress_size,
                "zip_modified_at": _format_zip_timestamp(info.date_time),
                "detected_format": "OVERSIZED_ENTRY",
                "detected_label": "Decompressed payload exceeded 25 MB limit",
                "spoofing_detected": False,
                "has_macros": False,
                "is_encrypted": is_entry_enc,
                "is_authentic_system_export": False,
                "severity": "HIGH",
                "verdict": "SKIPPED_SIZE_LIMIT",
                "findings": ["Actual decompressed size exceeded 25 MB limit."],
                "metadata": {},
            })
            continue

        total_read_bytes += len(member_bytes)
        member_report = verify_document_integrity(
            file_bytes=member_bytes,
            filename=base_name,
            declared_mime="",
            zip_password=zip_password,
            _depth=depth + 1,
            _archive_prefix=f"{full_archive_path} :: ",
        )
        member_report["archive_path"] = full_archive_path
        member_report["compressed_size_bytes"] = info.compress_size
        member_report["zip_modified_at"] = _format_zip_timestamp(info.date_time)
        if is_entry_enc:
            member_report["is_encrypted"] = True

        summary["inspected_files"] += 1
        if member_report.get("is_authentic_system_export"):
            summary["authentic_kmp_exports"] += 1
        elif member_report.get("kmp_seal_report") and str(member_report["kmp_seal_report"].get("verdict", "")).startswith("TAMPERED_"):
            summary["tampered_kmp_exports"] += 1
        if member_report.get("spoofing_detected"):
            summary["spoofed_count"] += 1
        if member_report.get("has_macros"):
            summary["macro_count"] += 1
        if member_report.get("is_encrypted"):
            summary["encrypted_count"] += 1
        if member_report.get("detected_format") in DANGEROUS_FORMATS:
            summary["executable_count"] += 1
        summary["worst_severity"] = _max_severity(summary["worst_severity"], member_report.get("severity", "LOW"))

        entries.append(member_report)

    if len(infos) > MAX_ZIP_ENTRIES:
        summary["skipped_files"] += len(infos) - MAX_ZIP_ENTRIES

    return {
        "summary": summary,
        "entries": entries,
        "findings": archive_findings,
    }


def _inspect_zip_container(
    raw_bytes: bytes,
    zip_password: str,
    depth: int,
    archive_prefix: str,
) -> Dict[str, Any]:
    result = _simple_res("ZIP_ARCHIVE", "ZIP Archive (.zip)", {".zip"}, [])
    try:
        with _open_zip_reader(raw_bytes) as zf:
            infos = zf.infolist()
            name_map: Dict[str, Any] = {}
            for info in infos:
                norm_name = info.filename.replace("\\", "/").lstrip("./").lower()
                name_map[norm_name] = info
                if (info.flag_bits & 0x1) or info.compress_type == 99:
                    result["is_encrypted"] = True

            names = set(name_map.keys())
            result["metadata"]["archive_entries_count"] = len(infos)

            if any(n.endswith("vbaproject.bin") for n in names):
                result["has_macros"] = True
                result["findings"].append("Contains embedded VBA macro binary (vbaProject.bin).")

            content_types_text = ""
            ct_info = name_map.get("[content_types].xml")
            if ct_info and ct_info.file_size <= MAX_XML_ENTRY_BYTES and not (ct_info.flag_bits & 0x1):
                try:
                    with zf.open(ct_info, "r") as fh:
                        content_types_text = fh.read(MAX_XML_ENTRY_BYTES).decode("utf-8", errors="ignore").lower()
                except Exception:
                    pass

            # 1. Word OOXML (.docx, .docm, .dotx, .dotm)
            if "word/document.xml" in names or any(n.startswith("word/") for n in names):
                is_template = "wordprocessingml.template" in content_types_text
                if result["has_macros"]:
                    result["detected_format"] = "DOTM" if is_template else "DOCM"
                    result["detected_label"] = "Microsoft Word Macro-Enabled Document (.docm)"
                    result["expected_extensions"] = {".dotm"} if is_template else {".docm"}
                else:
                    result["detected_format"] = "DOTX" if is_template else "DOCX"
                    result["detected_label"] = "Microsoft Word Template (.dotx)" if is_template else "Microsoft Word Document (.docx)"
                    result["expected_extensions"] = {".dotx"} if is_template else {".docx"}
                result["metadata"].update(_extract_ooxml_docprops(zf, name_map))
                if "word/settings.xml" in names:
                    s_info = name_map["word/settings.xml"]
                    if s_info.file_size <= MAX_XML_ENTRY_BYTES and not (s_info.flag_bits & 0x1):
                        try:
                            if b"trackRevisions" in zf.open(s_info, "r").read(MAX_XML_ENTRY_BYTES):
                                result["findings"].append("Track Changes flag (<w:trackRevisions>) is enabled in Word settings.")
                        except Exception:
                            pass
                return result

            # 2. Excel OOXML / Binary Workbook (.xlsx, .xlsm, .xlsb, .xltx)
            if "xl/workbook.bin" in names:
                result["detected_format"] = "XLSB"
                result["detected_label"] = "Microsoft Excel Binary Workbook (.xlsb)"
                result["expected_extensions"] = {".xlsb"}
                result["metadata"].update(_extract_ooxml_docprops(zf, name_map))
                return result

            if "xl/workbook.xml" in names or any(n.startswith("xl/") for n in names):
                is_template = "spreadsheetml.template" in content_types_text
                if result["has_macros"]:
                    result["detected_format"] = "XLTM" if is_template else "XLSM"
                    result["detected_label"] = "Microsoft Excel Macro-Enabled Workbook (.xlsm)"
                    result["expected_extensions"] = {".xltm"} if is_template else {".xlsm"}
                else:
                    result["detected_format"] = "XLTX" if is_template else "XLSX"
                    result["detected_label"] = "Microsoft Excel Template (.xltx)" if is_template else "Microsoft Excel Workbook (.xlsx)"
                    result["expected_extensions"] = {".xltx"} if is_template else {".xlsx"}
                result["metadata"].update(_extract_ooxml_docprops(zf, name_map))
                return result

            # 3. PowerPoint OOXML (.pptx, .pptm, .ppsx, .potx)
            if "ppt/presentation.xml" in names or any(n.startswith("ppt/") for n in names):
                is_show = "presentationml.slideshow" in content_types_text
                is_template = "presentationml.template" in content_types_text
                if result["has_macros"]:
                    result["detected_format"] = "PPTM"
                    result["detected_label"] = "Microsoft PowerPoint Macro-Enabled Presentation (.pptm)"
                    result["expected_extensions"] = {".pptm", ".ppsm", ".potm"}
                elif is_show:
                    result["detected_format"] = "PPSX"
                    result["detected_label"] = "Microsoft PowerPoint Slideshow (.ppsx)"
                    result["expected_extensions"] = {".ppsx"}
                elif is_template:
                    result["detected_format"] = "POTX"
                    result["detected_label"] = "Microsoft PowerPoint Template (.potx)"
                    result["expected_extensions"] = {".potx"}
                else:
                    result["detected_format"] = "PPTX"
                    result["detected_label"] = "Microsoft PowerPoint Presentation (.pptx)"
                    result["expected_extensions"] = {".pptx"}
                result["metadata"].update(_extract_ooxml_docprops(zf, name_map))
                return result

            # 4. OpenDocument (.odt, .ods, .odp, .odg)
            mt_info = name_map.get("mimetype")
            if mt_info and mt_info.file_size <= 256 and not (mt_info.flag_bits & 0x1):
                mime_str = zf.open(mt_info, "r").read(256).decode("utf-8", errors="ignore").strip().lower()
                if mime_str in ODF_MIME_MAP:
                    fmt, lbl, exts = ODF_MIME_MAP[mime_str]
                    result["detected_format"] = fmt
                    result["detected_label"] = lbl
                    result["expected_extensions"] = exts
                    return result

            # 5. Genuine Zipped Folder (Plain or AES-256 Encrypted)
            result["is_archive"] = True
            if result["is_encrypted"]:
                result["findings"].append(
                    "ZIP archive contains encrypted entries (e.g., KMP AES-256 Force-Number-keyed export)."
                )

            if depth >= MAX_NESTED_DEPTH:
                result["findings"].append(
                    f"Nested archive depth limit ({MAX_NESTED_DEPTH}) reached; inner contents were not unpacked."
                )
                return result

            scan = _inspect_zip_members(
                zf=zf,
                zip_password=zip_password,
                depth=depth,
                parent_prefix=archive_prefix,
            )
            result["archive_summary"] = scan["summary"]
            result["archive_entries"] = scan["entries"]
            result["findings"].extend(scan["findings"])
            if scan["summary"]["macro_count"] > 0:
                result["has_macros"] = True
            return result

    except zipfile.BadZipFile:
        result["detected_format"] = "CORRUPT_ZIP"
        result["detected_label"] = "Corrupted or Truncated ZIP/Office Container"
        result["expected_extensions"] = set()
        result["findings"].append("File carries a ZIP/OOXML header (PK..) but failed ZIP directory parsing.")
        return result


def verify_document_integrity(
    file_bytes: bytes,
    filename: str = "",
    declared_mime: str = "",
    zip_password: str = "",
    _depth: int = 0,
    _archive_prefix: str = "",
    db: Optional[Session] = None,
    logs_db: Optional[Session] = None,
) -> Dict[str, Any]:
    """
    Universal KMP-CSDMS Forensic Verifier for ALL document versions and zipped folders:
      1. Identifies true format from raw bytes & container internals (ignoring spoofed extensions).
      2. Flags deliberate extension mismatches (e.g. PDF/PPTX/XLSX/ZIP renamed to .docx),
         double extensions, VBA macros, encryption, and disguised executables.
      3. Auto-unlocks KMP AES-256 encrypted ZIPs using the downloading officer's Force Number
         resolved from ExportForensicLedger, signed ZIP comments, or Activity_Logs.
      4. Runs KMP-CSDMS HMAC-SHA256 metadata & worksheet integrity verification and attaches
         an official `provenance_trace` confirmatory statement tracing the export back to the system.
    """
    has_filename = bool(filename and filename.strip())
    clean_name = os.path.basename((filename or "").replace("\\", "/")) if has_filename else ""
    stem, declared_ext = os.path.splitext(clean_name) if has_filename else ("", "")
    declared_ext = declared_ext.lower()
    sha256_hash = hashlib.sha256(file_bytes or b"").hexdigest()

    if not file_bytes:
        return {
            "verdict": "EMPTY_FILE",
            "is_authentic_system_export": False,
            "metadata_status": "EMPTY",
            "detail": "Uploaded file contains zero bytes.",
            "filename": clean_name or "unnamed",
            "size_bytes": 0,
            "sha256": sha256_hash,
            "declared_extension": declared_ext or "(none)",
            "declared_mime": declared_mime or "unknown",
            "detected_format": "EMPTY_FILE",
            "detected_label": "Empty File (0 bytes)",
            "expected_extensions": [],
            "spoofing_detected": False,
            "double_extension_warning": False,
            "has_macros": False,
            "is_encrypted": False,
            "is_archive": False,
            "severity": "MEDIUM",
            "metadata": {},
            "findings": ["Uploaded file contains zero bytes."],
            "archive_summary": None,
            "archive_entries": [],
            "kmp_seal_report": None,
            "provenance_trace": None,
        }

    # Resolve export provenance & auto-unlock password on top-level call
    provenance_trace: Optional[Dict[str, Any]] = None
    effective_zip_password = (zip_password or "").strip()
    if _depth == 0:
        provenance_trace = resolve_provenance_and_password(
            db=db,
            logs_db=logs_db,
            uploaded_bytes=file_bytes,
            uploaded_filename=clean_name,
            supplied_password=effective_zip_password,
        )
        if not effective_zip_password and provenance_trace.get("auto_password"):
            effective_zip_password = str(provenance_trace["auto_password"]).strip()

    header = file_bytes[:1024]

    if header.startswith(b"MZ"):
        info = _simple_res("EXECUTABLE_PE", "Windows Executable / DLL (PE)", {".exe", ".dll", ".scr", ".sys"}, ["File header matches a Windows executable binary (MZ). Do NOT open directly."])
    elif header.startswith(b"\x7fELF"):
        info = _simple_res("EXECUTABLE_ELF", "Linux Executable Binary (ELF)", {".elf", ".so", ".bin"}, ["File header matches a Linux ELF executable binary."])
    elif (pdf_offset := header.find(b"%PDF-")) != -1:
        info = _inspect_pdf(file_bytes, pdf_offset)
    elif header.startswith(OLE2_MAGIC):
        info = _inspect_ole2_container(file_bytes)
    elif header.startswith(ZIP_MAGICS) or zipfile.is_zipfile(io.BytesIO(file_bytes)):
        info = _inspect_zip_container(
            raw_bytes=file_bytes,
            zip_password=effective_zip_password,
            depth=_depth,
            archive_prefix=_archive_prefix,
        )
    elif header.lstrip().startswith(b"{\\rtf"):
        info = _simple_res("RTF", "Rich Text Format Document (.rtf)", {".rtf"}, [])
    elif header.startswith(b"\x89PNG\r\n\x1a\n"):
        info = _simple_res("IMAGE_PNG", "PNG Image (.png)", {".png"}, [])
    elif header.startswith(b"\xff\xd8\xff"):
        info = _simple_res("IMAGE_JPEG", "JPEG Image (.jpg/.jpeg)", {".jpg", ".jpeg"}, [])
    elif header.startswith((b"GIF87a", b"GIF89a")):
        info = _simple_res("IMAGE_GIF", "GIF Image (.gif)", {".gif"}, [])
    elif header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        info = _simple_res("IMAGE_WEBP", "WebP Image (.webp)", {".webp"}, [])
    elif header.startswith((b"II*\x00", b"MM\x00*")):
        info = _simple_res("IMAGE_TIFF", "TIFF Image (.tif/.tiff)", {".tif", ".tiff"}, [])
    elif header.startswith(b"BM"):
        info = _simple_res("IMAGE_BMP", "BMP Image (.bmp)", {".bmp"}, [])
    elif header.startswith(b"Rar!\x1a\x07"):
        info = _simple_res("RAR_ARCHIVE", "RAR Archive (.rar)", {".rar"}, ["RAR signature detected; use .zip for full in-memory member inspection."])
    elif header.startswith(b"7z\xbc\xaf\x27\x1c"):
        info = _simple_res("7Z_ARCHIVE", "7-Zip Archive (.7z)", {".7z"}, ["7z signature detected; use .zip for full in-memory member inspection."])
    else:
        info = _inspect_text_format(file_bytes) or _simple_res(
            "UNKNOWN_BINARY",
            "Unrecognized Binary Format",
            set(),
            ["Magic bytes do not match known Office, PDF, ODF, RTF, text, image, or archive signatures."],
        )

    det_fmt: str = info["detected_format"]
    expected_exts: Set[str] = info["expected_extensions"]
    findings: List[str] = list(info["findings"])
    has_macros: bool = bool(info["has_macros"])
    is_encrypted: bool = bool(info["is_encrypted"])
    is_archive: bool = bool(info.get("is_archive"))
    archive_summary: Optional[Dict[str, Any]] = info.get("archive_summary")
    archive_entries: List[Dict[str, Any]] = info.get("archive_entries") or []

    _, inner_ext = os.path.splitext(stem) if has_filename else ("", "")
    double_ext_warning = bool(has_filename and inner_ext.lower() in KNOWN_EXTENSIONS_IN_STEM)
    if double_ext_warning:
        findings.append(f"Double extension detected in filename ('{inner_ext}{declared_ext}').")

    # 1. Evaluate extension spoofing / format integrity
    spoofing_detected = False
    format_verdict = "GENUINE_FORMAT_MATCH"
    severity = "LOW" if not findings else "MEDIUM"

    if det_fmt in DANGEROUS_FORMATS:
        severity = "CRITICAL"
        if has_filename and (not expected_exts or declared_ext not in expected_exts):
            spoofing_detected = True
            format_verdict = "EXECUTABLE_MASQUERADE"
            findings.insert(
                0,
                f"CRITICAL SPOOFING: Saved as '{declared_ext or '(no extension)'}' but is actually {info['detected_label']}!",
            )
        else:
            format_verdict = "EXECUTABLE_DETECTED"
    elif det_fmt == "UNKNOWN_BINARY":
        severity = "MEDIUM"
        format_verdict = "UNRECOGNIZED_FORMAT"
    elif has_filename and not declared_ext:
        spoofing_detected = True
        severity = "MEDIUM"
        format_verdict = "MISSING_EXTENSION"
        findings.insert(0, f"Filename has no extension; true detected format is {info['detected_label']}.")
    elif has_filename and expected_exts and declared_ext not in expected_exts:
        spoofing_detected = True
        severity = "HIGH"
        format_verdict = "EXTENSION_MISMATCH_SPOOFED"
        findings.insert(
            0,
            f"EXTENSION MISMATCH: Saved as '{declared_ext}', but true internal structure is {info['detected_label']} "
            f"(expected {', '.join(sorted(expected_exts))}).",
        )
    elif has_macros and has_filename and declared_ext in {".docx", ".xlsx", ".pptx", ".dotx", ".xltx", ".potx"}:
        spoofing_detected = True
        severity = "HIGH"
        format_verdict = "MACRO_DISGUISED"
        findings.insert(0, f"Macro-enabled content disguised under non-macro extension '{declared_ext}'.")
    elif is_encrypted and not is_archive:
        severity = "MEDIUM"
        format_verdict = "ENCRYPTED_DOCUMENT"

    # 2. If true format is Excel OOXML, run the cryptographic KMP-CSDMS seal verifier
    kmp_seal_report: Optional[Dict[str, Any]] = None
    if det_fmt in EXCEL_OOXML_FORMATS:
        kmp_seal_report = _verify_kmp_xlsx_seal(file_bytes)

    # 2b. Enrich provenance from KMP seal or inner archive members if top-level ledger didn't match
    if _depth == 0 and (not provenance_trace or not provenance_trace.get("matched")):
        if kmp_seal_report and kmp_seal_report.get("original_downloader"):
            seal_prov = _provenance_from_kmp_seal(kmp_seal_report, clean_name or "Workbook", zip_password)
            if seal_prov:
                provenance_trace = seal_prov
        elif archive_entries:
            for entry in archive_entries:
                inner_sha = entry.get("sha256")
                if inner_sha:
                    inner_ledger = _lookup_ledger_by_sha(db, inner_sha)
                    if inner_ledger:
                        provenance_trace = _provenance_from_ledger(
                            inner_ledger, zip_password, "EXPORT_FORENSIC_LEDGER_INNER"
                        )
                        break
                entry_seal = entry.get("kmp_seal_report")
                if entry_seal and entry_seal.get("original_downloader"):
                    seal_prov = _provenance_from_kmp_seal(
                        entry_seal, entry.get("filename") or clean_name or "Document", zip_password
                    )
                    if seal_prov:
                        provenance_trace = seal_prov
                        break

    # 3. Synthesize top-level verdict & backward-compatible response fields
    is_authentic_export = False
    metadata_status = "INSPECTED_NON_KMP_DOCUMENT"
    detail = f"True format verified as {info['detected_label']}."
    verdict = format_verdict

    if kmp_seal_report is not None:
        seal_verdict = kmp_seal_report["verdict"]
        metadata_status = kmp_seal_report["metadata_status"]
        detail = kmp_seal_report.get("detail") or detail

        if kmp_seal_report.get("is_authentic_system_export"):
            if spoofing_detected:
                is_authentic_export = False
                verdict = "AUTHENTIC_EXPORT_EXTENSION_SPOOFED"
                severity = _max_severity(severity, "HIGH")
                detail = (
                    f"KMP-CSDMS cryptographic seal is intact, BUT the file extension was altered "
                    f"(saved as '{declared_ext}', true format is {info['detected_label']})."
                )
            else:
                is_authentic_export = True
                verdict = seal_verdict
                severity = "LOW"
        else:
            is_authentic_export = False
            verdict = "EXTENSION_MISMATCH_SPOOFED" if spoofing_detected and seal_verdict == "TAMPERED_METADATA_EDITED" else seal_verdict
            severity = _max_severity(severity, "HIGH")
    elif is_archive and archive_summary:
        severity = _max_severity(severity, archive_summary["worst_severity"])
        if archive_summary["invalid_password"]:
            verdict = "ARCHIVE_INVALID_PASSWORD"
            metadata_status = "PASSWORD_REJECTED"
            detail = "Provided password failed to unlock encrypted entries in this ZIP archive."
            findings.insert(0, detail)
        elif archive_summary["password_required_count"] > 0 and archive_summary["inspected_files"] == 0:
            verdict = "ENCRYPTED_ARCHIVE_PASSWORD_REQUIRED"
            metadata_status = "PASSWORD_REQUIRED"
            detail = "ZIP archive is encrypted. Enter the archive password (e.g., Force Number for KMP exports) to inspect inner files."
            findings.insert(0, detail)
        elif archive_summary["executable_count"] > 0:
            spoofing_detected = True
            verdict = "ARCHIVE_CONTAINS_EXECUTABLES"
            metadata_status = "CRITICAL_THREAT_INSIDE_ARCHIVE"
            detail = f"ZIP archive contains {archive_summary['executable_count']} executable/script file(s)."
            findings.insert(0, detail)
        elif archive_summary["tampered_kmp_exports"] > 0:
            verdict = "ARCHIVE_CONTAINS_TAMPERED_EXPORTS"
            metadata_status = "TAMPERED_FILES_INSIDE_ARCHIVE"
            detail = f"ZIP archive contains {archive_summary['tampered_kmp_exports']} tampered or unsealed Excel workbook(s)."
            findings.insert(0, detail)
        elif archive_summary["spoofed_count"] > 0:
            spoofing_detected = True
            verdict = "ARCHIVE_CONTAINS_SPOOFED_FILES"
            metadata_status = "SPOOFED_FILES_INSIDE_ARCHIVE"
            detail = f"ZIP archive contains {archive_summary['spoofed_count']} file(s) with spoofed/mismatched extensions."
            findings.insert(0, detail)
        elif spoofing_detected:
            verdict = "EXTENSION_MISMATCH_SPOOFED"
            metadata_status = "ARCHIVE_DISGUISED_AS_DOCUMENT"
            detail = findings[0]
        elif archive_summary["authentic_kmp_exports"] > 0 and archive_summary["tampered_kmp_exports"] == 0 and archive_summary["spoofed_count"] == 0:
            is_authentic_export = True
            verdict = "ARCHIVE_AUTHENTIC_KMP_EXPORT"
            metadata_status = "AUTOMATIC_UNMODIFIED"
            detail = (
                f"ZIP archive verified: {archive_summary['authentic_kmp_exports']} authentic KMP-CSDMS export(s) "
                f"out of {archive_summary['inspected_files']} inspected file(s), 0 spoofed."
            )
        else:
            verdict = "ARCHIVE_ALL_VERIFIED"
            metadata_status = "ARCHIVE_INSPECTED"
            detail = f"Inspected {archive_summary['inspected_files']} file(s) inside ZIP archive with no spoofing detected."
    elif spoofing_detected:
        metadata_status = "EXTENSION_MISMATCH_SPOOFED"
        detail = findings[0] if findings else detail

    response: Dict[str, Any] = {
        "verdict": verdict,
        "is_authentic_system_export": is_authentic_export,
        "metadata_status": metadata_status,
        "detail": detail,
        "filename": clean_name or "unnamed",
        "size_bytes": len(file_bytes),
        "sha256": sha256_hash,
        "declared_extension": declared_ext or "(none)",
        "declared_mime": declared_mime or "unknown",
        "detected_format": det_fmt,
        "detected_label": info["detected_label"],
        "expected_extensions": sorted(expected_exts),
        "spoofing_detected": spoofing_detected,
        "double_extension_warning": double_ext_warning,
        "has_macros": has_macros,
        "is_encrypted": is_encrypted,
        "is_archive": is_archive,
        "severity": severity,
        "metadata": info["metadata"],
        "findings": findings,
        "archive_summary": archive_summary,
        "archive_entries": archive_entries,
        "kmp_seal_report": kmp_seal_report,
        "provenance_trace": provenance_trace,
    }

    # Merge KMP seal fields at top level for 100% backward compatibility with existing UI
    if kmp_seal_report:
        for key in (
            "metadata_edited",
            "data_edited",
            "export_id",
            "export_name",
            "exported_at_eat",
            "original_downloader",
            "tampered_metadata_fields",
            "seal_hmac_prefix",
            "current_file_info",
            "claimed_export_id",
        ):
            if key in kmp_seal_report:
                response[key] = kmp_seal_report[key]
    elif info["metadata"]:
        response["current_file_info"] = info["metadata"]

    return response
