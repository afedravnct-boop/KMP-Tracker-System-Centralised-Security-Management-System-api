# services/nominal_roll_notifier.py
import os
import re
from datetime import datetime, timedelta
from typing import Any, Iterable
import pytz
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from services.case_logging_notifier import (
    _env_bool,
    _send_africas_talking_sms,
    _send_email_notification,
    normalize_international_phone,
)

EAT_TZ = pytz.timezone("Africa/Nairobi")

NOMINAL_FIELD_LABELS: list[tuple[str, str]] = [
    ("f_num", "Force Number"),
    ("rank", "Rank"),
    ("name", "Full Name"),
    ("sex", "Sex"),
    ("position", "Position / Duty"),
    ("dob", "Date of Birth"),
    ("doe", "Date of Enlistment"),
    ("do_post", "Date of Posting"),
    ("contact", "Telephone Contact"),
    ("educ_level", "Education Level"),
    ("ipps", "IPPS Number"),
    ("nin", "NIN"),
    ("tin", "TIN"),
    ("home_dist", "Home District"),
    ("tribe", "Tribe"),
    ("acc_no", "Bank Account Number"),
    ("bank_branch", "Bank Branch"),
    ("station", "Station"),
    ("region", "Region"),
    ("section", "Section"),
    ("dir", "Directorate"),
]

MISSING_TOKENS = {"", "NONE", "NULL", "N/A", "NA", "NIL", "NONE.", "UNKNOWN", "-"}


def auto_add_ug_country_code(raw_phone: Any) -> list[str]:
    """
    Extracts phone numbers from a contact field (including slash/comma-separated
    numbers) and normalizes Ugandan numbers to +256XXXXXXXXX format.
    """
    if not raw_phone:
        return []
    parts = re.split(r"[,/&|;]|\band\b", str(raw_phone).strip(), flags=re.IGNORECASE)
    normalized_list: list[str] = []
    for part in parts:
        cleaned = re.sub(r"[^\d+]", "", part.strip())
        if not cleaned:
            continue
        if cleaned.startswith("+256"):
            digits = re.sub(r"\D", "", cleaned)
            if len(digits) == 12:
                candidate = f"+{digits}"
                if candidate not in normalized_list:
                    normalized_list.append(candidate)
        elif cleaned.startswith("256"):
            digits = re.sub(r"\D", "", cleaned)
            if len(digits) == 12:
                candidate = f"+{digits}"
                if candidate not in normalized_list:
                    normalized_list.append(candidate)
        else:
            digits = re.sub(r"\D", "", cleaned)
            if digits.startswith("0") and len(digits) == 10:
                candidate = f"+256{digits[1:]}"
                if candidate not in normalized_list:
                    normalized_list.append(candidate)
            elif len(digits) == 9 and digits.startswith(("7", "3", "4")):
                candidate = f"+256{digits}"
                if candidate not in normalized_list:
                    normalized_list.append(candidate)
    return normalized_list


def _is_missing(record: Any, attr_name: str) -> bool:
    if not hasattr(record, attr_name):
        return False
    val = getattr(record, attr_name)
    if val is None:
        return True
    return str(val).strip().upper() in MISSING_TOKENS


def _build_jurisdiction_line(record: Any) -> str:
    region = (getattr(record, "region", None) or "UNSPECIFIED REGION").strip().upper()
    division = (getattr(record, "division", None) or "").strip().upper()
    station = (getattr(record, "station", None) or "UNSPECIFIED STATION").strip().upper()
    return " | ".join(part for part in [region, division, station] if part)


def _build_addressee(record: Any) -> str:
    fnum = (getattr(record, "f_num", None) or getattr(record, "fnum", None) or "").strip().upper()
    rank = (getattr(record, "rank", None) or "").strip().upper()
    name = (getattr(record, "name", None) or "OFFICER").strip().upper()
    return " ".join(part for part in [fnum, rank, name] if part)


def _resolve_officer_email(db: Session, record: Any, fnum: str) -> str:
    raw_email = (getattr(record, "email", None) or "").strip()
    if raw_email:
        return raw_email

    UserModel = getattr(models, "Users", None)
    if UserModel and fnum:
        user_row = (
            db.query(UserModel.email)
            .filter(func.trim(func.upper(UserModel.fnum)) == fnum, UserModel.email.isnot(None))
            .first()
        )
        if user_row and user_row.email:
            return str(user_row.email).strip()

    return ""


