# services/desk_otp_notifier.py
import asyncio
import base64
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

from services.hybrid_mailer import send_email_sync as _hybrid_send_email_sync


def _first_env(*keys: str, default: str = "") -> str:
    """Returns the first non-empty environment variable value among candidate keys."""
    for key in keys:
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return default


def normalize_otp_phone(phone_str: Optional[str], default_cc: str = "256") -> Optional[str]:
    if not phone_str:
        return None
    raw = str(phone_str).strip()
    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None

    if has_plus:
        e164 = f"+{digits}"
    elif digits.startswith("00") and len(digits) > 4:
        e164 = f"+{digits[2:]}"
    elif digits.startswith("2560") and len(digits) == 13:
        e164 = f"+256{digits[4:]}"
    elif digits.startswith("256") and len(digits) == 12:
        e164 = f"+{digits}"
    elif digits.startswith("0") and len(digits) == 10 and default_cc:
        e164 = f"+{default_cc}{digits[1:]}"
    elif len(digits) == 9 and digits.startswith("7") and default_cc:
        e164 = f"+{default_cc}{digits}"
    else:
        e164 = f"+{digits}"

    digit_count = len(e164) - 1
    if digit_count < 7 or digit_count > 15:
        return None
    return e164


def mask_otp_phone(phone_str: Optional[str]) -> str:
    clean = str(phone_str or "").strip()
    if len(clean) < 6:
        return clean or "UNSPECIFIED"
    return f"{clean[:6]}****{clean[-3:]}"


def mask_otp_email(email_str: Optional[str]) -> str:
    clean = str(email_str or "").strip()
    if "@" not in clean:
        return ""
    local, domain = clean.split("@", 1)
    return f"{local[:1]}***@{domain}"


def _is_valid_email(email_str: Optional[str]) -> bool:
    clean = str(email_str or "").strip()
    if not clean or "@" not in clean:
        return False
    domain = clean.split("@", 1)[1]
    return "." in domain and not clean.startswith("@") and not clean.endswith(".")


def _send_at_sms_sync(to_phone: str, message: str) -> Optional[str]:
    at_user = _first_env("AT_USERNAME", "AFRICASTALKING_USERNAME")
    at_key = _first_env("AT_API_KEY", "AFRICASTALKING_API_KEY")
    sender_id = _first_env("AT_SENDER_ID", "AFRICASTALKING_SENDER_ID")

    if not at_key or not at_user:
        return None

    url = (
        "https://api.sandbox.africastalking.com/version1/messaging"
        if at_user.lower() == "sandbox"
        else "https://api.africastalking.com/version1/messaging"
    )
    payload: Dict[str, str] = {
        "username": at_user,
        "to": to_phone,
        "message": message,
    }
    if sender_id:
        payload["from"] = sender_id

    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "apiKey": at_key,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"📲 Africa's Talking SMS response ({to_phone}): {body}")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeError(f"HTTP {exc.code} from Africa's Talking: {err_body}") from exc

    try:
        parsed = json.loads(body)
        recipients = (parsed.get("SMSMessageData") or {}).get("Recipients") or []
    except Exception:
        recipients = []

    if not recipients:
        raise RuntimeError(f"Africa's Talking returned no recipients: {body}")

    first = recipients[0]
    status_code = int(first.get("statusCode") or 0)
    status_text = str(first.get("status") or "").strip()
    if status_code not in (100, 101, 102) and status_text.lower() != "success":
        raise RuntimeError(
            f"Africa's Talking rejected SMS ({status_code} {status_text}): {body}"
        )

    return "AFRICASTALKING_SMS"


def _send_twilio_sms_sync(to_phone: str, message: str) -> Optional[str]:
    tw_sid = _first_env("TWILIO_ACCOUNT_SID")
    tw_token = _first_env("TWILIO_AUTH_TOKEN")
    tw_from = _first_env("TWILIO_FROM_NUMBER")

    if not (tw_sid and tw_token and tw_from):
        return None

    url = f"https://api.twilio.com/2010-04-01/Accounts/{tw_sid}/Messages.json"
    data = urllib.parse.urlencode({"To": to_phone, "From": tw_from, "Body": message}).encode("utf-8")
    auth_b64 = base64.b64encode(f"{tw_sid}:{tw_token}".encode("utf-8")).decode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Basic {auth_b64}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            print(f"📲 Twilio SMS response ({to_phone}): {body}")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeError(f"HTTP {exc.code} from Twilio: {err_body}") from exc
    return "TWILIO_SMS"


