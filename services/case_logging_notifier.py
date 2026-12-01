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


def generate_random_pdf_password(length: int = 8) -> str:
    """Generates a cryptographically random, unambiguous 8-character password."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def normalize_international_phone(phone: str | None) -> str | None:
    """
    Normalizes local or foreign phone numbers into E.164 format (+256..., +254..., +44..., +1...).
    Preserves explicit '+' or '00' international prefixes and only applies DEFAULT_PHONE_COUNTRY_CODE
    when no international prefix is given and the number starts with a single local trunk '0'.
    """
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


def build_encrypted_statement_pdf(
    case_ref: str,
    station: str,
    region: str,
    recorded_at: str,
    complainant_name: str,
    statement_text: str,
    recorded_by: str,
    pdf_password: str,
) -> bytes:
    """Builds an official case & statement receipt PDF encrypted with AES-256."""
    raw_buf = io.BytesIO()
    c = canvas.Canvas(raw_buf, pagesize=A4)
    width, height = A4

    y = height - 50
    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, y, "UGANDA POLICE FORCE — NCCC CASE & STATEMENT RECEIPT")
    y -= 20
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, f"CASE REFERENCE NO: {case_ref}   |   STATION: {station} ({region})")
    y -= 15
    c.setFont("Helvetica", 9)
    c.drawString(50, y, f"RECORDED AT: {recorded_at}   |   RECORDED BY: {recorded_by}")
    y -= 15
    c.drawString(50, y, f"COMPLAINANT / WITNESS: {complainant_name}")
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
):
    """
    Case Logging Notifier:
    Dispatches Case Reference Number via SMS/Email and attaches an AES-256 encrypted
    statement PDF with a system-generated random password when a statement is recorded.
    """
    if not is_complainant:
        return