# routers/account_activity_history.py
import io
import json
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

import pytz
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import models
from app.database import get_db, get_logs_db
from auth import get_current_user
from routers.activity_logger import record_neon_activity
from types import SimpleNamespace
from routers.admin_users import (
    get_station_and_subordinate_posts,
    get_system_management_tier,
    is_charge_office_account,
    is_principal_super_admin,
    verify_admin_delegation,
)


router = APIRouter(prefix="/api/v1/account-activity", tags=["Account Activity History"])

EAT_TZ = pytz.timezone("Africa/Nairobi")


def _now_eat_naive() -> datetime:
    return datetime.now(EAT_TZ).replace(tzinfo=None)


def _parse_pipe_segments(details: str) -> List[Dict[str, str]]:
    """Splits pipe-delimited audit strings into labeled dossier segments."""
    raw = str(details or "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    parsed = []
    for idx, part in enumerate(parts):
        if ":" in part and idx > 0:
            label, val = part.split(":", 1)
            parsed.append({"label": label.strip(), "value": val.strip() or "—"})
        else:
            parsed.append({"label": "Event Summary" if idx == 0 else f"Detail {idx}", "value": part})
    return parsed


def save_deleted_account_snapshot(
    db: Session,
    target_user: models.Users,
    deleted_by_fnum: str,
    reason: str = "Permanent Account Deletion",
) -> None:
    """
    Persists a lightweight tombstone in SystemConfig before permanent deletion
    so the account's historical activity remains searchable under DELETED accounts.
    """
    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel or not target_user:
        return

    clean_fnum = (target_user.fnum or "").strip().upper()
    if not clean_fnum:
        return

    created_val = getattr(target_user, "created_at", None)
    snapshot = {
        "fnum": clean_fnum,
        "name": getattr(target_user, "name", "") or "",
        "rank": getattr(target_user, "rank", "") or "",
        "role": getattr(target_user, "role", "") or "",
        "station": getattr(target_user, "station", "") or "",
        "region": getattr(target_user, "region", "") or "",
        "division": getattr(target_user, "division", "") or "",
        "position": getattr(target_user, "position", "") or "",
        "ipps": getattr(target_user, "ipps", "") or "",
        "is_charge_office": is_charge_office_account(target_user),
        "signup_date": created_val.isoformat() if hasattr(created_val, "isoformat") else str(created_val or ""),
        "deleted_at": _now_eat_naive().isoformat(),
        "deleted_by": (deleted_by_fnum or "SYSTEM").strip().upper(),
        "deletion_reason": reason,
    }

    key = f"DELETED_ACCOUNT_{clean_fnum}"
    existing = db.query(ConfigModel).filter(ConfigModel.config_key == key).first()
    if existing:
        existing.config_value = json.dumps(snapshot)
    else:
        db.add(ConfigModel(config_key=key, config_value=json.dumps(snapshot)))


def _resolve_time_window(
    preset: str,
    signup_dt: Optional[datetime],
    start_dt: Optional[str],
    end_dt: Optional[str],
):
    now_dt = _now_eat_naive()
    p = (preset or "ALL_SINCE_SIGNUP").strip().upper()

    if p == "TODAY":
        return now_dt.replace(hour=0, minute=0, second=0, microsecond=0), now_dt
    if p == "1W":
        return now_dt - timedelta(days=7), now_dt
    if p == "1M":
        return now_dt - timedelta(days=30), now_dt
    if p == "3M":
        return now_dt - timedelta(days=90), now_dt
    if p == "6M":
        return now_dt - timedelta(days=180), now_dt
    if p == "1Y":
        return now_dt - timedelta(days=365), now_dt
    if p == "CUSTOM":
        s_dt = None
        e_dt = now_dt
        if start_dt:
            try:
                s_dt = datetime.fromisoformat(start_dt.replace("Z", "")).replace(tzinfo=None)
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid start_dt format. Use ISO format (YYYY-MM-DD or YYYY-MM-DDTHH:MM).")
        if end_dt:
            try:
                e_dt = datetime.fromisoformat(end_dt.replace("Z", "")).replace(tzinfo=None)
                if len(end_dt.strip()) == 10:  # Date-only string -> include full day
                    e_dt = e_dt.replace(hour=23, minute=59, second=59)
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid end_dt format. Use ISO format (YYYY-MM-DD or YYYY-MM-DDTHH:MM).")
        return s_dt, e_dt

    # Default: ALL_SINCE_SIGNUP
    return signup_dt, now_dt


def _load_deleted_snapshots(db: Session) -> Dict[str, Dict[str, Any]]:
    ConfigModel = getattr(models, "SystemConfig", None)
    if not ConfigModel:
        return {}
    rows = db.query(ConfigModel).filter(ConfigModel.config_key.like("DELETED_ACCOUNT_%")).all()
    snapshots = {}
    for row in rows:
        try:
            data = json.loads(row.config_value)
            fnum_key = str(data.get("fnum") or row.config_key.replace("DELETED_ACCOUNT_", "")).strip().upper()
            snapshots[fnum_key] = data
        except Exception:
            continue
    return snapshots


def _can_view_account_in_history(actor: models.Users, target: Any) -> bool:
    """
    Strict account-history visibility matrix:
    1. Principal Super Admin (Tier 1) sees all accounts.
    2. Principal Super Admin is NEVER visible to anyone except Principal and Tier 2 Super Admins.
    3. Other Super Admins (Tier 2) are ONLY visible to the Principal Super Admin (plus self-view).
    """
    if is_principal_super_admin(actor):
        return True

    if isinstance(target, dict):
        target_obj = SimpleNamespace(
            fnum=target.get("fnum", ""),
            role=target.get("role", ""),
            position=target.get("position", ""),
        )
    else:
        target_obj = target

    actor_fnum = (getattr(actor, "fnum", "") or "").strip().upper()
    target_fnum = (getattr(target_obj, "fnum", "") or "").strip().upper()

    if is_principal_super_admin(target_obj):
        return get_system_management_tier(actor) == 2

    if get_system_management_tier(target_obj) == 2:
        return bool(actor_fnum and actor_fnum == target_fnum)

    return True


def _check_jurisdiction_for_account(

    current_user: models.Users,
    delegation: dict,
    db: Session,
    target_region: Optional[str],
    target_station: Optional[str],
) -> bool:
    if delegation["is_global"]:
        return True
    user_role = (current_user.role or "").strip().upper()
    user_pos = (current_user.position or "").strip().upper()
    is_regional = (
        user_role in ("RPC", "DEPUTY_RPC", "REGIONAL_ADMIN", "SYSTEM_MANAGER")
        or "RPC" in user_pos
        or delegation.get("scope_level") == "REGIONAL"
    )
    if is_regional:
        return bool(current_user.region and target_region and target_region.strip().upper() == current_user.region.strip().upper())
    allowed_units = get_station_and_subordinate_posts(db, current_user.station, current_user.region)
    return bool(target_station and target_station.strip().upper() in allowed_units)


# ==========================================================
# 1. LIST ACCOUNTS BY GROUP (ACTIVE / REVOKED / DELETED)
# ==========================================================
@router.get("/accounts")
def list_traceable_accounts(
    group: str = Query(default="ACTIVE", description="ACTIVE | REVOKED | DELETED"),
    search: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Administrative authorization required.")

    grp = (group or "ACTIVE").strip().upper()
    term = (search or "").strip().upper()
    results = []

    if grp in ("ACTIVE", "REVOKED"):
        q = db.query(models.Users)
        if grp == "REVOKED":
            q = q.filter(func.upper(models.Users.role) == "REVOKED")
        else:
            q = q.filter(
                func.upper(models.Users.role) != "REVOKED",
                models.Users.is_approved == True,
            )

        for u in q.order_by(models.Users.fnum.asc()).all():
            if not _can_view_account_in_history(current_user, u):
                continue
            if not _check_jurisdiction_for_account(current_user, delegation, db, u.region, u.station):
                continue

            if term and not any(
                term in str(v or "").upper()
                for v in (u.fnum, u.name, u.rank, u.station, u.region, u.ipps)
            ):
                continue

            created_val = getattr(u, "created_at", None)
            results.append({
                "fnum": (u.fnum or "").strip().upper(),
                "name": u.name,
                "rank": u.rank,
                "role": u.role,
                "station": u.station,
                "region": u.region,
                "position": u.position,
                "ipps": u.ipps,
                "account_group": grp,
                "is_charge_office": is_charge_office_account(u),
                "signup_date": created_val.isoformat() if hasattr(created_val, "isoformat") else None,
            })
        return {"group": grp, "count": len(results), "accounts": results}

    # DELETED GROUP: Combine saved tombstones + any orphaned fnums found in Activity_Logs
    snapshots = _load_deleted_snapshots(db)
    existing_fnums = {
        str(r[0]).strip().upper()
        for r in db.query(models.Users.fnum).all()
        if r and r[0]
    }

    # Include orphaned historical fnums from logs_db (for accounts deleted before tombstones existed)
    if delegation["is_global"]:
        log_fnums = {
            str(r[0]).strip().upper()
            for r in logs_db.query(models.Activity_Logs.fnum).distinct().all()
            if r and r[0]
        }
        for lf in log_fnums:
            if lf not in existing_fnums and lf not in snapshots and lf not in ("SYSTEM", "SYSTEM_OFFICER", "SYSTEM_CRON", "SYSTEM_AUTO", "PUBLIC_VISITOR"):
                snapshots[lf] = {
                    "fnum": lf,
                    "name": "ARCHIVED / DELETED ACCOUNT",
                    "rank": "FORMER USER",
                    "role": "DELETED",
                    "station": "UNKNOWN",
                    "region": "UNKNOWN",
                    "is_charge_office": lf.startswith("CO-") or lf.startswith("CO_"),
                    "signup_date": None,
                    "deleted_at": None,
                    "deleted_by": "HISTORICAL",
                }

    for fnum_key, snap in sorted(snapshots.items()):
        if fnum_key in existing_fnums:
            continue
        if not _can_view_account_in_history(current_user, snap):
            continue
        if not delegation["is_global"]:
            if not _check_jurisdiction_for_account(current_user, delegation, db, snap.get("region"), snap.get("station")):
                continue
        if term and not any(
            term in str(snap.get(k) or "").upper()
            for k in ("fnum", "name", "rank", "station", "region", "ipps")
        ):
            continue

        snap_copy = dict(snap)
        snap_copy["account_group"] = "DELETED"
        results.append(snap_copy)

    return {"group": "DELETED", "count": len(results), "accounts": results}


# ==========================================================
# 2. FETCH INDIVIDUAL ACCOUNT ACTIVITY TIMELINE
# ==========================================================
@router.get("/timeline/{fnum:path}")
def get_individual_account_timeline(
    fnum: str,
    preset: str = Query(default="ALL_SINCE_SIGNUP", description="ALL_SINCE_SIGNUP | TODAY | 1W | 1M | 3M | 6M | 1Y | CUSTOM"),
    start_dt: Optional[str] = Query(default=None),
    end_dt: Optional[str] = Query(default=None),
    action_filter: Optional[str] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    delegation = verify_admin_delegation(current_user, db)
    if not delegation["is_admin"]:
        raise HTTPException(status_code=403, detail="Clearance Denied: Administrative authorization required.")

    clean_fnum = unquote(fnum).strip().upper()
    target_user = db.query(models.Users).filter(func.trim(func.upper(models.Users.fnum)) == clean_fnum).first()
    snapshots = _load_deleted_snapshots(db)

    if target_user:
        if not _can_view_account_in_history(current_user, target_user):
            raise HTTPException(status_code=404, detail=f"Account '{clean_fnum}' not found.")
        if not _check_jurisdiction_for_account(current_user, delegation, db, target_user.region, target_user.station):
            raise HTTPException(status_code=403, detail="Jurisdiction Denied: Account is outside your command scope.")
        account_group = "REVOKED" if (target_user.role or "").strip().upper() == "REVOKED" else "ACTIVE"
        signup_dt = getattr(target_user, "created_at", None)
        account_profile = {
            "fnum": clean_fnum,
            "name": target_user.name,
            "rank": target_user.rank,
            "role": target_user.role,
            "station": target_user.station,
            "region": target_user.region,
            "ipps": target_user.ipps,
            "account_group": account_group,
            "is_charge_office": is_charge_office_account(target_user),
            "signup_date": signup_dt.isoformat() if hasattr(signup_dt, "isoformat") else None,
        }
    else:
        snap = snapshots.get(clean_fnum)
        if not _can_view_account_in_history(current_user, snap or {"fnum": clean_fnum}):
            raise HTTPException(status_code=404, detail=f"Account '{clean_fnum}' not found.")
        if snap and not delegation["is_global"]:
            if not _check_jurisdiction_for_account(current_user, delegation, db, snap.get("region"), snap.get("station")):
                raise HTTPException(status_code=403, detail="Jurisdiction Denied: Deleted account is outside your command scope.")
        elif not snap and not delegation["is_global"]:
            raise HTTPException(status_code=404, detail=f"Account '{clean_fnum}' not found within your jurisdiction.")

        signup_dt = None
        if snap and snap.get("signup_date"):
            try:
                signup_dt = datetime.fromisoformat(str(snap["signup_date"]).replace("Z", "")).replace(tzinfo=None)
            except Exception:
                signup_dt = None

        account_profile = {
            "fnum": clean_fnum,
            "name": (snap or {}).get("name", "ARCHIVED / DELETED ACCOUNT"),
            "rank": (snap or {}).get("rank", "FORMER USER"),
            "role": "DELETED",
            "station": (snap or {}).get("station", "UNKNOWN"),
            "region": (snap or {}).get("region", "UNKNOWN"),
            "ipps": (snap or {}).get("ipps", ""),
            "account_group": "DELETED",
            "is_charge_office": (snap or {}).get("is_charge_office", clean_fnum.startswith("CO-")),
            "signup_date": (snap or {}).get("signup_date"),
            "deleted_at": (snap or {}).get("deleted_at"),
            "deleted_by": (snap or {}).get("deleted_by"),
        }

    window_start, window_end = _resolve_time_window(preset, signup_dt, start_dt, end_dt)

    q = logs_db.query(models.Activity_Logs).filter(
        func.trim(func.upper(models.Activity_Logs.fnum)) == clean_fnum
    )
    if window_start:
        q = q.filter(models.Activity_Logs.created_at >= window_start)
    if window_end:
        q = q.filter(models.Activity_Logs.created_at <= window_end)
    if action_filter and action_filter.strip().upper() != "ALL":
        q = q.filter(func.upper(models.Activity_Logs.action) == action_filter.strip().upper())

    rows = q.order_by(models.Activity_Logs.created_at.desc()).limit(limit).all()

    events = [
        {
            "id": r.id,
            "fnum": r.fnum,
            "action": r.action,
            "module": r.module,
            "details": r.details,
            "parsed_segments": _parse_pipe_segments(r.details),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]

    return {
        "account": account_profile,
        "window": {
            "preset": preset.upper(),
            "start": window_start.isoformat() if window_start else None,
            "end": window_end.isoformat() if window_end else None,
        },
        "total_events": len(events),
        "events": events,
    }


# ==========================================================
# 3. COURT-GRADE AES-ENCRYPTED ZIP EXPORT (WITH IMPRINTED METADATA)
# ==========================================================
@router.post("/export-aes-zip/{fnum:path}")
def export_individual_activity_aes_zip(
    fnum: str,
    preset: str = Query(default="ALL_SINCE_SIGNUP"),
    start_dt: Optional[str] = Query(default=None),
    end_dt: Optional[str] = Query(default=None),
    action_filter: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    logs_db: Session = Depends(get_logs_db),
    current_user: models.Users = Depends(get_current_user),
):
    """
    Exports an individual account's activity trail as a printable HTML dossier
    inside an AES-256 password-protected ZIP using the target account's F/No as password.
    """
    timeline = get_individual_account_timeline(
        fnum=fnum,
        preset=preset,
        start_dt=start_dt,
        end_dt=end_dt,
        action_filter=action_filter,
        limit=5000,
        db=db,
        logs_db=logs_db,
        current_user=current_user,
    )

    acc = timeline["account"]
    events = timeline["events"]
    now_str = datetime.now(EAT_TZ).strftime("%Y-%m-%d %H:%M:%S EAT")
    clean_fnum = acc["fnum"]
    safe_slug = re.sub(r"[^A-Z0-9_-]+", "_", clean_fnum)

    # Build printable HTML court-grade dossier with imprinted chain-of-custody metadata
    rows_html = ""
    for idx, ev in enumerate(events, start=1):
        seg_html = "<br/>".join(
            f"<strong>{s['label']}:</strong> {s['value']}" for s in ev["parsed_segments"]
        ) or (ev["details"] or "")
        rows_html += (
            f"<tr>"
            f"<td>{idx}</td>"
            f"<td style='white-space:nowrap;'>{ev['created_at'] or 'N/A'}</td>"
            f"<td><strong>{ev['action']}</strong><br/><span style='color:#475569;font-size:11px;'>{ev['module']}</span></td>"
            f"<td>{seg_html}</td>"
            f"</tr>"
        )

    printable_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<title>KMP Forensic Account Activity Dossier - {clean_fnum}</title>
<style>
  body {{ font-family: Arial, sans-serif; color: #0f172a; margin: 24px; font-size: 12px; }}
  .header {{ border-bottom: 3px solid #1e3a8a; padding-bottom: 12px; margin-bottom: 16px; }}
  .meta-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; background: #f8fafc; border: 1px solid #cbd5e1; padding: 12px; margin-bottom: 18px; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #1e293b; color: #ffffff; }}
  .footer {{ margin-top: 20px; font-size: 11px; color: #475569; border-top: 1px solid #cbd5e1; padding-top: 10px; }}
</style>
</head>
<body>
  <div class="header">
    <h2 style="margin:0;color:#1e3a8a;">KAMPALA METROPOLITAN POLICE — FORENSIC ACCOUNT ACTIVITY DOSSIER</h2>
    <p style="margin:4px 0 0 0;">Imprinted Evidential Extract | Generated: {now_str}</p>
  </div>
  <div class="meta-grid">
    <div><strong>Target Account (F/No):</strong> {clean_fnum}</div>
    <div><strong>Account Status Group:</strong> {acc['account_group']}</div>
    <div><strong>Rank &amp; Name:</strong> {acc.get('rank') or ''} {acc.get('name') or ''}</div>
    <div><strong>Station / Region:</strong> {acc.get('station') or 'N/A'} / {acc.get('region') or 'N/A'}</div>
    <div><strong>Signup Date:</strong> {acc.get('signup_date') or 'N/A'}</div>
    <div><strong>Query Window ({timeline['window']['preset']}):</strong> {timeline['window']['start'] or 'SIGNUP'} → {timeline['window']['end']}</div>
    <div><strong>Exported By:</strong> {current_user.fnum} {current_user.rank or ''} {current_user.name or ''}</div>
    <div><strong>Total Recorded Events:</strong> {len(events)}</div>
  </div>
  <table>
    <thead>
      <tr><th>#</th><th>Timestamp (EAT)</th><th>Action / Module</th><th>Forensic Event Breakdown</th></tr>
    </thead>
    <tbody>
      {rows_html or '<tr><td colspan="4">No recorded activity in the selected window.</td></tr>'}
    </tbody>
  </table>
  <div class="footer">
    Chain-of-Custody Imprint: Extracted directly from KMP NeonDB Activity_Logs by {current_user.fnum} on {now_str}.
  </div>
</body>
</html>"""

    metadata_json = json.dumps(
        {
            "target_account": acc,
            "query_window": timeline["window"],
            "total_events": len(events),
            "exported_by": {
                "fnum": current_user.fnum,
                "rank": current_user.rank,
                "name": current_user.name,
                "station": current_user.station,
                "region": current_user.region,
            },
            "exported_at_eat": now_str,
        },
        indent=2,
    )

    # Password uses the target account's clean Force/Account Number
    zip_password = clean_fnum.encode("utf-8")
    zip_buffer = io.BytesIO()

    try:
        import pyzipper

        with pyzipper.AESZipFile(
            zip_buffer,
            "w",
            compression=pyzipper.ZIP_DEFLATED,
            encryption=pyzipper.WZ_AES,
        ) as zf:
            zf.setpassword(zip_password)
            zf.writestr(f"KMP_Activity_Dossier_{safe_slug}.html", printable_html.encode("utf-8"))
            zf.writestr(f"KMP_Chain_Of_Custody_Metadata_{safe_slug}.json", metadata_json.encode("utf-8"))
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail="pyzipper is required for AES-256 encrypted ZIP exports. Install via `pip install pyzipper`.",
        )

    zip_buffer.seek(0)

    record_neon_activity(
        logs_db=logs_db,
        fnum=current_user.fnum,
        action_type="EXPORT",
        module="ACCOUNT_ACTIVITY_HISTORY",
        target_id=clean_fnum,
        changes_summary=(
            f"{current_user.fnum} exported AES-encrypted forensic activity dossier for [{clean_fnum}] "
            f"({acc['account_group']}) | Window: {timeline['window']['preset']} | Events: {len(events)}."
        ),
    )

    filename = f"KMP_Forensic_Activity_{safe_slug}_{_now_eat_naive().strftime('%Y%m%d_%H%M%S')}.zip"
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Archive-Password-Hint": "Target Account Force/Desk Number (Uppercase)",
        },
    )
