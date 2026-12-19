# services/hybrid_mailer.py
import asyncio
import os
import re
import smtplib
import socket
import ssl
import threading
from email.message import EmailMessage
from typing import List, Optional, Union

import httpx
from fastapi_mail import ConnectionConfig


def _first_env(*keys: str, default: str = "") -> str:
    for key in keys:
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return default


def strip_html(html_str: str) -> str:
    clean = re.sub(r"<.*?>", " ", str(html_str or ""))
    return re.sub(r"\s+", " ", clean).strip()


def _create_ipv4_socket(host: str, port: int, timeout: float) -> socket.socket:
    """Forces IPv4 resolution so Render containers don't fail on unreachable IPv6 routes."""
    last_err = None
    for res in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        af, socktype, proto, _, sa = res
        sock = None
        try:
            sock = socket.socket(af, socktype, proto)
            sock.settimeout(timeout)
            sock.connect(sa)
            return sock
        except OSError as exc:
            last_err = exc
            if sock:
                sock.close()
    raise last_err or OSError(f"Could not resolve IPv4 address for {host}:{port}")


class _IPv4SMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _create_ipv4_socket(host, port, timeout)


class _IPv4SMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        sock = _create_ipv4_socket(host, port, timeout)
        return self.context.wrap_socket(sock, server_hostname=self._host)


def build_smtp_config() -> ConnectionConfig:
    """Builds a safe FastMail ConnectionConfig that never sends onboarding@resend.dev to Gmail."""
    smtp_user = _first_env("MAIL_USERNAME", "SMTP_USER", "GMAIL_USER")
    smtp_pass = _first_env("MAIL_PASSWORD", "SMTP_PASSWORD", "GMAIL_APP_PASSWORD")
    smtp_host = _first_env("MAIL_SERVER", "SMTP_HOST", default="smtp.gmail.com")
    smtp_port = int(_first_env("MAIL_PORT", "SMTP_PORT", default="465"))
    raw_from = _first_env("MAIL_FROM", "SMTP_FROM_EMAIL", "OFFICIAL_FROM_EMAIL")

    smtp_from = (
        smtp_user
        if (not raw_from or raw_from.lower().endswith("@resend.dev"))
        else raw_from
    ) or "no-reply@upf.go.ug"

    use_ssl = smtp_port == 465
    return ConnectionConfig(
        MAIL_USERNAME=smtp_user,
        MAIL_PASSWORD=smtp_pass,
        MAIL_FROM=smtp_from,
        MAIL_PORT=smtp_port,
        MAIL_SERVER=smtp_host,
        MAIL_STARTTLS=not use_ssl,
        MAIL_SSL_TLS=use_ssl,
        USE_CREDENTIALS=bool(smtp_user and smtp_pass),
        VALIDATE_CERTS=True,
    )


def _send_via_resend_sync(
    recipient: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
    force_attempt: bool = False,
) -> Optional[str]:
    api_key = _first_env("RESEND_API_KEY")
    if not api_key:
        return None

    configured_from = _first_env("RESEND_FROM_EMAIL", "OFFICIAL_FROM_EMAIL", "MAIL_FROM")
    resend_from = (
        "onboarding@resend.dev"
        if (not configured_from or configured_from.lower().endswith("@gmail.com"))
        else configured_from
    )
    resend_owner = _first_env("RESEND_OWNER_EMAIL").lower()
    is_sandbox = resend_from.lower().endswith("@resend.dev")

    if not force_attempt and is_sandbox and resend_owner and recipient.lower() != resend_owner:
        return None

    payload = {
        "from": resend_from,
        "to": [recipient],
        "subject": subject,
        "text": text_body or strip_html(html_body or ""),
    }
    if html_body:
        payload["html"] = html_body

    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            "https://api.resend.com/emails",
            json=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        resp.raise_for_status()
    return "RESEND_API"


def _send_via_gmail_relay_sync(
    recipient: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
) -> Optional[str]:
    """HTTPS fallback (port 443) via Google Apps Script / Gmail webhook when SMTP ports are blocked."""
    relay_url = _first_env("GMAIL_RELAY_URL")
    if not relay_url:
        return None

    relay_secret = _first_env("GMAIL_RELAY_SECRET")
    payload = {
        "secret": relay_secret,
        "to": recipient,
        "subject": subject,
        "text": text_body or strip_html(html_body or ""),
        "html": html_body or "",
    }
    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        resp = client.post(relay_url, json=payload)
        resp.raise_for_status()
    return "GMAIL_HTTPS_RELAY"


