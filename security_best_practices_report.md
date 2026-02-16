# Security Best Practices Review Report

## Executive Summary
The codebase has strong foundations in several areas (input validation on many API models, CSRF protections on UI forms, token hashing, role checks, and parameterized SQL), but there are multiple high-risk secure-by-default gaps. The most critical issue is that unauthenticated users can self-register as `ADMIN`, which enables privilege escalation. In addition, deployment defaults in Docker Compose disable key protections (`API_AUTH_ENABLED`, `SECURITY_STRICT_MODE`), and UI mutation routes are unauthenticated unless optional UI auth flags are enabled. Medium-severity hardening gaps include unprotected `/redoc`, missing security headers/host validation, multipart DoS guard gaps, and sensitive payload logging/retention.

## Scope
- Reviewed Python/FastAPI services and deployment config.
- Focused on auth/authz, input handling, secrets, logging, operational safety, and secure-by-default behavior.
- Primary references: `services/orchestrator/app.py`, `services/orchestrator/db.py`, `services/orchestrator/client.py`, `infra/docker-compose.yml`, `services/*/app.py`, env templates.

## Positive Controls Observed
- Strong request model validation with `extra="forbid"` on many mutating orchestrator endpoints (`services/orchestrator/app.py:757`, `services/orchestrator/app.py:763`, `services/orchestrator/app.py:771`).
- Password hashing with PBKDF2-HMAC and constant-time compare (`services/orchestrator/auth.py:76`, `services/orchestrator/auth.py:105`).
- CSRF checks on UI state-changing actions (`services/orchestrator/app.py:751`, `services/orchestrator/app.py:2232`).
- Extensive SQL parameterization and query placeholder use (`services/orchestrator/db.py:683`, `services/orchestrator/db.py:745`, `services/orchestrator/db.py:1919`).
- Non-root containers in service Dockerfiles (`services/orchestrator/Dockerfile:18`, `services/job_requirement/Dockerfile:14`).

## Critical Findings

### [SBP-001] Unauthenticated users can self-register `ADMIN` accounts
- Severity: Critical
- Impact (one sentence): An external attacker can create an admin account and gain full privileged API/UI control without prior authorization.
- Location:
  - `services/orchestrator/app.py:195` (register route listed as public)
  - `services/orchestrator/app.py:898` (role normalization allows `ADMIN` and `CANDIDATE`)
  - `services/orchestrator/app.py:978` (registration path uses caller-supplied role)
  - `services/orchestrator/app.py:3158` (`POST /api/auth/register` is public)
- Evidence:
  - `AUTH_PUBLIC_ENDPOINTS` includes `/api/auth/register`.
  - `AuthRegisterRequest` accepts `role` and `_normalize_auth_role` allows `ADMIN`.
  - No inviter/approval/bootstrap-only constraint before creating admin users.
- Recommended secure-by-default fix:
  1. Never allow public registration to assign `ADMIN` directly.
  2. Force self-service registration role to `CANDIDATE` only.
  3. Add one of:
     - first-user bootstrap with one-time env token, or
     - invite-only admin creation endpoint restricted to existing admins.
  4. Add regression tests for attempted public admin registration returning `403`.

## High Findings

### [SBP-002] Deployment defaults disable core security controls
- Severity: High
- Location:
  - `infra/docker-compose.yml:55` (`API_AUTH_ENABLED=${API_AUTH_ENABLED:-false}`)
  - `infra/docker-compose.yml:57` (`SECURITY_STRICT_MODE=${SECURITY_STRICT_MODE:-false}`)
  - `infra/docker-compose.yml:58` (`UI_AUTH_ENABLED=${UI_AUTH_ENABLED:-false}`)
  - `infra/docker-compose.yml:61` (`CSRF_COOKIE_SECURE=${CSRF_COOKIE_SECURE:-false}`)
  - worker mirrors these defaults at `infra/docker-compose.yml:213`, `infra/docker-compose.yml:215`, `infra/docker-compose.yml:216`
- Impact:
  - Default local Compose startup runs with auth off and strict checks off, creating an unsafe baseline that is easy to accidentally reuse outside local-only contexts.
- Recommended secure-by-default fix:
  1. Switch compose defaults to secure values and require explicit opt-out for local dev.
  2. Provide a `docker-compose.dev.yml` override for insecure local convenience only.
  3. Fail fast at startup when externally bound and auth is disabled.

### [SBP-003] UI mutation routes are effectively unauthenticated unless optional flags are enabled
- Severity: High
- Location:
  - `services/orchestrator/app.py:489` (UI basic-auth check only if `UI_AUTH_ENABLED`)
  - `services/orchestrator/app.py:495` (UI account-auth check only if `UI_ACCOUNT_AUTH_ENABLED`)
  - `services/orchestrator/app.py:2358` (`POST /ui/jobs` mutates state)
  - `services/orchestrator/app.py:2420` (`POST /ui/candidates` mutates state)
  - `services/orchestrator/app.py:2721` / `services/orchestrator/app.py:2768` (`/ui/screenings/*` mutations)
- Impact:
  - If UI auth flags remain false, any user who can access `/ui` can perform state-changing actions using their own CSRF token.
- Recommended secure-by-default fix:
  1. Require authentication for all `/ui` routes by default.
  2. In strict mode, fail startup if both UI auth mechanisms are disabled and `/ui` is served.
  3. Keep CSRF as defense-in-depth, not primary access control.