async def _send_channel_notifications(
    record: Any,
    norm_phone: str | None,
    raw_email: str,
    message_body: str,
    email_subject: str,
    sms_enabled: bool,
    email_enabled: bool,
) -> tuple[str, str]:
    sms_status = "SKIPPED (ENABLE_CLIENT_SMS is false)"
    email_status = "SKIPPED (ENABLE_CLIENT_EMAIL is false)"

    if sms_enabled:
        if not norm_phone:
            sms_status = "SKIPPED (missing or invalid contact)"
        else:
            try:
                sms_status = await _send_africas_talking_sms(norm_phone, message_body)
            except Exception as sms_err:
                sms_status = f"ERROR ({sms_err})"

    if email_enabled:
        if not raw_email:
            email_status = "SKIPPED (missing email)"
        else:
            try:
                email_status = await _send_email_notification(
                    to_email=raw_email,
                    subject=email_subject,
                    body_text=message_body,
                )
            except Exception as email_err:
                email_status = f"ERROR ({email_err})"

    return sms_status, email_status


def get_missing_nominal_fields(
    record: Any,
    fields_to_check: Iterable[str] | None = None,
) -> list[str]:
    active_keys = set(fields_to_check) if fields_to_check else {k for k, _ in NOMINAL_FIELD_LABELS}
    missing: list[str] = []

    acc_missing = "acc_no" in active_keys and _is_missing(record, "acc_no")
    branch_missing = "bank_branch" in active_keys and _is_missing(record, "bank_branch")

    for attr_name, label in NOMINAL_FIELD_LABELS:
        if attr_name not in active_keys:
            continue
        if attr_name == "acc_no" and acc_missing and branch_missing:
            missing.append("Bank Account Number & Branch")
            continue
        if attr_name == "bank_branch" and acc_missing and branch_missing:
            continue
        if _is_missing(record, attr_name):
            missing.append(label)

    return missing


def format_nominal_reminder_message(
    record: Any,
    missing_fields: list[str],
) -> str:
    jurisdiction_line = _build_jurisdiction_line(record)
    addressee = _build_addressee(record)
    bullet_lines = [f"- {field}" for field in missing_fields]

    lines = [
        "UGANDA POLICE FORCE",
        jurisdiction_line,
        "",
        f"Dear {addressee},",
        "Your Personnel Nominal Roll record has blank, missing, or un-updated details:",
        *bullet_lines,
        "",
        "Please submit your missing/updated details to the Regional HR Officer as soon as possible.",
        "Uganda Police Force - CSDMS",
    ]
    return "\n".join(lines)


def format_nominal_complete_message(record: Any) -> str:
    """Formats the UPF confirmation message for a new entrant with complete nominal roll details."""
    jurisdiction_line = _build_jurisdiction_line(record)
    addressee = _build_addressee(record)

    lines = [
        "UGANDA POLICE FORCE",
        jurisdiction_line,
        "",
        f"Dear {addressee},",
        "Your Personnel Nominal Roll record has been received and verified with all required details complete.",
        "No action is required at this time.",
        "",
        "Uganda Police Force - CSDMS",
    ]
    return "\n".join(lines)


def format_nominal_update_message(
    record: Any,
    changed_items: list[tuple[str, str, str]],
    updated_by_sig: str,
) -> str:
    jurisdiction_line = _build_jurisdiction_line(record)
    addressee = _build_addressee(record)
    change_lines = [
        f"- {label}: {old_val or 'BLANK'} -> {new_val or 'BLANK'}"
        for label, old_val, new_val in changed_items
    ]
    lines = [
        "UGANDA POLICE FORCE",
        jurisdiction_line,
        "",
        f"Dear {addressee},",
        "Your Personnel Nominal Roll details have been updated:",
        *change_lines,
        f"Updated By: {updated_by_sig}",
        "",
        "Uganda Police Force - CSDMS",
    ]
    return "\n".join(lines)


