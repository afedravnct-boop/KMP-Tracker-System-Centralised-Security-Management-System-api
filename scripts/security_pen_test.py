# scripts/security_pen_test.py
"""
Automated Security Robustness Suite for KMP CSDMS Backend
Tests against OWASP Top 10:2025 common attack vectors using FastAPI TestClient.
"""
import os
import sys
import json
import base64

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from api_backend import app

client = TestClient(app, raise_server_exceptions=False)

RESULTS = {"PASS": 0, "FAIL": 0, "WARN": 0}


def record(status: str, category: str, name: str, detail: str):
    RESULTS[status] += 1
    icon = {"PASS": "[PASS]", "FAIL": "[FAIL]", "WARN": "[WARN]"}[status]
    print(f"{icon} [{category}] {name} -> {detail}")


def make_forged_none_jwt(sub="SUPER_ADMIN"):
    header = base64.urlsafe_b64encode(
        json.dumps({"alg": "none", "typ": "JWT"}).encode()
    ).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub, "role": "SUPER_ADMIN"}).encode()
    ).decode().rstrip("=")
    return f"{header}.{payload}."


# ==============================================================================
# 1. A01:2025 BROKEN ACCESS CONTROL — Unauthenticated Endpoint Sweep
# ==============================================================================
def test_unauthenticated_access():
    protected_endpoints = [
        ("GET", "/api/v1/audit-logs"),
        ("GET", "/api/v1/audit-logs/export"),
        ("GET", "/api/v1/export-master"),
        ("GET", "/api/v1/users/online"),
        ("GET", "/api/v1/requests"),
        ("POST", "/api/v1/exports/verify-integrity"),
    ]
    for method, path in protected_endpoints:
        resp = client.request(method, path)
        if resp.status_code in (401, 403):
            record("PASS", "A01 Access Control", f"No-auth {method} {path}", f"Blocked ({resp.status_code})")
        else:
            record("FAIL", "A01 Access Control", f"No-auth {method} {path}", f"Expected 401/403, got {resp.status_code}")


# ==============================================================================
# 2. A07:2025 AUTHENTICATION FAILURES — JWT Tampering & Identity Spoofing
# ==============================================================================
def test_jwt_tampering():
    forged_tokens = {
        "alg=none bypass": make_forged_none_jwt(),
        "Garbage token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJBRE1JTiJ9.invalid_signature_123",
        "Empty bearer": "",
    }
    for label, tok in forged_tokens.items():
        headers = {"Authorization": f"Bearer {tok}"}
        r1 = client.get("/api/v1/audit-logs", headers=headers)
        r2 = client.post("/api/v1/users/heartbeat", headers=headers, json={"fnum": "ADMIN"})
        if r1.status_code in (401, 403) and r2.status_code in (401, 403):
            record("PASS", "A07 Auth / JWT", f"Reject {label}", f"Blocked ({r1.status_code}/{r2.status_code})")
        else:
            record("FAIL", "A07 Auth / JWT", f"Reject {label}", f"Unexpected status ({r1.status_code}/{r2.status_code})")

    # Test heartbeat body spoofing with no token
    r3 = client.post("/api/v1/users/heartbeat", json={"fnum": "00001", "user_active": True})
    if r3.status_code in (401, 403):
        record("PASS", "A07 Auth / JWT", "Heartbeat fnum spoofing (no token)", f"Blocked ({r3.status_code})")
    else:
        record("FAIL", "A07 Auth / JWT", "Heartbeat fnum spoofing (no token)", f"Accepted with {r3.status_code}")


# ==============================================================================
# 3. A05:2025 INJECTION — SQL Injection Probes on Auth Endpoints
# ==============================================================================
def test_sql_injection():
    sqli_payloads = [
        "' OR '1'='1' --",
        "ADMIN'--",
        "'; DROP TABLE users; --",
        "' UNION SELECT NULL,NULL,NULL--",
    ]
    login_paths = ["/api/v1/auth/login", "/api/auth/login", "/login"]
    active_login = None
    for p in login_paths:
        probe = client.post(p, json={"fnum": "PROBE_NON_EXISTENT", "password": "wrong"})
        if probe.status_code != 404:
            active_login = p
            break

    if not active_login:
        record("WARN", "A05 SQLi", "Login endpoint discovery", "Could not auto-detect login path")
        return

    sql_error_signatures = ("psycopg2", "sqlalchemy", "syntax error at or near", "pg_catalog")
    for payload in sqli_payloads:
        resp = client.post(active_login, data={"username": payload, "password": "x"})
        if resp.status_code == 422:
            resp = client.post(active_login, json={"fnum": payload, "password": "x"})
        body_lower = resp.text.lower()
        leaked_sql = any(sig in body_lower for sig in sql_error_signatures)

        if resp.status_code in (400, 401, 403, 422) and not leaked_sql:
            record("PASS", "A05 SQLi", f"Login SQLi ({payload[:18]})", f"Safely rejected ({resp.status_code})")
        elif leaked_sql:
            record("FAIL", "A05 SQLi", f"Login SQLi ({payload[:18]})", "SQL error details leaked in response!")
        elif resp.status_code == 200:
            record("FAIL", "A05 SQLi", f"Login SQLi ({payload[:18]})", "CRITICAL: Bypassed login!")
        else:
            record("WARN", "A05 SQLi", f"Login SQLi ({payload[:18]})", f"Returned {resp.status_code}")


