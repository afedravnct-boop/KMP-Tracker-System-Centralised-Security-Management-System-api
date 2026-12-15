# routers/weekly_briefing.py
import os
import asyncio
import re
import smtplib
import threading
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Optional

import httpx
import pytz
from fastapi_mail import ConnectionConfig, FastMail, MessageSchema
from sqlalchemy.orm import sessionmaker
from sqlalchemy import func, or_
from app.database import engine
from app import models


def _first_env(*keys: str, default: str = "") -> str:
    """Returns the first non-empty environment variable value among candidate keys."""
    for key in keys:
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return default


# 🟢 FIX: Moved Number() helper to the top so it is available globally throughout the module
def Number(val):
    try:
        return int(val or 0)
    except Exception:
        return 0


def get_model_safe(*names):
    """Safely fetch a model regardless of slight naming variations."""
    for name in names:
        if hasattr(models, name):
            return getattr(models, name)
    return None


def strip_html_tags(text_str: str) -> str:
    if not text_str:
        return ""
    clean_text = re.sub(r'<.*?>', ' ', str(text_str))
    clean_text = re.sub(r'(?i)&nbsp;', ' ', clean_text)
    clean_text = re.sub(r'(?i)&amp;', '&', clean_text)
    clean_text = re.sub(r'(?i)&quot;', '"', clean_text)
    clean_text = re.sub(r'(?i)&#39;', "'", clean_text)
    return re.sub(r'\s+', ' ', clean_text).strip()


def _build_default_mail_conf() -> Optional[ConnectionConfig]:
    """Builds a fallback FastMail ConnectionConfig from existing .env credentials."""
    smtp_user = _first_env("MAIL_USERNAME", "SMTP_USER", "SMTP_USERNAME", "GMAIL_USER", "GMAIL_USERNAME")
    smtp_pass = _first_env("MAIL_PASSWORD", "SMTP_PASSWORD", "SMTP_PASS", "GMAIL_PASSWORD", "GMAIL_APP_PASSWORD")
    smtp_host = _first_env(
        "MAIL_SERVER",
        "SMTP_HOST",
        "SMTP_SERVER",
        default="smtp.gmail.com" if (smtp_user and smtp_pass) else "",
    )
    if not smtp_host or not smtp_user or not smtp_pass:
        return None

    smtp_port = int(_first_env("MAIL_PORT", "SMTP_PORT", default="587"))
    raw_from = _first_env("MAIL_FROM", "SMTP_FROM_EMAIL", "OFFICIAL_FROM_EMAIL")
    # Prevent onboarding@resend.dev from being used as the SMTP From header
    smtp_from = smtp_user if (not raw_from or raw_from.lower().endswith("@resend.dev")) else raw_from

    use_ssl = smtp_port == 465
    return ConnectionConfig(
        MAIL_USERNAME=smtp_user,
        MAIL_PASSWORD=smtp_pass,
        MAIL_FROM=smtp_from,
        MAIL_PORT=smtp_port,
        MAIL_SERVER=smtp_host,
        MAIL_STARTTLS=not use_ssl,
        MAIL_SSL_TLS=use_ssl,
        USE_CREDENTIALS=True,
        VALIDATE_CERTS=True,
    )