def _send_via_smtp_sync(
    recipient: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
) -> Optional[str]:
    smtp_user = _first_env("MAIL_USERNAME", "SMTP_USER", "GMAIL_USER")
    smtp_pass = _first_env("MAIL_PASSWORD", "SMTP_PASSWORD", "GMAIL_APP_PASSWORD")
    smtp_host = _first_env("MAIL_SERVER", "SMTP_HOST", default="smtp.gmail.com" if (smtp_user and smtp_pass) else "")
    if not smtp_host or not smtp_user or not smtp_pass:
        return None

    raw_from = _first_env("MAIL_FROM", "SMTP_FROM_EMAIL", "OFFICIAL_FROM_EMAIL")
    smtp_from = smtp_user if (not raw_from or raw_from.lower().endswith("@resend.dev")) else raw_from
    preferred_port = int(_first_env("MAIL_PORT", "SMTP_PORT", default="465"))
    ports_to_try = [preferred_port, 587 if preferred_port == 465 else 465]
    tls_context = ssl.create_default_context()

    last_err = None
    for port in ports_to_try:
        try:
            msg = EmailMessage()
            msg["From"] = smtp_from
            msg["To"] = recipient
            msg["Subject"] = subject
            msg.set_content(text_body or strip_html(html_body or ""))
            if html_body:
                msg.add_alternative(html_body, subtype="html")

            if port == 465:
                with _IPv4SMTP_SSL(smtp_host, port, timeout=15, context=tls_context) as server:
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            else:
                with _IPv4SMTP(smtp_host, port, timeout=15) as server:
                    server.ehlo()
                    server.starttls(context=tls_context)
                    server.ehlo()
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
            return f"GMAIL_SMTP:{port}" if "gmail.com" in smtp_host.lower() else f"SMTP:{port}"
        except Exception as exc:
            last_err = exc

    if last_err:
        raise last_err
    return None


def send_email_sync(
    to_email: str,
    subject: str,
    text_body: str = "",
    html_body: Optional[str] = None,
) -> Optional[str]:
    """Sends via Resend API first, falling back to Gmail HTTPS Relay and IPv4 Gmail SMTP (465/587)."""
    recipient = (to_email or "").strip()
    if not recipient or "@" not in recipient:
        return None

    provider_pref = _first_env("EMAIL_PROVIDER", default="hybrid").lower()
    last_exc: Optional[Exception] = None
    tried_resend = False

    if provider_pref != "smtp":
        try:
            via = _send_via_resend_sync(recipient, subject, text_body, html_body)
            if via:
                return via
        except Exception as exc:
            tried_resend = True
            last_exc = exc
            print(f"⚠️ Resend failed for {recipient}, falling back to Gmail: {exc}")

    try:
        via = _send_via_gmail_relay_sync(recipient, subject, text_body, html_body)
        if via:
            return via
    except Exception as exc:
        last_exc = exc
        print(f"⚠️ Gmail HTTPS relay failed for {recipient}, falling back to SMTP: {exc}")

    try:
        via = _send_via_smtp_sync(recipient, subject, text_body, html_body)
        if via:
            return via
    except Exception as exc:
        last_exc = exc
        print(f"⚠️ SMTP failed for {recipient}: {exc}")

    if provider_pref != "smtp" and not tried_resend:
        try:
            via = _send_via_resend_sync(recipient, subject, text_body, html_body, force_attempt=True)
            if via:
                return via
        except Exception as exc:
            last_exc = exc

    if last_exc:
        raise last_exc
    return None


async def send_email_async(
    recipients: Union[str, List[str]],
    subject: str,
    html_body: str,
    text_body: Optional[str] = None,
) -> None:
    """Async multi-recipient dispatcher for FastAPI routes and background tasks."""
    targets = [recipients] if isinstance(recipients, str) else list(recipients or [])
    clean_targets = [e.strip() for e in targets if e and "@" in e]
    for recipient in clean_targets:
        try:
            via = await asyncio.to_thread(
                send_email_sync,
                recipient,
                subject,
                text_body or strip_html(html_body),
                html_body,
            )
            if via:
                print(f"✅ Email dispatched to {recipient} via {via}")
            else:
                print(f"❌ No email provider succeeded for {recipient}")
        except Exception as exc:
            print(f"❌ Failed to dispatch email to {recipient}: {exc}")


def send_email_background(
    recipients: Union[str, List[str]],
    subject: str,
    html_body: str,
    text_body: Optional[str] = None,
) -> None:
    """Fire-and-forget daemon thread wrapper."""
    threading.Thread(
        target=lambda: asyncio.run(send_email_async(recipients, subject, html_body, text_body)),
        daemon=True,
    ).start()