async def dispatch_nominal_roll_reminders(
    db: Session,
    region: str | None = None,
    division: str | None = None,
    station: str | None = None,
    fnums: list[str] | None = None,
    fields_to_check: list[str] | None = None,
    dry_run: bool = False,
    cooldown_days: int = 25,
    force_resend: bool = False,
) -> dict[str, Any]:
    NomModel = getattr(models, "NominalRoll", None) or getattr(models, "Nominal_Roll", None)
    if not NomModel:
        raise RuntimeError("NominalRoll model is not available.")

    UserModel = getattr(models, "Users", None)
    user_emails_by_fnum: dict[str, str] = {}
    if UserModel:
        for u in db.query(UserModel.fnum, UserModel.email).filter(UserModel.email.isnot(None)).all():
            if u.fnum and u.email:
                user_emails_by_fnum[str(u.fnum).strip().upper()] = str(u.email).strip()

    query = db.query(NomModel)

    if region and region.strip().upper() not in {"ALL REGIONS", "ALL"} and hasattr(NomModel, "region"):
        query = query.filter(NomModel.region.ilike(region.strip()))

    if division and division.strip().upper() not in {"ALL DIVISIONS", "ALL"} and hasattr(NomModel, "division"):
        query = query.filter(NomModel.division.ilike(division.strip()))

    if station and station.strip().upper() not in {"ALL STATIONS", "ALL"} and hasattr(NomModel, "station"):
        query = query.filter(NomModel.station.ilike(station.strip()))

    if fnums:
        cleaned_fnums = [f.strip().upper() for f in fnums if f and f.strip()]
        if cleaned_fnums:
            fnum_col = getattr(NomModel, "f_num", None) or getattr(NomModel, "fnum", None)
            if fnum_col is not None:
                query = query.filter(fnum_col.in_(cleaned_fnums))

    records = query.all()
    sms_enabled = _env_bool("ENABLE_CLIENT_SMS", default=False)
    email_enabled = _env_bool("ENABLE_CLIENT_EMAIL", default=True)
    now_eat = datetime.now(EAT_TZ).replace(tzinfo=None)
    cutoff_dt = now_eat - timedelta(days=max(1, cooldown_days))

    summary: dict[str, Any] = {
        "scanned": len(records),
        "incomplete_found": 0,
        "skipped_cooldown": 0,
        "dispatched": 0,
        "dry_run": dry_run,
        "items": [],
    }

    any_updated = False

    for rec in records:
        missing = get_missing_nominal_fields(rec, fields_to_check=fields_to_check)
        if not missing:
            continue

        summary["incomplete_found"] += 1

        last_reminded = getattr(rec, "last_reminded_at", None)
        if not dry_run and not force_resend and isinstance(last_reminded, datetime) and last_reminded >= cutoff_dt:
            summary["skipped_cooldown"] += 1
            continue

        message_body = format_nominal_reminder_message(rec, missing)

        fnum = (getattr(rec, "f_num", None) or getattr(rec, "fnum", None) or "").strip().upper()
        officer_name = (getattr(rec, "name", None) or "").strip().upper()
        raw_phone = getattr(rec, "contact", None) or getattr(rec, "phone", None)
        ug_phones = auto_add_ug_country_code(raw_phone)
        norm_phone = ug_phones[0] if ug_phones else normalize_international_phone(raw_phone)
        raw_email = (getattr(rec, "email", None) or user_emails_by_fnum.get(fnum) or "").strip()

        sms_status = "DRY_RUN" if dry_run else "SKIPPED"
        email_status = "DRY_RUN" if dry_run else "SKIPPED"

        if not dry_run:
            stn = (getattr(rec, "station", None) or "HQ").strip().upper()
            subject = f"UGANDA POLICE FORCE — {stn} | Nominal Roll Missing Details Notice"
            sms_status, email_status = await _send_channel_notifications(
                record=rec,
                norm_phone=norm_phone,
                raw_email=raw_email,
                message_body=message_body,
                email_subject=subject,
                sms_enabled=sms_enabled,
                email_enabled=email_enabled,
            )

            if hasattr(rec, "last_reminded_at"):
                rec.last_reminded_at = now_eat
                any_updated = True

            summary["dispatched"] += 1

        summary["items"].append(
            {
                "fnum": fnum,
                "name": officer_name,
                "station": (getattr(rec, "station", None) or "").upper(),
                "missing_fields": missing,
                "phone": norm_phone,
                "email": raw_email or None,
                "sms_status": sms_status,
                "email_status": email_status,
                "message": message_body,
            }
        )

    if any_updated:
        db.commit()

    return summary