async def _try_resend_html(
    client: httpx.AsyncClient,
    to_email: str,
    subject: str,
    html_body: str,
    plain_text: str,
    force_attempt: bool = False,
) -> Optional[str]:
    api_key = _first_env("RESEND_API_KEY")
    if not api_key:
        return None

    configured_from = _first_env("RESEND_FROM_EMAIL", "OFFICIAL_FROM_EMAIL", "MAIL_FROM")
    if not configured_from or configured_from.lower().endswith("@gmail.com"):
        resend_from = "onboarding@resend.dev"
    else:
        resend_from = configured_from

    resend_owner = _first_env("RESEND_OWNER_EMAIL").lower()
    is_sandbox = resend_from.lower().endswith("@resend.dev")

    if not force_attempt and is_sandbox and resend_owner and to_email.strip().lower() != resend_owner:
        return None

    resp = await client.post(
        "https://api.resend.com/emails",
        json={
            "from": resend_from,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": plain_text,
        },
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    resp.raise_for_status()
    return "RESEND_API"


def _send_html_smtp_sync(to_email: str, subject: str, html_body: str, plain_text: str) -> Optional[str]:
    smtp_user = _first_env("SMTP_USER", "SMTP_USERNAME", "MAIL_USERNAME", "GMAIL_USER", "GMAIL_USERNAME")
    smtp_pass = _first_env("SMTP_PASSWORD", "SMTP_PASS", "MAIL_PASSWORD", "GMAIL_PASSWORD", "GMAIL_APP_PASSWORD")
    smtp_host = _first_env(
        "SMTP_HOST",
        "SMTP_SERVER",
        "MAIL_SERVER",
        default="smtp.gmail.com" if (smtp_user and smtp_pass) else "",
    )
    if not smtp_host:
        return None

    smtp_port = int(_first_env("SMTP_PORT", "MAIL_PORT", default="587"))
    raw_from = _first_env("SMTP_FROM_EMAIL", "MAIL_FROM", "OFFICIAL_FROM_EMAIL")
    smtp_from = smtp_user if (not raw_from or raw_from.lower().endswith("@resend.dev")) else raw_from
    if not smtp_from:
        return None

    msg = EmailMessage()
    msg["From"] = smtp_from
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(plain_text)
    msg.add_alternative(html_body, subtype="html")

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
            if smtp_user and smtp_pass:
                server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            if smtp_user and smtp_pass:
                server.login(smtp_user, smtp_pass)
            server.send_message(msg)

    return "GMAIL_SMTP" if "gmail.com" in smtp_host.lower() else "SMTP_DIRECT"


def run_weekly_tactical_briefing_job(
    conf: Optional[ConnectionConfig] = None,
    manual_dispatcher: dict = None,
    brief_type: str = "ALL",
):
    eat_tz = pytz.timezone('Africa/Nairobi')
    now_eat = datetime.now(eat_tz).replace(tzinfo=None)
    one_week_ago = now_eat - timedelta(days=7)
    one_week_ago_str = one_week_ago.strftime("%Y-%m-%d")

    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()

    email_payloads = []

    try:
        active_users = db.query(models.Users).filter(
            models.Users.is_approved == True,
            models.Users.email != None,
            models.Users.email != ""
        ).all()

        CrimeModel = get_model_safe('Crime_Reports', 'CrimeReports', 'crime_reports')
        AgricSummaryModel = get_model_safe('Agricultural_Crime_Summary', 'AgriculturalCrimeSummary')
        StoryModel = get_model_safe('Success_Stories', 'SuccessStories')
        StatsModel = get_model_safe('Operational_Statistics', 'OperationalStatistics')
        LockupModel = get_model_safe('LockupMatrix', 'lockup_matrix')
        AccidentsModel = get_model_safe('Accidents_Statistics', 'AccidentsStatistics')

        for user in active_users:
            station = str(user.station or "").strip().upper()
            region = str(user.region or "").strip().upper()
            is_global = user.role in ['SUPER_ADMIN', 'ADMIN', 'RPC'] or region in ['KMP HEADQUARTERS', 'POLICE HEADQUARTERS']

            total_criminal_cases = 0
            total_agric_cases = 0
            total_success_stories = 0
            agric_success_stories = 0
            total_arrests = 0

            # Fire Incident Metrics
            fire_incidents_count = 0
            fire_casualties = 0

            # Detention & Human Rights Metrics
            overstayed_detainees = 0
            female_custody_total = 0
            juveniles_custody_total = 0
            overstayed_details_list = []

            # Traffic Accidents Metrics
            total_crashes = 0
            fatal_crashes = 0
            accident_victims = 0

            # Filter Logic Based on requested brief_type
            if CrimeModel:
                cq = db.query(CrimeModel).filter(CrimeModel.date >= one_week_ago_str)
                if not is_global:
                    cq = cq.filter(func.upper(CrimeModel.station) == station)

                if brief_type == "ROBBERIES":
                    cq = cq.filter(CrimeModel.offence.ilike('%ROBBERY%'))
                elif brief_type == "AGRIC_CRIMES":
                    cq = cq.filter(func.upper(CrimeModel.category) == 'AGRIC_CRIME')
                elif brief_type == "SUDDEN_DEATHS":
                    cq = cq.filter(or_(CrimeModel.offence.ilike('%DEATH%'), CrimeModel.offence.ilike('%HOMICIDE%'), CrimeModel.offence.ilike('%MURDER%')))

                if brief_type != "ARRESTS":
                    crime_list = cq.all()
                    total_criminal_cases = len(crime_list)

                    # Intelligent Fire Incident Parser
                    fire_keywords = ["fire", "arson", "burnt", "flames", "inferno", "scorch"]
                    for cr in crime_list:
                        narrative = str(getattr(cr, 'narrative', '') or "").lower()
                        offence = str(getattr(cr, 'offence', '') or "").lower()
                        if any(kw in narrative or kw in offence for kw in fire_keywords):
                            fire_incidents_count += 1
                            cas_match = re.search(r'(\d+)\s*(?:casualties|casualty|dead|deaths|injured|injury|burnt|victims)', narrative)
                            if cas_match:
                                fire_casualties += int(cas_match.group(1))

                    if hasattr(CrimeModel, 'category') and brief_type in ["ALL", "AGRIC_CRIMES"]:
                        total_agric_cases += sum(1 for cr in crime_list if str(getattr(cr, 'category', '')).upper() == 'AGRIC_CRIME')

            if AgricSummaryModel and brief_type in ["ALL", "AGRIC_CRIMES"]:
                aq = db.query(AgricSummaryModel).filter(AgricSummaryModel.date >= one_week_ago_str)
                if not is_global:
                    aq = aq.filter(func.upper(AgricSummaryModel.station) == station)
                total_agric_cases += aq.count()

            if StoryModel and brief_type != "ARRESTS":
                sq = db.query(StoryModel).filter(StoryModel.date >= one_week_ago_str)
                if not is_global:
                    sq = sq.filter(func.upper(StoryModel.station) == station)
                story_list = sq.all()
                total_success_stories = len(story_list)
                if hasattr(StoryModel, 'category'):
                    agric_success_stories = sum(1 for st in story_list if str(getattr(st, 'category', '')).upper() == 'AGRIC_CRIME')

            combined_agric_total = total_agric_cases + agric_success_stories

            if StatsModel:
                stat_q = db.query(func.sum(StatsModel.arrested)).filter(StatsModel.date >= one_week_ago_str)
                if not is_global:
                    stat_q = stat_q.filter(func.upper(StatsModel.station) == station)
                total_arrests = stat_q.scalar() or 0

            # Lockup & Detention Audit Integration with Precise Location Pinpointing
            if LockupModel:
                lq = db.query(LockupModel).filter(LockupModel.date >= one_week_ago_str)
                if not is_global:
                    lq = lq.filter(func.upper(LockupModel.station) == station)
                lockup_list = lq.all()
                for lck in lockup_list:
                    d3Plus = Number(getattr(lck, 'detention_3days_over', 0))
                    if d3Plus > 0:
                        overstayed_detainees += d3Plus
                        stn_name = getattr(lck, 'station', 'UNKNOWN STATION')
                        overstayed_details_list.append(f"• {stn_name}: {d3Plus} overstayed suspect(s)")

                    female_custody_total += Number(getattr(lck, 'female_count', 0)) + Number(getattr(lck, 'female_juvenile_count', 0))
                    juveniles_custody_total += Number(getattr(lck, 'female_juvenile_count', 0)) + Number(getattr(lck, 'male_juvenile_count', 0))

            overstayed_location_breakdown = "<br/>".join(overstayed_details_list) if overstayed_details_list else "None recorded across stations."

            # Traffic Accidents Statistics Integration
            if AccidentsModel:
                acc_q = db.query(AccidentsModel).filter(AccidentsModel.date >= one_week_ago_str)
                if not is_global:
                    acc_q = acc_q.filter(func.upper(AccidentsModel.station) == station)
                acc_list = acc_q.all()
                total_crashes = len(acc_list)
                for acc in acc_list:
                    fatal_crashes += Number(getattr(acc, 'fatal', 0))
                    accident_victims += Number(getattr(acc, 'victims', 0))

            dispatch_type_label = "AUTOMATED MONDAY DISPATCH"
            email_subject = f"Weekly Command Briefing & Situation Report: {station}"

            if manual_dispatcher:
                dispatch_type_label = f"MANUALLY DISPATCHED BY COMMANDER: {manual_dispatcher.get('rank', '')} {manual_dispatcher.get('name', '')} ({manual_dispatcher.get('fnum', '')})"

            if brief_type == "ROBBERIES":
                email_subject = f"TACTICAL ALERT: Robberies & Aggravated Offences Report - {station}"
            elif brief_type == "AGRIC_CRIMES":
                email_subject = f"TACTICAL ALERT: Agricultural Crimes Report - {station}"
            elif brief_type == "SUDDEN_DEATHS":
                email_subject = f"TACTICAL ALERT: Homicides & Sudden Deaths Report - {station}"
            elif brief_type == "ARRESTS":
                email_subject = f"TACTICAL ALERT: Lock-up & Arrests Summary - {station}"

            html_body = f"""
            <div style='font-family: Arial, sans-serif; color: #1e293b; max-width: 650px; line-height: 1.5; border: 1px solid #e2e8f0; border-radius: 8px; padding: 20px;'>
                <div style='background-color: #0f172a; color: white; padding: 10px 15px; border-radius: 6px; margin-bottom: 15px;'>
                    <h2 style='margin: 0; font-size: 18px;'>📊 KMP TACTICAL SITUATION REPORT (SITREP)</h2>
                    <p style='margin: 5px 0 0 0; font-size: 12px; color: #94a3b8;'>FOCUS: {brief_type.replace('_', ' ')}</p>
                </div>
                
                <p><strong>Jurisdiction:</strong> {station} ({region})</p>
                <p><strong>Receiving Officer:</strong> {user.rank} {user.name} ({user.fnum})</p>
                
                <div style='background-color: #f8fafc; border-left: 4px solid #3b82f6; padding: 10px 15px; margin: 15px 0;'>
                    <strong style='color: #1d4ed8; font-size: 11px; text-transform: uppercase;'>DISPATCH AUDIT TRAIL:</strong><br/>
                    <span style='font-family: monospace; font-size: 12px; font-weight: bold;'>{dispatch_type_label}</span>
                </div>
                
                <h3 style='color: #1e3a8a; margin-bottom: 8px;'>1. Operational Metrics (Last 7 Days)</h3>
                <ul style='margin-top: 0; padding-left: 20px;'>
                    {'<li><strong>Filtered Incidents Logged:</strong> ' + str(total_criminal_cases) + '</li>' if brief_type not in ["ARRESTS", "AGRIC_CRIMES"] else ''}
                    {'<li><strong>Agricultural Crimes & Security Cases:</strong> ' + str(combined_agric_total) + '</li>' if brief_type in ["ALL", "AGRIC_CRIMES"] else ''}
                    <li><strong>Fire Outbreaks / Arson Incidents:</strong> {fire_incidents_count} (Casualties: {fire_casualties})</li>
                    <li><strong>Traffic Accidents Recorded:</strong> {total_crashes} (Fatal: {fatal_crashes} | Victims: {accident_victims})</li>
                    <li><strong>Total Suspects Arrested (Ops Stats):</strong> {int(total_arrests):,}</li>
                    <li><strong>Constitutional Overstays (3+ Days in Cells):</strong> {overstayed_detainees}</li>
                    <div style='margin-left: 15px; font-size: 11px; color: #991B1B; margin-bottom: 5px;'>
                        <strong>Specific Station Breakdown:</strong><br/>
                        {overstayed_location_breakdown}
                    </div>
                    <li><strong>Vulnerable Custody Count:</strong> Women: {female_custody_total} | Juveniles/Minors: {juveniles_custody_total}</li>
                    {'<li><strong>Operational Breakthroughs (Success Stories):</strong> ' + str(total_success_stories) + '</li>' if brief_type != "ARRESTS" else ''}
                </ul>

                <h3 style='color: #1e3a8a; margin-top: 20px; margin-bottom: 8px;'>2. Commander Directives & Notice</h3>
                <p style='font-size: 13px;'>Commanders across all levels are instructed to strictly implement and emphasize the following measures:</p>
                <ul style='margin-top: 0; padding-left: 20px; font-size: 13px;'>
                    <li>Intensify intelligence-led disruptive operations targeting habitual offenders and criminal networks.</li>
                    <li>Drive purpose-driven community mobilization and active public sensitisation.</li>
                    <li>Maintain visible, active foot patrols in vulnerable residential and commercial sectors.</li>
                    <li>Ensure rigorous, prosecution-led investigations for watertight court cases.</li>
                </ul>

                <p style='font-size: 10px; color: #64748b; margin-top: 30px; border-top: 1px solid #e2e8f0; padding-top: 10px; text-align: center;'>
                    Generated & dispatched by the KMP Centralised Security Data Management System.<br/>
                    Timestamp: {now_eat.strftime("%Y-%m-%d %H:%M:%S")} EAT
                </p>
            </div>
            """

            email_payloads.append({
                "email": user.email,
                "subject": email_subject,
                "body": html_body
            })

    except Exception as e:
        print(f"❌ Failed to build weekly briefing data: {e}")
    finally:
        db.close()

    async def send_all_emails():
        from services.hybrid_mailer import send_email_async
        for payload in email_payloads:
            await send_email_async(payload["email"], payload["subject"], payload["body"])

# ==========================================================
# 🟢 AUTONOMOUS CRON SCHEDULER IMPLEMENTATION
# ==========================================================
def automated_monday_trigger():
    """Wrapper function to be called by APScheduler"""
    try:
        print("🕒 Executing Autonomous Weekly Tactical Briefing...")
        # Since this is automated, manual_dispatcher is None, which triggers the 'AUTOMATED' tag
        run_weekly_tactical_briefing_job(
            conf=_build_default_mail_conf(),
            manual_dispatcher=None,
            brief_type="ALL",
        )
        print("✅ Automated Tactical Briefing dispatched to daemon thread.")
    except Exception as e:
        print(f"❌ Automated Tactical Briefing Failed: {e}")


try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    # Initialize only if it doesn't exist to prevent double-firing in reload cycles
    if 'scheduler' not in globals():
        scheduler = BackgroundScheduler()
        scheduler.start()

    # Schedule the duty for every Monday at exactly 06:00 AM EAT
    scheduler.add_job(
        automated_monday_trigger,
        CronTrigger(day_of_week='mon', hour=6, minute=0, timezone='Africa/Nairobi')
    )
    print("✅ Autonomous Weekly Tactical Briefing Duty initialized and active.")
except Exception as e:
    print(f"❌ Failed to initialize Autonomous Tactical Briefing Duty: {e}")