### [SBP-004] Live-looking API secret present in local `.env`
- Severity: High (operational)
- Location:
  - `.env:4`
- Evidence:
  - A real-looking `OPENAI_API_KEY` value is present in local environment file.
  - `.env` is gitignored (`.gitignore:22`), but the secret remains at risk from local leaks, screenshots, shell history, or accidental copy.
- Recommended secure-by-default fix:
  1. Rotate the exposed key immediately.
  2. Prefer `.env.local.example` placeholders and secret manager injection.
  3. Add pre-commit secret scanning (e.g., `gitleaks`) and CI secret detection.

## Medium Findings

### [SBP-005] `/redoc` remains accessible even when docs are otherwise auth-protected
- Severity: Medium
- Location:
  - `services/orchestrator/app.py:456` (middleware protects `/docs` and `/openapi.json` only)
  - `services/orchestrator/app.py:483` (admin role check for `/docs` and `/openapi.json` only)
- Impact:
  - Route discovery/information disclosure remains possible via `/redoc`.
- Recommended secure-by-default fix:
  1. Add `/redoc` to the protected docs paths, or
  2. disable docs endpoints entirely in production via `docs_url=None, redoc_url=None, openapi_url=None`.

### [SBP-006] Missing baseline security headers and host-header allowlisting
- Severity: Medium
- Location:
  - `services/orchestrator/app.py:399` (app init)
  - `services/orchestrator/app.py:403` (only SlowAPI middleware added)
  - `main.py:34` (CORS middleware), but no security headers middleware.
- Impact:
  - Increased exposure to clickjacking, MIME sniffing, and host-header abuse in certain deployments.
- Recommended secure-by-default fix:
  1. Add middleware for `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, strict `Referrer-Policy`, and a conservative CSP for server-rendered UI.
  2. Add `TrustedHostMiddleware` with explicit host allowlist in production.

### [SBP-007] JSON body limits exist, but multipart/body handling can still stress resources before app checks
- Severity: Medium
- Location:
  - `services/orchestrator/app.py:421` (request-size middleware applies only to `application/json`)
  - `services/orchestrator/app.py:3644` and `services/orchestrator/app.py:3694` (file upload endpoints)
  - `services/orchestrator/resume_parser.py:117` (size check happens after multipart parsing)
- Impact:
  - Large multipart requests can consume disk/CPU/memory before application-level validation triggers.
- Recommended secure-by-default fix:
  1. Enforce request body limits at reverse proxy/load balancer (`client_max_body_size` or equivalent).
  2. Keep app-level checks and add explicit multipart parser limits where available.
  3. Consider stricter per-endpoint upload limits and rate limits for upload routes.

### [SBP-008] Sensitive trace/payload data retention and logging is broader than least-necessary
- Severity: Medium
- Location:
  - `services/orchestrator/app.py:4112` and `services/orchestrator/app.py:5182` (`log_audit(..., result["trace"])`)
  - `services/orchestrator/db.py:966` (audit payload persisted as full JSON)
  - `services/orchestrator/db.py:2424` (`set_screening_job_result` stores full result unless compact mode enabled)
  - `.env.example:33` (`SCREENING_COMPACT_RESULT_MODE=false`)
  - `services/job_requirement/client.py:22` (logs payload at info level)
- Impact:
  - Resume/job content and rich reasoning traces may be over-retained or logged beyond minimum need.
- Recommended secure-by-default fix:
  1. Default `SCREENING_COMPACT_RESULT_MODE=true`.
  2. Define retention windows and purge jobs for `audit_logs`/screening traces.
  3. Remove or redact payload logs (especially `job_requirement/client.py`).

## Low Findings

### [SBP-009] Internal service trust is network-only (no service auth)
- Severity: Low (can become High in flat or compromised networks)
- Location:
  - `services/*/app.py` service `/run` routes (e.g., `services/matching/app.py:15`, `services/fairness/app.py:15`)
  - `infra/docker-compose.yml:82`, `infra/docker-compose.yml:89`, `infra/docker-compose.yml:97`, etc. (internal exposure model)
- Impact:
  - Any actor with network path to internal services can invoke model pipelines directly.
- Recommended secure-by-default fix:
  1. Add service-to-service authentication (shared token or mTLS).
  2. Restrict network policy so only orchestrator/worker can call agent services.

## Suggested Secure-by-Default Improvement Plan
1. Block public admin registration immediately (SBP-001).
2. Flip secure deployment defaults and split dev overrides (SBP-002, SBP-003).
3. Patch docs/auth hardening (`/redoc`) and add security headers/trusted hosts (SBP-005, SBP-006).
4. Tighten upload DoS protections at edge and app levels (SBP-007).
5. Reduce sensitive logging/retention and rotate leaked local key (SBP-004, SBP-008).

## Verification Checklist After Remediation
- Attempt unauthenticated `POST /api/auth/register` with `role=ADMIN` and confirm rejection.
- Confirm unauthenticated calls to `/api/jobs`, `/ui/jobs`, `/docs`, `/redoc`, `/openapi.json` fail in hardened mode.
- Confirm security headers are present on UI/API responses.
- Confirm oversized multipart payloads are rejected by edge before app parser workload.
- Confirm audit tables and logs contain redacted/minimized data only.
