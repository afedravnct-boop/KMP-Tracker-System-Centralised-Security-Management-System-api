# scripts/system_posture_map.py
"""
Read-only Architecture & Security Posture Inspector for KMP CSDMS.
Maps Access -> Entry -> Core Capabilities -> Storage/DB -> Exit/Forensics.
"""
import argparse
import inspect
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.routing import APIRoute
from api_backend import app
from app.core import security


def env_flag(name: str, default: str = "unset") -> str:
    val = os.getenv(name)
    return val if val is not None else f"<{default}>"


def classify_route(route: APIRoute) -> str:
    path = route.path
    if path.startswith("/api/v1/cron"):
        return "Entry: Autonomous/Cron Triggers"
    if "auth" in path or "login" in path or "token" in path:
        return "Access: Authentication & Session"
    if "heartbeat" in path or "online" in path:
        return "Access: Presence & Telemetry"
    if "export" in path or "verify-integrity" in path or "archive" in path:
        return "Exit: Exports, Forensics & Cold Archive"
    if "audit" in path or "activity" in path:
        return "Exit: Audit & Activity Logs"
    if "upload" in path or "document" in path or "template" in path:
        return "Entry/Storage: Documents & Exhibits"
    return "Core: Operations & Registry"


def has_auth_dependency(route: APIRoute) -> bool:
    dep_names = []
    for dep in route.dependant.dependencies:
        call = dep.call
        if call:
            dep_names.append(getattr(call, "__name__", str(call)).lower())
    endpoint_src = ""
    try:
        endpoint_src = inspect.getsource(route.endpoint).lower()
    except OSError:
        pass
    markers = ("get_current_user", "require_role", "verify_token", "oauth2", "bearer", "cron_secret")
    return any(m in n for n in dep_names for m in markers) or "current_user" in endpoint_src


def build_posture_report() -> dict:
    middleware_stack = [getattr(m.cls, "__name__", str(m.cls)) for m in app.user_middleware]

    routes_by_stage = {}
    unprotected = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        stage = classify_route(route)
        protected = has_auth_dependency(route)
        entry = {
            "methods": sorted(m for m in route.methods if m != "HEAD"),
            "path": route.path,
            "name": route.name,
            "protected_hint": protected,
        }
        routes_by_stage.setdefault(stage, []).append(entry)
        if not protected:
            unprotected.append(entry)

    storage_file = ROOT / "services" / "storage.py"
    cold_archive_file = ROOT / "services" / "cold_archive.py"

    return {
        "system": "KMP CSDMS Backend",
        "access_layer": {
            "jwt_algorithm": getattr(security, "ALGORITHM", "unknown"),
            "token_ttl_minutes": getattr(security, "ACCESS_TOKEN_EXPIRE_MINUTES", "unknown"),
            "secret_key_configured": bool(os.getenv("SECRET_KEY")),
            "docs_enabled": env_flag("ENABLE_API_DOCS", "false"),
            "cors_origins": env_flag("CORS_ALLOWED_ORIGINS", "default/locked"),
        },
        "entry_layer": {
            "middleware_order": middleware_stack,
            "cron_endpoints_enabled": env_flag("ENABLE_CRON_ENDPOINTS", "false"),
            "run_startup_ddl": env_flag("RUN_STARTUP_DDL", "false"),
            "total_api_routes": sum(len(v) for v in routes_by_stage.values()),
            "routes_without_auth_hint": unprotected,
        },
        "capabilities_by_stage": {
            stage: sorted(items, key=lambda x: (x["path"], ",".join(x["methods"])))
            for stage, items in sorted(routes_by_stage.items())
        },
        "storage_and_exit_layer": {
            "database_url_set": bool(os.getenv("DATABASE_URL")),
            "logs_database_url_set": bool(os.getenv("LOGS_DATABASE_URL")),
            "storage_service_present": storage_file.exists(),
            "cold_archive_service_present": cold_archive_file.exists(),
            "s3_endpoint_override": env_flag("S3_ENDPOINT_URL", "AWS default"),
            "s3_public_base_url": env_flag("S3_PUBLIC_BASE_URL", "derived"),
            "forensic_signing_secret_set": bool(os.getenv("FORENSIC_SIGNING_SECRET")),
        },
    }


def print_markdown(report: dict) -> str:
    lines = [
        "# KMP CSDMS — Architecture & Security Posture Map",
        "",
        "## 1. Access -> Entry -> Storage -> Exit Flow",
        f"- **Access (Auth/JWT):** `{report['access_layer']['jwt_algorithm']}`, TTL `{report['access_layer']['token_ttl_minutes']}m`, `SECRET_KEY` set: `{report['access_layer']['secret_key_configured']}`, Docs: `{report['access_layer']['docs_enabled']}`",
        f"- **Entry (Middleware/Gates):** `{' -> '.join(report['entry_layer']['middleware_order']) or 'none'}`, `RUN_STARTUP_DDL={report['entry_layer']['run_startup_ddl']}`, `ENABLE_CRON_ENDPOINTS={report['entry_layer']['cron_endpoints_enabled']}`",
        f"- **Storage (DB/Object):** `DATABASE_URL` set: `{report['storage_and_exit_layer']['database_url_set']}`, `LOGS_DATABASE_URL` set: `{report['storage_and_exit_layer']['logs_database_url_set']}`, S3 endpoint: `{report['storage_and_exit_layer']['s3_endpoint_override']}`",
        f"- **Exit (Exports/Forensics):** `FORENSIC_SIGNING_SECRET` set: `{report['storage_and_exit_layer']['forensic_signing_secret_set']}`, Cold Archive present: `{report['storage_and_exit_layer']['cold_archive_service_present']}`",
        "",
        "## 2. Capabilities by Stage",
    ]
    for stage, items in report["capabilities_by_stage"].items():
        lines.append(f"### {stage} ({len(items)})")
        for item in items:
            lock = "AUTH/GATE" if item["protected_hint"] else "OPEN/CHECK"
            lines.append(f"- `{' ,'.join(item['methods'])}` `{item['path']}` — `{item['name']}` [{lock}]")
        lines.append("")

    unprot = report["entry_layer"]["routes_without_auth_hint"]
    lines.append(f"## 3. Routes Without Static Auth/Gate Hint ({len(unprot)})")
    for item in unprot:
        lines.append(f"- `{' ,'.join(item['methods'])}` `{item['path']}` — `{item['name']}`")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="Output JSON instead of Markdown")
    parser.add_argument("--out", type=str, help="Optional file path to save report")
    args = parser.parse_args()

    data = build_posture_report()
    rendered = json.dumps(data, indent=2) if args.json else print_markdown(data)
    if args.out:
        Path(args.out).write_text(rendered, encoding="utf-8")
        print(f"Wrote posture report to {args.out}")
    else:
        print(rendered)