async def send_nominal_roll_complete_notice(
    db: Session,
    fnum: str,
    fields_to_check: Iterable[str] | None = None,
) -> dict[str, Any]:
    """
    Sends a completeness confirmation SMS/Email only if the officer exists
    and has zero missing fields in the checked nominal roll fields.
    """
    NomModel = getattr(models, "NominalRoll", None) or getattr(models, "Nominal_Roll", None)
    if not NomModel:
        raise RuntimeError("NominalRoll model is not available.")

    clean_fnum = (fnum or "").strip().upper()
    if not clean_fnum:
        return {"status": "SKIPPED (missing force number)"}

    fnum_col = getattr(NomModel, "f_num", None) or getattr(NomModel, "fnum", None)
    if fnum_col is None:
        return {"status": "SKIPPED (force number column missing)"}

    rec = db.query(NomModel).filter(func.trim(func.upper(fnum_col)) == clean_fnum).first()
    if not rec:
        return {"status": "SKIPPED (record not found)"}

    missing = get_missing_nominal_fields(rec, fields_to_check=fields_to_check)
    if missing:
        return {"status": "SKIPPED (record still has missing fields)", "missing_fields": missing}

    raw_email = _resolve_officer_email(db=db, record=rec, fnum=clean_fnum)
    raw_phone = getattr(rec, "contact", None) or getattr(rec, "phone", None)
    ug_phones = auto_add_ug_country_code(raw_phone)
    norm_phone = ug_phones[0] if ug_phones else normalize_international_phone(raw_phone)
    message_body = format_nominal_complete_message(rec)

    sms_enabled = _env_bool("ENABLE_CLIENT_SMS", default=False)
    email_enabled = _env_bool("ENABLE_CLIENT_EMAIL", default=True)
    stn = (getattr(rec, "station", None) or "HQ").strip().upper()
    subject = f"UGANDA POLICE FORCE — {stn} | Nominal Roll Record Verified Complete"

    sms_status, email_status = await _send_channel_notifications(
        record=rec,
        norm_phone=norm_phone,
        raw_email=raw_email,
        message_body=message_body,
        email_subject=subject,
        sms_enabled=sms_enabled,
        email_enabled=email_enabled,
    )

    return {
        "status": "SENT",
        "fnum": clean_fnum,
        "sms_status": sms_status,
        "email_status": email_status,
        "message": message_body,
    }


async def send_nominal_roll_update_notice(
    db: Session,
    fnum: str,
    changed_items: list[tuple[str, str, str]],
    updated_by_sig: str,
) -> dict[str, Any]:
    """
    Sends SMS (auto-normalizing Ugandan numbers to +256) and Email to the affected
    officer whenever one or more Nominal Roll fields are updated.
    """
    NomModel = getattr(models, "NominalRoll", None) or getattr(models, "Nominal_Roll", None)
    if not NomModel:
        return {"status": "SKIPPED (NominalRoll model unavailable)"}

    clean_fnum = (fnum or "").strip().upper()
    if not clean_fnum or not changed_items:
        return {"status": "SKIPPED (no force number or no changed fields)"}

    fnum_col = getattr(NomModel, "f_num", None) or getattr(NomModel, "fnum", None)
    if fnum_col is None:
        return {"status": "SKIPPED (force number column missing)"}

    rec = db.query(NomModel).filter(func.trim(func.upper(fnum_col)) == clean_fnum).first()
    if not rec:
        return {"status": "SKIPPED (record not found)"}

    raw_phone = getattr(rec, "contact", None) or getattr(rec, "phone", None)
    phones = auto_add_ug_country_code(raw_phone)
    if not phones and raw_phone:
        fallback_norm = normalize_international_phone(raw_phone)
        if fallback_norm:
            phones = [fallback_norm]

    raw_email = _resolve_officer_email(db=db, record=rec, fnum=clean_fnum)
    message_body = format_nominal_update_message(rec, changed_items, updated_by_sig)

    sms_enabled = _env_bool("ENABLE_CLIENT_SMS", default=True)
    email_enabled = _env_bool("ENABLE_CLIENT_EMAIL", default=True)
    stn = (getattr(rec, "station", None) or "HQ").strip().upper()
    subject = f"UGANDA POLICE FORCE — {stn} | Nominal Roll Record Updated"

    sms_results: list[str] = []
    if phones:
        for ph in phones:
            s_status, _ = await _send_channel_notifications(
                record=rec,
                norm_phone=ph,
                raw_email="",
                message_body=message_body,
                email_subject=subject,
                sms_enabled=sms_enabled,
                email_enabled=False,
            )
            sms_results.append(f"{ph}: {s_status}")
    else:
        sms_results.append("SKIPPED (missing or invalid contact)")

    _, email_status = await _send_channel_notifications(
        record=rec,
        norm_phone=None,
        raw_email=raw_email,
        message_body=message_body,
        email_subject=subject,
        sms_enabled=False,
        email_enabled=email_enabled,
    )

    print(
        f"[NominalNotifier:UPDATE] fnum={clean_fnum} phones={phones} "
        f"email={raw_email or 'NONE'} SMS={' | '.join(sms_results)} EMAIL={email_status}"
    )

    return {
        "status": "PROCESSED",
        "fnum": clean_fnum,
        "phones": phones,
        "email": raw_email or None,
        "sms_status": " | ".join(sms_results),
        "email_status": email_status,
    }