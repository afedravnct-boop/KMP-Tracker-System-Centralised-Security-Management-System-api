# KMP CSDMS — Architecture & Security Posture Map

## 1. Access -> Entry -> Storage -> Exit Flow
- **Access (Auth/JWT):** `HS256`, TTL `30m`, `SECRET_KEY` set: `False`, Docs: `<false>`
- **Entry (Middleware/Gates):** `BaseHTTPMiddleware -> CORSMiddleware -> SystemActivityMiddleware`, `RUN_STARTUP_DDL=true`, `ENABLE_CRON_ENDPOINTS=<false>`
- **Storage (DB/Object):** `DATABASE_URL` set: `True`, `LOGS_DATABASE_URL` set: `True`, S3 endpoint: `<AWS default>`
- **Exit (Exports/Forensics):** `FORENSIC_SIGNING_SECRET` set: `False`, Cold Archive present: `True`

## 2. Capabilities by Stage
### Access: Presence & Telemetry (5)
- `GET` `/api/v1/users/heartbeat` — `heartbeat` [OPEN/CHECK]
- `POST` `/api/v1/users/heartbeat` — `heartbeat` [OPEN/CHECK]
- `GET` `/api/v1/users/heartbeat/` — `heartbeat` [OPEN/CHECK]
- `POST` `/api/v1/users/heartbeat/` — `heartbeat` [OPEN/CHECK]
- `GET` `/api/v1/users/online` — `get_online_users` [AUTH/GATE]

### Core: Operations & Registry (3)
- `` `/` — `health_check` [OPEN/CHECK]
- `GET` `/` — `health_check` [OPEN/CHECK]
- `GET` `/api/v1/requests` — `get_global_hr_requests_fallback` [AUTH/GATE]

### Entry: Autonomous/Cron Triggers (2)
- `POST` `/api/v1/cron/trigger-briefing` — `external_trigger_briefing` [OPEN/CHECK]
- `POST` `/api/v1/cron/trigger-compliance` — `external_trigger_compliance` [OPEN/CHECK]

### Exit: Audit & Activity Logs (1)
- `GET` `/api/v1/audit-logs` — `get_audit_logs` [AUTH/GATE]

### Exit: Exports, Forensics & Cold Archive (5)
- `GET` `/api/v1/audit-logs/export` — `export_audit_logs_excel` [AUTH/GATE]
- `GET` `/api/v1/database/export` — `export_master_database` [AUTH/GATE]
- `GET` `/api/v1/export-master` — `export_master_database` [AUTH/GATE]
- `GET` `/api/v1/export-master-database` — `export_master_database` [AUTH/GATE]
- `POST` `/api/v1/exports/verify-integrity` — `verify_exported_workbook_integrity` [AUTH/GATE]

## 3. Routes Without Static Auth/Gate Hint (8)
- `` `/` — `health_check`
- `GET` `/` — `health_check`
- `POST` `/api/v1/users/heartbeat/` — `heartbeat`
- `POST` `/api/v1/users/heartbeat` — `heartbeat`
- `GET` `/api/v1/users/heartbeat/` — `heartbeat`
- `GET` `/api/v1/users/heartbeat` — `heartbeat`
- `POST` `/api/v1/cron/trigger-compliance` — `external_trigger_compliance`
- `POST` `/api/v1/cron/trigger-briefing` — `external_trigger_briefing`