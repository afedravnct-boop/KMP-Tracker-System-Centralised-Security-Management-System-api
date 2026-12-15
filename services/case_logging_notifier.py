# services/case_logging_notifier.py
import os
import io
import re
import base64
import secrets
import smtplib
from email.message import EmailMessage
from datetime import datetime
import pytz
import httpx
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

EAT_TZ = pytz.timezone("Africa/Nairobi")


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return str(val).strip().lower() in {"1", "true", "yes", "on"}


def generate_random_pdf_password(length: int = 8) -> str:
    """Generates a cryptographically random, unambiguous 8-character password."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def normalize_international_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    raw = str(phone).strip()
    if not raw:
        return None

    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None

    if has_plus:
        e164 = f"+{digits}"
    elif digits.startswith("00") and len(digits) > 4:
        e164 = f"+{digits[2:]}"
    else:
        default_cc = re.sub(r"\D", "", os.getenv("DEFAULT_PHONE_COUNTRY_CODE", "256"))
        if digits.startswith("0") and not digits.startswith("00") and len(digits) >= 8 and default_cc:
            e164 = f"+{default_cc}{digits[1:]}"
        else:
            e164 = f"+{digits}"

    digit_count = len(e164) - 1
    if digit_count < 7 or digit_count > 15:
        return None
    return e164


def format_notification_message(
    case_ref: str,
    station: str,
    region: str,
    client_name: str,
    client_phone: str | None,
    client_email: str | None,
    recorded_by: str,
    offence: str | None = None,
    stage: str = "INITIAL_LOGGING",
    next_step: str | None = None,
    new_status: str | None = None,
    court_hearing_date: str | None = None,
    recorded_at: str | None = None,
    pdf_password: str | None = None,
    has_pdf_attachment: bool = False,
) -> str:
    """Formats the exact UPF client notification copy for storage and dispatch."""
    clean_ref = (case_ref or "N/A").strip().upper()
    clean_offence = (offence or "").strip().upper()
    full_case_ref = f"{clean_ref} - {clean_offence}" if clean_offence else clean_ref

    clean_station = (station or "HQ").strip().upper()
    clean_region = (region or "KMP").strip().upper()
    clean_name = (client_name or "COMPLAINANT").strip().upper()
    clean_officer = (recorded_by or "DUTY OFFICER").strip().upper()
    ts = recorded_at or datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")

    normalized_phone = normalize_international_phone(client_phone)
    clean_email = (client_email or "").strip()

    complainant_details = []
    if normalized_phone:
        complainant_details.append(f"Phone: {normalized_phone}")
    if clean_email:
        complainant_details.append(f"Email: {clean_email}")

    lines = [
        "UGANDA POLICE FORCE",
        f"{clean_station} ({clean_region})",
        "",
        f"Dear {clean_name},",
        *complainant_details,
        "",
    ]

    if stage == "STATUS_UPDATE":
        status_upper = (new_status or "UPDATED").strip().upper()
        lines.extend([
            f"Your case status has been updated on {ts}.",
            f"Case Reference Number: {full_case_ref}",
            f"Current Status: {status_upper}",
        ])
        if status_upper == "FILE SANCTIONED":
            hearing_str = (court_hearing_date or "TO BE COMMUNICATED BY COURT / O/C").strip().upper()
            lines.append(f"Date of Court Hearing: {hearing_str}")
        lines.append(f"Updated By: {clean_officer}")
    elif stage == "STATEMENT_RECORDED":
        clean_next_step = (next_step or "AWAITING FURTHER POLICE INVESTIGATION").strip().upper()
        lines.extend([
            f"Your official statement for the case previously reported at {clean_station} ({clean_region}) has been recorded on {ts}.",
            f"Case Reference Number: {full_case_ref}",
            f"Next Step / Action Status: {clean_next_step}",
            f"Recorded By: {clean_officer}",
        ])
    else:
        lines.extend([
            f"Your case has been logged at {clean_station} ({clean_region}) on {ts}.",
            f"Case Reference Number: {full_case_ref}",
            f"Recorded By: {clean_officer}",
        ])

    if has_pdf_attachment and pdf_password:
        lines.extend([
            "",
            "An AES-256 encrypted copy of your recorded statement is attached to this email.",
            f"PDF Unlock Password: {pdf_password}",
        ])

    lines.extend([
        "",
        "Keep this Case Reference Number for future follow-up.",
        "Uganda Police Force - CSDMS",
    ])
    return "\n".join(lines)


def build_encrypted_statement_pdf(
    case_ref: str,
    station: str,
    region: str,
    recorded_at: str,
    complainant_name: str,
    statement_text: str,
    recorded_by: str,
    pdf_password: str,
    next_step: str | None = None,
) -> bytes:
    """Builds an official case & statement receipt PDF encrypted with AES-256."""
    raw_buf = io.BytesIO()
    c = canvas.Canvas(raw_buf, pagesize=A4)
    width, height = A4

    y = height - 50
    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, y, "UGANDA POLICE FORCE — CSDMS CASE & STATEMENT RECEIPT")
    y -= 20
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, f"CASE REFERENCE NO: {case_ref}   |   STATION: {station} ({region})")
    y -= 15
    c.setFont("Helvetica", 9)
    c.drawString(50, y, f"RECORDED AT: {recorded_at}   |   RECORDED BY: {recorded_by}")
    y -= 15
    c.drawString(50, y, f"COMPLAINANT: {complainant_name}")
    if next_step:
        y -= 15
        c.setFont("Helvetica-Bold", 9)
        c.drawString(50, y, f"NEXT STEP / ACTION: {next_step.strip().upper()}")
    y -= 12
    c.line(50, y, width - 50, y)
    y -= 22

    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, "RECORDED STATEMENT:")
    y -= 16
    c.setFont("Helvetica", 10)

    for paragraph in (statement_text or "").splitlines():
        words = paragraph.split(" ")
        line = ""
        for w in words:
            test = f"{line} {w}".strip()
            if c.stringWidth(test, "Helvetica", 10) <= (width - 100):
                line = test
            else:
                c.drawString(50, y, line)
                y -= 14
                line = w
                if y < 60:
                    c.showPage()
                    y = height - 50
                    c.setFont("Helvetica", 10)
        if line:
            c.drawString(50, y, line)
            y -= 14
        y -= 4
        if y < 60:
            c.showPage()
            y = height - 50
            c.setFont("Helvetica", 10)

    c.save()
    raw_buf.seek(0)

    reader = PdfReader(raw_buf)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(
        user_password=pdf_password,
        owner_password=secrets.token_urlsafe(16),
        algorithm="AES-256",
    )

    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    return enc_buf.getvalue()


async def _send_africas_talking_sms(to_phone: str, message: str) -> str:
    username = (os.getenv("AFRICASTALKING_USERNAME") or "sandbox").strip()
    api_key = (os.getenv("AFRICASTALKING_API_KEY") or "").strip()
    sender_id = (os.getenv("AFRICASTALKING_SENDER_ID") or "").strip()

    if not api_key:
        return "SKIPPED (missing AFRICASTALKING_API_KEY)"

    url = (
        "https://api.sandbox.africastalking.com/version1/messaging"
        if username.lower() == "sandbox"
        else "https://api.africastalking.com/version1/messaging"
    )

    payload = {"username": username, "to": to_phone, "message": message}
    if sender_id:
        payload["from"] = sender_id

    headers = {"apiKey": api_key, "Accept": "application/json"}

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, data=payload, headers=headers)
        if resp.status_code >= 400:
            return f"ERROR ({resp.status_code}: {resp.text.strip()})"
    data = resp.json()

    recipients = data.get("SMSMessageData", {}).get("Recipients", [])
    if recipients:
        first = recipients[0]
        return f"{first.get('status', 'SENT')} ({first.get('statusCode', resp.status_code)})"
    return f"SENT ({resp.status_code})"


def _send_smtp_with_attachment_sync(
    to_email: str,
    subject: str,
    body_text: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str = "statement_receipt.pdf",
) -> str | None:
    smtp_user = (
        os.getenv("SMTP_USER")
        or os.getenv("SMTP_USERNAME")
        or os.getenv("MAIL_USERNAME")
        or os.getenv("GMAIL_USER")
        or ""
    ).strip()
    smtp_pass = (
        os.getenv("SMTP_PASSWORD")
        or os.getenv("SMTP_PASS")
        or os.getenv("MAIL_PASSWORD")
        or os.getenv("GMAIL_APP_PASSWORD")
        or ""
    ).strip()
    smtp_host = (
        os.getenv("SMTP_HOST")
        or os.getenv("SMTP_SERVER")
        or os.getenv("MAIL_SERVER")
        or ("smtp.gmail.com" if (smtp_user and smtp_pass) else "")
    ).strip()
    if not smtp_host:
        return None

    raw_from = (
        os.getenv("SMTP_FROM_EMAIL")
        or os.getenv("MAIL_FROM")
        or os.getenv("OFFICIAL_FROM_EMAIL")
        or ""
    ).strip()
    smtp_from = smtp_user if (not raw_from or raw_from.lower().endswith("@resend.dev")) else raw_from
    if not smtp_from:
        return None

    preferred_port = int((os.getenv("SMTP_PORT") or os.getenv("MAIL_PORT") or "587").strip())
    ports_to_try = [preferred_port, 465 if preferred_port == 587 else 587]

    last_err = None
    for port in ports_to_try:
        try:
            msg = EmailMessage()
            msg["From"] = smtp_from
            msg["To"] = to_email
            msg["Subject"] = subject
            msg.set_content(body_text)

            if pdf_bytes:
                msg.add_attachment(
                    pdf_bytes,
                    maintype="application",
                    subtype="pdf",
                    filename=pdf_filename,
                )

            if port == 465:
                with smtplib.SMTP_SSL(smtp_host, port, timeout=20) as server:
                    if smtp_user and smtp_pass:
                        server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(smtp_host, port, timeout=20) as server:
                    server.ehlo()
                    server.starttls()
                    if smtp_user and smtp_pass:
                        server.login(smtp_user, smtp_pass)
                    server.send_message(msg)

            label = "GMAIL_SMTP" if "gmail.com" in smtp_host.lower() else "SMTP"
            return f"SENT ({label}:{port})"
        except Exception as exc:
            last_err = exc

    if last_err:
        raise last_err
    return None


async def _send_email_notification(
    to_email: str,
    subject: str,
    body_text: str,
    pdf_bytes: bytes | None = None,
    pdf_filename: str = "statement_receipt.pdf",
) -> str:
    provider = (os.getenv("EMAIL_PROVIDER") or "hybrid").strip().lower()
    api_key = (os.getenv("RESEND_API_KEY") or "").strip()
    configured_from = (
        os.getenv("RESEND_FROM_EMAIL")
        or os.getenv("OFFICIAL_FROM_EMAIL")
        or os.getenv("MAIL_FROM")
        or "onboarding@resend.dev"
    ).strip()
    resend_from = (
        "onboarding@resend.dev"
        if (not configured_from or configured_from.lower().endswith("@gmail.com"))
        else configured_from
    )
    resend_owner = (os.getenv("RESEND_OWNER_EMAIL") or "").strip().lower()
    is_sandbox = resend_from.lower().endswith("@resend.dev")

    resend_err: Exception | None = None
    can_try_resend = bool(api_key) and provider != "smtp" and not (
        is_sandbox and resend_owner and to_email.strip().lower() != resend_owner
    )

    if can_try_resend:
        payload: dict = {
            "from": resend_from,
            "to": [to_email],
            "subject": subject,
            "text": body_text,
        }
        if pdf_bytes:
            payload["attachments"] = [
                {
                    "filename": pdf_filename,
                    "content": base64.b64encode(pdf_bytes).decode("ascii"),
                }
            ]

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post("https://api.resend.com/emails", json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            msg_id = data.get("id", "")
            return f"SENT ({resp.status_code}{f' id={msg_id}' if msg_id else ''})"
        except Exception as exc:
            resend_err = exc

    smtp_result = _send_smtp_with_attachment_sync(
        to_email=to_email,
        subject=subject,
        body_text=body_text,
        pdf_bytes=pdf_bytes,
        pdf_filename=pdf_filename,
    )
    if smtp_result:
        return smtp_result

    if resend_err:
        raise resend_err

    if not api_key:
        return "SKIPPED (missing RESEND_API_KEY and no SMTP configured)"
    return "SKIPPED (sandbox recipient not matching RESEND_OWNER_EMAIL and no SMTP configured)"


async def send_case_logging_notification(
    case_ref: str,
    station: str,
    region: str,
    client_name: str,
    client_phone: str | None,
    client_email: str | None,
    statement_text: str | None,
    recorded_by: str,
    is_complainant: bool = True,
    offence: str | None = None,
    stage: str = "INITIAL_LOGGING",
    next_step: str | None = None,
    recorded_at: str | None = None,
):
    if not is_complainant:
        return {"status": "SKIPPED (not complainant)"}

    clean_ref = (case_ref or "N/A").strip().upper()
    clean_offence = (offence or "").strip().upper()
    full_case_ref = f"{clean_ref} - {clean_offence}" if clean_offence else clean_ref

    clean_station = (station or "HQ").strip().upper()
    clean_region = (region or "KMP").strip().upper()
    clean_name = (client_name or "COMPLAINANT").strip().upper()
    clean_officer = (recorded_by or "DUTY OFFICER").strip().upper()
    clean_statement = (statement_text or "").strip()
    ts = recorded_at or datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")

    sms_enabled = _env_bool("ENABLE_CLIENT_SMS", default=True)
    email_enabled = _env_bool("ENABLE_CLIENT_EMAIL", default=True)

    normalized_phone = normalize_international_phone(client_phone)
    clean_email = (client_email or "").strip()

    has_statement = bool(clean_statement)
    pdf_password = generate_random_pdf_password(8) if (has_statement and clean_email and email_enabled) else None
    pdf_bytes: bytes | None = None
    pdf_filename = f"Statement_Receipt_{re.sub(r'[^A-Za-z0-9]+', '_', clean_ref)}.pdf"

    if pdf_password:
        try:
            pdf_bytes = build_encrypted_statement_pdf(
                case_ref=full_case_ref,
                station=clean_station,
                region=clean_region,
                recorded_at=ts,
                complainant_name=clean_name,
                statement_text=clean_statement,
                recorded_by=clean_officer,
                pdf_password=pdf_password,
                next_step=next_step if stage == "STATEMENT_RECORDED" else None,
            )
        except Exception as pdf_err:
            print(f"❌ [CaseNotifier] Failed to build encrypted PDF for {full_case_ref}: {pdf_err}")
            pdf_bytes = None
            pdf_password = None

    results: dict = {
        "case_ref": full_case_ref,
        "stage": stage,
        "sms": "SKIPPED",
        "email": "SKIPPED",
    }

    # 1. SMS via Africa's Talking
    if not sms_enabled:
        results["sms"] = "SKIPPED (ENABLE_CLIENT_SMS is false)"
    elif not normalized_phone:
        results["sms"] = "SKIPPED (missing or invalid phone)"
    else:
        if stage == "STATEMENT_RECORDED":
            sms_msg = (
                f"UPF {clean_station}: Dear {clean_name}, your statement under Ref {full_case_ref} "
                f"was recorded on {ts}. Ref: {clean_ref}."
            )
        else:
            sms_msg = format_notification_message(
                case_ref=clean_ref,
                station=clean_station,
                region=clean_region,
                client_name=clean_name,
                client_phone=normalized_phone,
                client_email=clean_email,
                recorded_by=clean_officer,
                offence=clean_offence,
                stage=stage,
                next_step=next_step,
                recorded_at=ts,
                pdf_password=pdf_password,
                has_pdf_attachment=False,
            )
            if pdf_password:
                sms_msg += f"\nStatement PDF Password (sent to email): {pdf_password}"
        try:
            results["sms"] = await _send_africas_talking_sms(normalized_phone, sms_msg)
        except Exception as sms_err:
            results["sms"] = f"ERROR ({sms_err})"

    # 2. Email via Resend (or SMTP)
    if not email_enabled:
        results["email"] = "SKIPPED (ENABLE_CLIENT_EMAIL is false)"
    elif not clean_email:
        results["email"] = "SKIPPED (missing client_email)"
    else:
        stage_label = "Statement Recorded Receipt" if stage == "STATEMENT_RECORDED" else "Case Logging Receipt"
        subject = f"UPF ONLINE SD — {clean_station} | {stage_label}: {full_case_ref}"
        body_text = format_notification_message(
            case_ref=clean_ref,
            station=clean_station,
            region=clean_region,
            client_name=clean_name,
            client_phone=normalized_phone,
            client_email=clean_email,
            recorded_by=clean_officer,
            offence=clean_offence,
            stage=stage,
            next_step=next_step,
            recorded_at=ts,
            pdf_password=pdf_password,
            has_pdf_attachment=bool(pdf_bytes and pdf_password),
        )
        try:
            results["email"] = await _send_email_notification(
                to_email=clean_email,
                subject=subject,
                body_text=body_text,
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_filename,
            )
        except Exception as email_err:
            results["email"] = f"ERROR ({email_err})"

    print(f"📬 [CaseNotifier:{stage}] Ref={full_case_ref} | SMS={results['sms']} | Email={results['email']}")
    return results


async def send_case_status_notification(
    case_ref: str,
    station: str,
    region: str,
    client_name: str,
    client_phone: str | None,
    client_email: str | None,
    new_status: str,
    updated_by: str,
    offence: str | None = None,
    court_hearing_date: str | None = None,
    recorded_at: str | None = None,
):
    clean_ref = (case_ref or "N/A").strip().upper()
    clean_offence = (offence or "").strip().upper()
    full_case_ref = f"{clean_ref} - {clean_offence}" if clean_offence else clean_ref

    clean_station = (station or "HQ").strip().upper()
    clean_region = (region or "KMP").strip().upper()
    clean_name = (client_name or "COMPLAINANT").strip().upper()
    clean_officer = (updated_by or "DUTY OFFICER").strip().upper()
    clean_status = (new_status or "UPDATED").strip().upper()
    clean_hearing = (court_hearing_date or "").strip() or None
    ts = recorded_at or datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")

    sms_enabled = _env_bool("ENABLE_CLIENT_SMS", default=True)
    email_enabled = _env_bool("ENABLE_CLIENT_EMAIL", default=True)

    normalized_phone = normalize_international_phone(client_phone)
    clean_email = (client_email or "").strip()

    message_body = format_notification_message(
        case_ref=clean_ref,
        station=clean_station,
        region=clean_region,
        client_name=clean_name,
        client_phone=normalized_phone,
        client_email=clean_email,
        recorded_by=clean_officer,
        offence=clean_offence,
        stage="STATUS_UPDATE",
        new_status=clean_status,
        court_hearing_date=clean_hearing,
        recorded_at=ts,
    )

    results: dict = {
        "case_ref": full_case_ref,
        "stage": "STATUS_UPDATE",
        "status": clean_status,
        "court_hearing_date": clean_hearing,
        "sms": "SKIPPED",
        "email": "SKIPPED",
    }

    if not sms_enabled:
        results["sms"] = "SKIPPED (ENABLE_CLIENT_SMS is false)"
    elif not normalized_phone:
        results["sms"] = "SKIPPED (missing or invalid phone)"
    else:
        try:
            results["sms"] = await _send_africas_talking_sms(normalized_phone, message_body)
        except Exception as sms_err:
            results["sms"] = f"ERROR ({sms_err})"

    if not email_enabled:
        results["email"] = "SKIPPED (ENABLE_CLIENT_EMAIL is false)"
    elif not clean_email:
        results["email"] = "SKIPPED (missing client_email)"
    else:
        subject = f"UGANDA POLICE FORCE — {clean_station} | Case Status Update ({clean_status}): {full_case_ref}"
        try:
            results["email"] = await _send_email_notification(
                to_email=clean_email,
                subject=subject,
                body_text=message_body,
            )
        except Exception as email_err:
            results["email"] = f"ERROR ({email_err})"

    print(
        f"📬 [CaseNotifier:STATUS_UPDATE] Ref={full_case_ref} | Status={clean_status} "
        f"| SMS={results['sms']} | Email={results['email']}"
    )
    return results
