# audit_routes.py
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from api_backend import app
from fastapi.routing import APIRoute

PUBLIC_ALLOWLIST = {
    "/", "/login", "/api/auth/login", "/api/v1/auth/login",
    "/charge-office/login", "/api/auth/charge-office/login", "/api/v1/auth/charge-office/login",
    "/signup", "/api/auth/signup", "/api/v1/auth/signup",
    "/request-reset", "/api/v1/auth/request-reset",
    "/report-crash", "/api/v1/ai/report-crash", "/api/auth/report-crash",
    "/openapi.json", "/docs", "/redoc",
}

def has_auth_dep(dependant):
    for d in dependant.dependencies:
        name = getattr(d.call, "__name__", "")
        if any(k in name for k in ("get_current_user", "require_admin", "require_export", "oauth2_scheme", "get_secure_current_user")):
            return True
        if has_auth_dep(d):
            return True
    return False

exposed = []
for route in app.routes:
    if isinstance(route, APIRoute):
        if route.path not in PUBLIC_ALLOWLIST and not has_auth_dep(route.dependant):
            exposed.append((list(route.methods), route.path, route.name))

print(f"Unprotected routes found: {len(exposed)}")
for methods, path, name in exposed:
    print(f"  [!] {methods} {path}  ({name})")