# ==============================================================================
# 4. A02:2025 SECURITY MISCONFIGURATION — CORS, Cron Secrets & Path Traversal
# ==============================================================================
def test_cors_misconfiguration():
    evil_origin = "https://evil-attacker.example.com"
    resp = client.options(
        "/",
        headers={
            "Origin": evil_origin,
            "Access-Control-Request-Method": "GET",
        },
    )
    acao = resp.headers.get("access-control-allow-origin", "")
    if acao == evil_origin or acao == "*":
        record("FAIL", "A02 CORS", "Untrusted origin reflection", f"Reflected '{acao}' for {evil_origin}")
    else:
        record("PASS", "A02 CORS", "Untrusted origin blocked", f"Header='{acao or 'none'}'")


def test_cron_hardening():
    for path in ("/api/v1/cron/trigger-compliance", "/api/v1/cron/trigger-briefing"):
        # Test no key and legacy hardcoded key
        r_none = client.post(path)
        r_old = client.post(f"{path}?key=kmp-cron-secure-key-2026")
        if r_none.status_code in (403, 404) and r_old.status_code in (403, 404):
            record("PASS", "A02 Cron Lockdown", f"POST {path}", f"Blocked ({r_none.status_code}/{r_old.status_code})")
        else:
            record("FAIL", "A02 Cron Lockdown", f"POST {path}", f"Vulnerable ({r_none.status_code}/{r_old.status_code})")


def test_path_traversal():
    probes = [
        "/uploads/../../.env",
        "/uploads/%2e%2e/%2e%2e/.env",
        "/uploads/..%5c..%5c.env",
    ]
    for path in probes:
        resp = client.get(path)
        if resp.status_code in (400, 403, 404) and "DATABASE_URL" not in resp.text:
            record("PASS", "A01 Path Traversal", f"GET {path}", f"Blocked ({resp.status_code})")
        else:
            record("FAIL", "A01 Path Traversal", f"GET {path}", f"CRITICAL: Status {resp.status_code}")


# ==============================================================================
# 5. A02 / A10:2025 SECURITY HEADERS & ERROR LEAKAGE
# ==============================================================================
def test_security_headers_and_docs():
    resp = client.get("/")
    recommended = [
        "x-content-type-options",
        "x-frame-options",
        "strict-transport-security",
    ]
    missing = [h for h in recommended if h not in {k.lower() for k in resp.headers.keys()}]
    if not missing:
        record("PASS", "A02 Headers", "HTTP Security Headers", "All core headers present")
    else:
        record("WARN", "A02 Headers", "HTTP Security Headers", f"Missing (set in Nginx or middleware): {', '.join(missing)}")

    # Check if Swagger /docs is publicly exposed
    docs_resp = client.get("/docs")
    if docs_resp.status_code == 200:
        record("WARN", "A02 Surface Area", "Public Swagger /docs", "Accessible (disable via docs_url=None on national server)")
    else:
        record("PASS", "A02 Surface Area", "Public Swagger /docs", f"Restricted ({docs_resp.status_code})")


if __name__ == "__main__":
    print("=" * 72)
    print("  KMP CSDMS — AUTOMATED SECURITY ROBUSTNESS AUDIT (OWASP TOP 10:2025)")
    print("=" * 72)
    test_unauthenticated_access()
    test_jwt_tampering()
    test_sql_injection()
    test_cors_misconfiguration()
    test_cron_hardening()
    test_path_traversal()
    test_security_headers_and_docs()
    print("-" * 72)
    print(f"SUMMARY:  PASS={RESULTS['PASS']}  |  WARN={RESULTS['WARN']}  |  FAIL={RESULTS['FAIL']}")
    print("=" * 72)
    sys.exit(1 if RESULTS["FAIL"] > 0 else 0)
