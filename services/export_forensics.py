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
from datetime import datetime
from typing import Any, Dict, Tuple

from openpyxl.packaging.core import DocumentProperties
from openpyxl.xml.functions import fromstring, tostring

from app.core import security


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
    # Remove any existing fileSharing element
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

    # Exact visible File Info fields (all covered by HMAC so editing ANY field breaks the seal)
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


def verify_xlsx_integrity(file_bytes: bytes) -> Dict[str, Any]:
    """
    Inspects any uploaded .xlsx file and proves whether its File Info metadata and
    worksheet data are an authentic AUTOMATIC SYSTEM EXPORT or were EDITED/TAMPERED.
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

        props = DocumentProperties.from_tree(fromstring(zf.read("docProps/core.xml")))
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

    # Parse signed forensic envelope stored in File Info -> Comments (description)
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

    # HMAC is valid -> claims holds the 100% authentic original downloader & fields.
    # Now check if someone edited visible File Info fields in Windows/Excel or modified sheet data.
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
    elif metadata_edited and data_edited:
        verdict = "TAMPERED_METADATA_AND_DATA_EDITED"
        metadata_status = "EDITED"
    elif metadata_edited:
        verdict = "TAMPERED_METADATA_EDITED"
        metadata_status = "EDITED"
    else:
        verdict = "TAMPERED_WORKSHEET_DATA_EDITED"
        metadata_status = "AUTOMATIC_METADATA_BUT_DATA_MODIFIED"

    return {
        "verdict": verdict,
        "is_authentic_system_export": (not metadata_edited and not data_edited),
        "metadata_status": metadata_status,
        "metadata_edited": metadata_edited,
        "data_edited": data_edited,
        "export_id": claims.get("export_id"),
        "export_name": claims.get("export_name"),
        "exported_at_eat": claims.get("exported_at_eat"),
        "original_downloader": claims.get("downloader"),
        "tampered_metadata_fields": tampered_metadata_fields,
        "seal_hmac_prefix": expected_hmac[:16],
    }