def _send_email_sync(to_email: str, subject: str, body_text: str) -> Optional[str]:
    return _hybrid_send_email_sync(to_email=to_email, subject=subject, text_body=body_text)


def send_charge_office_desk_otp(
    phone: Optional[str],
    email: Optional[str],
    station: str,
    region: str,
    desk_label: str,
    officer_name: str,
    otp_code: str,
    expiry_minutes: int,
) -> Dict[str, Any]:
    """Delivers the desk OTP out-of-band via SMS (primary) and/or Email (backup/parallel)."""
    clean_station = (station or "HQ").strip().upper()
    clean_region = (region or "KMP").strip().upper()
    clean_desk = (desk_label or "DESK").strip().upper()
    clean_officer = (officer_name or "DESK OFFICER").strip().upper()

    e164_phone = normalize_otp_phone(phone)
    clean_email = (email or "").strip()
    has_valid_email = _is_valid_email(clean_email)

    at_configured = bool(
        _first_env("AT_USERNAME", "AFRICASTALKING_USERNAME")
        and _first_env("AT_API_KEY", "AFRICASTALKING_API_KEY")
    )
    twilio_configured = bool(
        _first_env("TWILIO_ACCOUNT_SID")
        and _first_env("TWILIO_AUTH_TOKEN")
        and _first_env("TWILIO_FROM_NUMBER")
    )
    print(
        f"🔎 Desk OTP check [{clean_station} {clean_desk}]: "
        f"phone_raw={phone!r} -> e164={e164_phone!r}, "
        f"email_valid={has_valid_email}, "
        f"at_configured={at_configured}, twilio_configured={twilio_configured}"
    )

    sms_text = (
        f"UPF {clean_station} {clean_desk}: {clean_officer}, your desk verification "
        f"code is {otp_code}. Valid for {expiry_minutes} mins."
    )
    email_subject = f"UPF CSDMS — {clean_station} {clean_desk} Desk Verification Code"
    email_body = "\n".join([
        "UGANDA POLICE FORCE - CSDMS",
        f"Station / Region: {clean_station} ({clean_region})",
        f"Desk: {clean_desk}",
        f"Officer: {clean_officer}",
        "",
        f"Charge Office Desk Verification Code: {otp_code}",
        f"Valid for {expiry_minutes} minutes (single use).",
    ])

    channels_sent = []
    sms_mode = None
    email_mode = None

    if e164_phone:
        try:
            sms_mode = _send_at_sms_sync(e164_phone, sms_text) or _send_twilio_sms_sync(
                e164_phone, sms_text
            )
            if sms_mode:
                channels_sent.append("SMS")
        except Exception as exc:
            print(f"⚠️ Desk OTP SMS delivery error: {exc}")

    if has_valid_email:
        try:
            email_mode = _send_email_sync(clean_email, email_subject, email_body)
            if email_mode:
                channels_sent.append("EMAIL")
        except Exception as exc:
            print(f"⚠️ Desk OTP Email delivery error: {exc}")

    if not channels_sent and _first_env("DESK_OTP_ALLOW_LOG_FALLBACK").lower() in ("1", "true", "yes"):
        print(f"🔐 [DESK OTP LOG FALLBACK] {clean_station} {clean_desk} ({clean_officer}): {otp_code}")
        return {
            "sent": True,
            "mode": "RENDER_LOG_FALLBACK",
            "channels": ["SERVER_LOG"],
            "masked_phone": mask_otp_phone(e164_phone),
            "masked_email": mask_otp_email(clean_email),
        }

    if not channels_sent:
        return {
            "sent": False,
            "mode": "NO_CHANNEL_CONFIGURED_OR_REACHABLE",
            "channels": [],
            "masked_phone": mask_otp_phone(e164_phone),
            "masked_email": mask_otp_email(clean_email),
        }

    return {
        "sent": True,
        "mode": "+".join(filter(None, [sms_mode, email_mode])),
        "channels": channels_sent,
        "masked_phone": mask_otp_phone(e164_phone),
        "masked_email": mask_otp_email(clean_email),
    }


async def send_charge_office_desk_otp_async(
    phone: Optional[str],
    email: Optional[str],
    station: str,
    region: str,
    desk_label: str,
    officer_name: str,
    otp_code: str,
    expiry_minutes: int,
) -> Dict[str, Any]:
    return await asyncio.to_thread(
        send_charge_office_desk_otp,
        phone=phone,
        email=email,
        station=station,
        region=region,
        desk_label=desk_label,
        officer_name=officer_name,
        otp_code=otp_code,
        expiry_minutes=expiry_minutes,
    )
