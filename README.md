# HireWise-AI: Glass Box Multi-Agent Recruitment Enhancement System

An MVP implementation of a transparent, multi-agent AI recruitment system designed to improve resume screening, candidate-job matching, and early-stage hiring decisions while emphasizing explainability, fairness, and accountability.

## 🎯 Project Overview

HireWise-AI addresses the limitations of traditional "Black Box" Applicant Tracking Systems (ATS) by providing:

- **Semantic Screening**: Matches candidates based on competencies, not just keywords
- **Transparency**: Every recommendation includes traceable evidence and clear reasoning
- **Fairness Controls**: Automated bias detection and escalation for edge cases
- **Explainability**: Chain-of-Thought reasoning and human-readable explanations
- **Human-in-the-Loop**: Critical decisions escalated for human review

## 🏗️ System Architecture

### Agent Ecosystem

The system comprises six specialized agents:

1. **Job Requirement Interpretation Agent**: Extracts mandatory vs. preferred skills from job descriptions
2. **Resume Analysis Agent**: Parses resumes and identifies skills, inferring proficiency levels
3. **Candidate Matching Agent**: Evaluates alignment with Chain-of-Thought scoring
4. **Fairness Review Agent**: Audits decisions for bias and protected criteria
5. **Explanation Agent**: Generates human-readable justifications
6. **Escalation Agent**: Routes decisions (ACCEPT/REJECT/ESCALATE)

### Workflow Stages

```
Job Description → Job Requirement Agent → Structured Requirements
                                                 ↓
Resume → Resume Analysis Agent → Candidate Profile
                                         ↓
                      Candidate Matching Agent → Match Score + CoT
                                         ↓
                      Fairness Review Agent → Audit Results
                                         ↓
                      Explanation Agent → Human-Readable Summary
                                         ↓
                      Escalation Agent → Final Decision (ACCEPT/REJECT/ESCALATE)
```

### Microservice Pipeline Diagram

```text
Client
  |
  v
Orchestrator (API Gateway)
  |
  +--> Job Requirement Service
  |       Input: JobDescription
  |       Output: StructuredJobRequirements
  |
  +--> Resume Analysis Service
  |       Input: Resume
  |       Output: CandidateProfile + redacted_resume
  |
  +--> Matching Service
  |       Input: CandidateProfile + StructuredJobRequirements
  |       Output: MatchingResponse
  |
  +--> Fairness Service
  |       Input: MatchingResponse
  |       Output: FairnessAudit
  |
  +--> Explanation Service
  |       Input: MatchingResponse + FairnessAudit + CandidateProfile
  |       Output: Explanation
  |
  +--> Escalation Service
          Input: MatchingResponse + FairnessAudit
          Output: EscalationDecision
```

### Service Interface Contracts (MVP)

| Service | Endpoint | Input | Output |
| --- | --- | --- | --- |
| Orchestrator | `POST /api/match` | `MatchingRequest` | `ScreeningResult` |
| Job Requirement | `POST /run` | `JobDescription` | `StructuredJobRequirements` |
| Resume Analysis | `POST /run` | `Resume` | `CandidateProfile`, `redacted_resume` |
| Matching | `POST /run` | `CandidateProfile`, `StructuredJobRequirements` | `MatchingResponse` |
| Matching | `GET /prefs` | (internal auth) | `MatchingPreferences` |
| Matching | `POST /prefs` | `MatchingPreferences` (internal auth) | `MatchingPreferences` |
| Fairness | `POST /run` | `MatchingResponse` | `FairnessAudit` |
| Explanation | `POST /run` | `MatchingResponse`, `FairnessAudit`, `CandidateProfile` | `Explanation` |
| Escalation | `POST /run` | `MatchingResponse`, `FairnessAudit` | `EscalationDecision` |
| SSE | `POST /sse/evaluate`, `POST /sse/replay` | `EvaluateRequest` / `ReplayRequest` | Unsigned deliberation package + verifier audit refs |

## 📁 Project Structure

```
hirewise-ai/
├── services/
│   ├── job_requirement/         # Job requirement microservice
│   ├── resume_analysis/         # Resume analysis microservice
│   ├── matching/                # Matching microservice
│   ├── fairness/                # Fairness microservice
│   ├── explanation/             # Explanation microservice
│   ├── escalation/              # Escalation microservice
│   ├── sse/                     # Screening Service Engine
│   └── orchestrator/            # Orchestrator service
├── shared/                      # Shared schemas and base classes
├── infra/
│   └── docker-compose.yml        # Local orchestration
├── docs/
│   ├── architecture.md           # System boundaries, trust model, invariants
│   └── services.md               # Service inventory and ownership map
├── scripts/
│   ├── reset_orchestrator_db.sh  # Recreate orchestrator.db schema
│   └── seed_dev_data.py          # Deterministic local seed data
├── main.py                       # Orchestrator entry point
├── pyproject.toml                # Canonical Python dependency declarations
├── uv.lock                       # Resolved Python lockfile for local/CI/Docker sync
├── requirements.txt              # Compatibility export for pip-only consumers during migration
├── .env.example                  # Environment variables template
├── .env.local.example            # Safe local-development defaults
└── README.md                     # This file
```

## 🚀 Getting Started

### Prerequisites

- Python 3.11+
- `uv`
- antiword (for .doc resume parsing; `brew install antiword` or `apt-get install antiword`)
- Redis (for async screening queue)

### Installation

1. **Clone the repository**
   ```bash
   cd hirewise-ai
   ```

2. **Sync the project virtual environment**
   ```bash
   uv sync --frozen --all-extras --group dev
   source .venv/bin/activate  # Optional; uv also supports `uv run ...`
   ```

3. **Configure environment**
   ```bash
   # Option 1 (production-leaning defaults)
   cp .env.example .env
   # Option 2 (safe local defaults, no real secrets)
   # cp .env.local.example .env
   ```

### Running the Application (Microservices)

Run all services via Docker Compose:

```bash
docker compose -f infra/docker-compose.yml up --build
```

For local direct-access development mode:

```bash
SECURITY_STRICT_MODE=false \
BREAK_GLASS_API_AUTH_ENABLED=false \
UI_ACCOUNT_AUTH_ENABLED=true \
CSRF_COOKIE_SECURE=false \
docker compose -f infra/docker-compose.yml up --build -d
```

`infra/docker-compose.yml` binds orchestrator to `127.0.0.1:8000` by default in this mode.
SSE remains an internal Docker service in local Compose runs and is not a required host-facing endpoint.

Or use one command via Make:

```bash
make up
```

Or local dev override mode:

```bash
make up-dev
```

`make up-dev` layers `infra/docker-compose.dev.yml` on top of the base Compose file and applies
local-safe HTTP overrides such as `SECURITY_STRICT_MODE=false` and `CSRF_COOKIE_SECURE=false`.

The Orchestrator API will be available at `http://localhost:8000`

- API Documentation: `http://localhost:8000/docs`
- Health: `http://localhost:8000/health`
- Web UI Dashboard: `http://localhost:8000/ui` (alias: `/ui/admin`)
- Admin Jobs Page: `http://localhost:8000/ui/admin/jobs`
- Admin Candidates Page: `http://localhost:8000/ui/admin/candidates`
- Admin Screenings View: `http://localhost:8000/ui/admin/screenings`
- Admin Reviews View: `http://localhost:8000/ui/admin/reviews`
- Admin UX Analytics Page: `http://localhost:8000/ui/admin/ux`
- Candidate Portal: `http://localhost:8000/ui/candidate`

Docker Compose also starts a Redis instance and an orchestrator worker for async screenings.
In Docker local development, validate SSE from inside the orchestrator container rather than via a host-published SSE port.

### Step-by-Step Setup, Run, and Test

1. Create and activate a virtual environment.
2. Sync dependencies with `uv sync --frozen --all-extras --group dev`.
3. Copy `.env.local.example` to `.env` for local-safe defaults (or `.env.example` for stricter baseline settings).
4. Start services with `make up` (or `docker compose -f infra/docker-compose.yml up --build`).
   For explicit local direct-access mode, use the environment-prefixed command above.
   `make up` verifies SSE container health, orchestrator host health, and orchestrator -> SSE connectivity on the Docker network.
5. Open the UI at `http://localhost:8000/ui`.
6. Run unit and integration tests with `make test` (or `uv run --frozen pytest tests/`).
7. Run end-to-end tests with `make e2e` (or `./scripts/run_e2e.sh`).
8. Run weekly scoring drift guardrails with `make scoring-drift-check` (or `python scripts/run_scoring_drift_checks.py --db orchestrator.db`).
   Use `--enforce` to persist enforced weekly guardrail state and return non-zero on breach (for rollback automation).

### Local DB Reset And Seed

```bash
make reset-orchestrator-db
make seed-dev-data
```

### OpenAI Setup (Unified GPT-5.4 Runtime Across Screening Pipeline)

1. Copy `.env.example` to `.env`
2. Set `OPENAI_API_KEY`
3. Keep runtime pinning values aligned:
   - `OPENAI_MODEL=gpt-5.4-2026-03-05`
   - `OPENAI_REASONING_EFFORT=xhigh`
   - `OPENAI_EXACT_MODEL_REQUIRED=true`
   - `OPENAI_ANALYSIS_STRICT=true`
4. Keep deliberation routing on v2 enforce mode by default:
   - `DELIBERATION_V2_ENABLED=true`
   - `DELIBERATION_V2_SHADOW_MODE=false`
   - `DELIBERATION_V2_ENFORCE_DECISION=true`

These settings pin the shared GPT-5.4 runtime, SSE deliberation v2, and orchestrator summary generation.
Structured role agents now override `reasoning_effort` per call for reliability:

- `job_requirement`, `resume_analysis`, `matching`, `fairness`, `explanation`, and `escalation` use `reasoning_effort=none`
- SSE deliberation and other high-judgment paths continue to use the strict `OPENAI_REASONING_EFFORT=xhigh` contract

When strict mode is enabled, model/runtime misconfiguration fails closed and degraded stages are forced to `ESCALATE`.

If your local `.env` predates the GPT-5.4 migration, `make up` now fails before Docker Compose starts. The quickest recovery is to recopy from `.env.local.example` or update:

- `OPENAI_MODEL=gpt-5.4-2026-03-05`
- `OPENAI_EXACT_MODEL_REQUIRED=true`
- `OPENAI_REASONING_EFFORT=xhigh`
- `OPENAI_ANALYSIS_STRICT=true`

`OPENAI_GPT52_REQUIRED` is removed and should not be present in local startup config.

### Environment Variables

- `OPENAI_API_KEY` (required in strict mode)
- `OPENAI_MODEL` (default: `gpt-5.4-2026-03-05`)
- `OPENAI_REASONING_EFFORT` (default: `xhigh`; structured role agents override this to `none` per call)
- `OPENAI_EXACT_MODEL_REQUIRED` (default: `true` in docker compose)
- `OPENAI_ANALYSIS_STRICT` (default: `true` in docker compose)
- `OPENAI_TIMEOUT_SECS` (default: `30`)
- `OPENAI_MAX_RETRIES` (default: `2`)
- `OPENAI_GENERATION_TIMEOUT_SECS` (default: `90`; fictional job/candidate generation and resume rewrite timeout budget)
- `OPENAI_GENERATION_REASONING_EFFORT` (default: `low`; generation-only override so synthetic content does not inherit deliberation latency)
- `OPENAI_JOB_GENERATION_MAX_OUTPUT_TOKENS` (default: `2200`; larger budget for fictional job JSON responses)
- `DELIBERATION_V2_ENABLED` (default: `true` in docker compose)
- `DELIBERATION_V2_SHADOW_MODE` (default: `false` in docker compose)
- `DELIBERATION_V2_ENFORCE_DECISION` (default: `true` in docker compose)
- `FINAL_SUMMARY_AI_ENABLED` (default: `true`; use GPT-5.4 summary generation for admin finalize when summary is blank)
- `FINAL_SUMMARY_AI_TIMEOUT_SECONDS` (default: `12`)
- `FINAL_SUMMARY_AI_MAX_INPUT_CHARS` (default: `6000`)
- `FINAL_SUMMARY_AI_MAX_OUTPUT_TOKENS` (default: `280`)
- `FINAL_SUMMARY_AI_TEMPERATURE` (default: `0.2`)
- `AGENTIC_COORDINATOR_MODEL` (optional: enable LLM-driven routing of agent steps)
- `AGENTIC_ENABLE_TERMINAL_PARALLELISM` (default: `true`; runs explanation + escalation concurrently when coordinator routing is disabled)
- `ORCHESTRATION_ENGINE` (default: `legacy`; valid values: `legacy`, `langgraph`)
- `LANGGRAPH_CHECKPOINT_DB_PATH` (default: `langgraph_checkpoints.db`; SQLite checkpoint store for durable LangGraph execution)
- `LANGGRAPH_DURABILITY_MODE` (default: `async`; valid values: `sync`, `async`, `exit`)
- `LANGSMITH_TRACING` (default: `false`; enable LangSmith tracing)
- `LANGSMITH_API_KEY` (optional; required when `LANGSMITH_TRACING=true`)
- `LANGSMITH_PROJECT` (default: `hirewise-orchestrator`)
- `LANGSMITH_ENDPOINT` (optional override)
- `LANGSMITH_WORKSPACE_ID` (optional)
- `LANGSMITH_HIDE_INPUTS` (default: `true`; enforced for redacted tracing mode)
- `LANGSMITH_HIDE_OUTPUTS` (default: `true`; enforced for redacted tracing mode)
- `LANGSMITH_HIDE_METADATA` (default: `false`; required for metadata-only traces)
- `MAX_UPLOAD_MB` (default: `5`)
- `MAX_TEXT_CHARS` (default: `50000`)
- `ANTIWORD_PATH` (optional override for the antiword binary)
- `REDIS_URL` (default: `redis://redis:6379/0`)
- `RQ_QUEUE_NAME` (default: `screenings`)
- `SCREENING_TIMEOUT_SECS` (default: `600`)
- `SCREENING_MAX_RETRIES` (default: `2`)
- `ORCHESTRATOR_HTTP_TIMEOUT_SECS` (default: `30`)
- `ORCHESTRATOR_HTTP_MAX_RETRIES` (default: `2`)
- `ORCHESTRATOR_HTTP_MAX_FAILURES` (default: `3`)
- `ORCHESTRATOR_HTTP_COOLDOWN_SECS` (default: `30`)
- `KEYSET_OFFSET_THRESHOLD_ROWS` (default: `5000`)
- `PERF_METRICS_ENABLED` (default: `true`)
- `PERF_METRICS_WINDOW_SIZE` (default: `256`)
- `SCREENING_COMPACT_RESULT_MODE` (default: `true`; stores compact screening payload in `screening_jobs` and keeps full trace in `audit_logs`)
- `GZIP_MINIMUM_SIZE` (default: `1024`; minimum response size in bytes before gzip compression is applied)
- `AUDIT_LOG_RETENTION_DAYS` (default: `30`; purges audit logs older than this many days during startup)
- `RESTRICTED_TIMELINE_RETENTION_DAYS` (default: `30`; scrubs stored `raw_ciphertext` from older restricted timeline events while keeping structured provenance)
- `ARCHIVED_SCREENING_RETENTION_DAYS` (optional; when set, purges archived screenings older than this many days during startup)
- `ARCHIVED_JOB_RETENTION_DAYS` (optional; when set, purges archived jobs older than this many days when they have no linked screenings)
- `DELETED_CANDIDATE_RETENTION_DAYS` (optional; when set, purges deleted candidates older than this many days when they have no linked screenings)
- `LANGGRAPH_CHECKPOINT_RETENTION_DAYS` (optional advisory setting surfaced in retention status; automatic checkpoint GC is not enabled yet)
- `ORCHESTRATOR_SQLITE_WAL_ENABLED` (default: `false`, opt-in)
- `ORCHESTRATOR_SQLITE_SYNCHRONOUS_MODE` (optional: `OFF`, `NORMAL`, `FULL`, `EXTRA`)
- `ORCHESTRATOR_SQLITE_CACHE_SIZE_KB` (optional positive integer)
- `ORCHESTRATOR_SQLITE_MMAP_SIZE_BYTES` (optional non-negative integer)
- `ORCHESTRATOR_SQLITE_TEMP_STORE` (optional: `DEFAULT`, `FILE`, `MEMORY`)
- `SECURITY_STRICT_MODE` (default: `true`; enforces secure startup requirements)
- `ALLOW_LOOPBACK_SENSITIVE_ACCESS` (default: `false`; local-dev override for sensitive fields)
- `BREAK_GLASS_API_AUTH_ENABLED` (default: `false`; enables explicit admin/internal API key fallback only for `/api/admin/*` and approved internal surfaces)
- `BREAK_GLASS_API_AUTH_KEY` (optional break-glass secret for `X-API-Key` / bearer-token admin fallback)
- `ACCOUNT_AUTH_ENABLED` (default: runtime-configured; enables account-session auth resolution)
- `AUTH_REGISTER_ENABLED` (default: runtime-configured; controls whether `/api/auth/register` is open)
- `AUTH_TOKEN_PEPPER` (required when account-session auth is enabled outside local/test fallbacks)
- `AUTH_PASSWORD_MIN_LENGTH` (default: `12`)
- `AUTH_PASSWORD_HASH_ITERATIONS` (default: `390000`)
- `AUTH_ACCESS_TOKEN_TTL_SECONDS` (default: `900`)
- `AUTH_REFRESH_TOKEN_TTL_SECONDS` (default: `604800`)
- `AUTH_MAX_FAILED_LOGINS` (default: `5`)
- `AUTH_LOCKOUT_SECONDS` (default: `900`)
- `BREAK_GLASS_UI_BASIC_AUTH_ENABLED` (default: `false`; enables explicit basic-auth fallback only for `/ui/admin*`)
- `BREAK_GLASS_UI_BASIC_AUTH_USERNAME` (default: `admin`)
- `BREAK_GLASS_UI_BASIC_AUTH_PASSWORD` (used only when `BREAK_GLASS_UI_BASIC_AUTH_ENABLED=true`)
- `API_AUTH_ENABLED`, `API_AUTH_KEY`, `UI_AUTH_ENABLED`, `UI_AUTH_USERNAME`, `UI_AUTH_PASSWORD` remain as deprecated aliases for one migration cycle
- `UI_ACCOUNT_AUTH_ENABLED` (default: runtime-configured; controls whether UI access tokens are also issued as cookies)
- `UI_SESSION_COOKIE_NAME` (default: `ui_access_token`)
- `UI_REDESIGN_ENABLED` (default: `false`; forces redesigned UI for all users)
- `UI_REDESIGN_SHADOW_ENABLED` (default: `true`; enables opt-in/cohort redesign rollout)
- `UI_REDESIGN_COHORT_PERCENT` (default: `0`; percent of users auto-assigned to redesign when shadow mode is enabled)
- `UI_VARIANT_COOKIE_NAME` (default: `ui_variant`; stores selected UI variant)
- `UI_TELEMETRY_ENABLED` (default: `true`; enables client-to-server UI event ingestion)
- `UI_TELEMETRY_MAX_BATCH_SIZE` (default: `50`; maximum events accepted per ingestion request)
- `UI_TELEMETRY_MAX_METADATA_BYTES` (default: `2048`; max serialized metadata per event)
- `UI_TELEMETRY_MAX_FIELD_LENGTH` (default: `120`; max length for event text fields)
- `UI_TELEMETRY_MAX_EVENT_AGE_SECONDS` (default: `86400`; rejects stale/future event timestamps beyond this window)
- `CSRF_COOKIE_SECURE` (default: `true`)
- `LOGINLESS_MODE_ENABLED` (default: `true` only in `local`/`test`; seeds local principals when no account session or fallback auth is used)
- `LOGINLESS_ADMIN_EMAIL` (default: `local.admin@hirewise.local`; seeded admin identity)
- `LOGINLESS_CANDIDATE_EMAIL` (default: `local.candidate@hirewise.local`; seeded candidate identity)
- `LOGINLESS_SEED_PASSWORD` (local/test-only seed password used when loginless principals are created)
- `API_MAX_REQUEST_BYTES` (default: `131072`; max JSON payload size for `/api` write endpoints)
- `API_MAX_MULTIPART_BYTES` (default: `5242880`; max declared multipart payload size for candidate upload routes)
- `TRUSTED_HOSTS` (default: `localhost,127.0.0.1,testserver`; host allowlist for trusted-host middleware)
- `INTERNAL_SERVICE_AUTH_TOKEN` (required in strict mode; used for orchestrator -> service `/run` authentication)
- `RATE_LIMIT_DEFAULT` (default: `60/minute`)
- `RATE_LIMIT_GENERATE` (default: `10/minute`)
- `RATE_LIMIT_UPLOAD` (default: `30/minute`)
- `RATE_LIMIT_AUTH_REGISTER` (default: `15/minute`)
- `RATE_LIMIT_AUTH_LOGIN` (default: `30/minute`)
- `RATE_LIMIT_AUTH_REFRESH` (default: `60/minute`)
- `RATE_LIMIT_AUTH_LOGOUT` (default: `60/minute`)
- `RATE_LIMIT_UI_EVENTS` (default: `120/minute`; UI telemetry ingestion limit)
- `MATCHING_TRANSFERABLE_CREDIT` (default: `0.55`; partial credit for transferable skill-family matches)
- `MATCHING_EXPERIENCE_RECOVERY_MAX` (legacy compatibility knob; deterministic eligibility scoring no longer applies mandatory-gap recovery bonuses)
- `MATCHING_ROLE_PROFILES_JSON` (optional JSON map of role-family scoring profiles; overrides built-in defaults per family, including escalation thresholds, eligibility weights, ratio-gamma smoothing, and auto-review threshold/uplift keys such as `auto_review_apply_score_threshold`, `auto_review_borderline_score_threshold`, and `auto_review_coverage_uplift_*`)
- `ESCALATION_ENABLE_AUTO_REJECT` (default: `false`; when `true`, strict auto-reject path is enabled)
- `ESCALATION_ACCEPT_THRESHOLD` (optional global override for accept threshold; default uses role-family profile)
- `ESCALATION_REJECT_THRESHOLD` (optional global override for reject threshold; default uses role-family profile)
- `ESCALATION_MIN_REJECT_CONFIDENCE` (optional global override for reject confidence guardrail)
- `ESCALATION_MIN_EVIDENCE_CONFIDENCE` (optional global override for low-confidence escalation guardrail)
- `ESCALATION_MIN_ACCEPT_CONFIDENCE` (optional global override for confidence required before auto-accept)
- `ESCALATION_FAIRNESS_MIN_RISK` (default: `MEDIUM`; minimum fairness risk level that forces escalation)
- `FALSE_NEGATIVE_REVIEW_MIN_SAMPLES` (default: `5`; minimum reviewed false-negative samples required before suggesting weight changes)
- `FALSE_NEGATIVE_REVIEW_MAX_STEP` (default: `0.05`; max single-step transferable-credit adjustment per tuning suggestion)
- `FALSE_NEGATIVE_REVIEW_TRIM_RATIO` (default: `0.10`; trimmed-mean ratio applied to admin feedback outliers)
- `FALSE_NEGATIVE_REVIEW_LOWER_BOUND` (default: `0.35`; lower safety bound for suggested transferable credit)
- `FALSE_NEGATIVE_REVIEW_UPPER_BOUND` (default: `0.85`; upper safety bound for suggested transferable credit)
- `FALSE_NEGATIVE_FEEDBACK_MAX_NOTE_CHARS` (default: `1200`; max evidence note length for false-negative feedback entries)
- `FALSE_NEGATIVE_FEEDBACK_TUNING_LOOKBACK` (default: `250`; max recent feedback records considered for tuning summary)
- `REQUIREMENT_LABEL_MAX_SKILL_CHARS` (default: `120`; max normalized requirement-skill length for reviewer labels)
- `REQUIREMENT_LABEL_MAX_NOTE_CHARS` (default: `600`; max reviewer note length for requirement labels)
- `AUTO_REVIEW_MAX_OPEN_JOBS` (default: `50`; upper bound on jobs scanned per candidate auto-review run)
- `AUTO_REVIEW_APPLY_SCORE_THRESHOLD` (default: `0.42`; global fallback minimum eligibility score for direct `APPLY` suggestion)
- `AUTO_REVIEW_BORDERLINE_SCORE_THRESHOLD` (default: `0.36`; global fallback borderline score floor for experience-based `APPLY` suggestions)
- `AUTO_REVIEW_BORDERLINE_EXPERIENCE_ALIGNMENT` (default: `0.72`; global fallback minimum experience-alignment signal for borderline `APPLY`)
- `AUTO_REVIEW_MIN_MANDATORY_RATIO` (deprecated compatibility setting; auto-review no longer gates on mandatory ratio)
- `AUTO_REVIEW_MIN_SCORE` (deprecated compatibility setting; replaced by apply/borderline thresholds)
- `AUTO_REVIEW_TRANSFERABLE_CREDIT` (default: `0.55`; transferable-credit ratio for candidate auto-review skill matching)
- `AUTO_REVIEW_EXPERIENCE_OVERRIDE_SIGNAL` (deprecated compatibility setting; replaced by `AUTO_REVIEW_BORDERLINE_EXPERIENCE_ALIGNMENT`)
- `AUTO_REVIEW_EXPERIENCE_OVERRIDE_MANDATORY_RATIO` (deprecated compatibility setting; auto-review no longer uses mandatory-ratio gating)
- `CANDIDATE_PER_JOB_AI_DECISION_ENABLED` (default: `false`; enables per-job AI decision endpoint/UI in candidate auto-review)

### Security Hardening

- **Primary auth model**: account-session auth remains active for `/api/auth/*`, role-scoped API access, and UI access-token flows.
- **Controlled fallbacks**: API key and UI basic-auth fallbacks still exist when explicitly enabled; they are tracked in `docs/deprecation_ledger.md` as transitional surfaces.
- **Loginless mode**: seeded admin/candidate principals are local/test-only conveniences and must not be treated as a production auth model.
- **Role guard**: `/api/admin/*` and `/ui/admin*` require admin scope; `/api/candidate/*` and `/ui/candidate*` require candidate scope.
- **CSRF**: UI forms include CSRF tokens; use `CSRF_COOKIE_SECURE=true` in HTTPS environments.
- **Docs access**: interactive docs remain available and run under the current auth middleware and hardened docs CSP.
- **Request size guard**: JSON writes on `/api` are capped by `API_MAX_REQUEST_BYTES`; multipart candidate uploads are capped by `API_MAX_MULTIPART_BYTES`.
- **Rate limiting**: configure `RATE_LIMIT_DEFAULT`, `RATE_LIMIT_GENERATE`, `RATE_LIMIT_UPLOAD`, and `RATE_LIMIT_UI_EVENTS` to mitigate abuse.
- **Host and browser hardening**: trusted-host allowlist (`TRUSTED_HOSTS`) and security headers (CSP, `nosniff`, `X-Frame-Options`, `Referrer-Policy`) are enabled by default.
- **Internal service auth**: orchestrator-to-service `/run` calls and SSE helper endpoints require `X-Internal-Service-Token` and `INTERNAL_SERVICE_AUTH_TOKEN`.
- **Sensitive fields by opt-in**: `/api/candidates/{id}`, `/api/matches`, and `/api/screenings` redact sensitive payloads by default; request details with `include_resume=true` or `include_result=true`.
- **Trace minimization**: compact screening results are enabled by default, old audit logs are purged via `AUDIT_LOG_RETENTION_DAYS`, and older restricted timeline ciphertext is scrubbed via `RESTRICTED_TIMELINE_RETENTION_DAYS`.
- **Operational observability**: authenticated admins can inspect latency at `/api/perf/latency` and workflow/retention snapshots at `/api/perf/workflows`.
- **Local-host bind**: in Docker Compose, orchestrator binds to `127.0.0.1` by default; internal services and Redis stay on the Docker network.

### Documentation Guide

- `README.md`: product overview, architecture summary, quick start, and major interfaces.
- `GETTING_STARTED.md`: local setup, test commands, and runbook-oriented developer workflow.
- `docs/architecture.md`: trust boundaries, invariants, and data flow.
- `docs/services.md`: service inventory, owner groups, auth surface notes, and dependency map.
- `docs/archive/`: historical reports and archived working artifacts that are no longer current source of truth.

### Deployment Note

If this project was previously run with weak auth defaults, rotate any exposed API keys and deploy this hardening patch before exposing the service publicly.

### Agentic Orchestration

The orchestrator treats each screening step (job requirement, resume analysis, matching, fairness, explanation, escalation) as a distinct agent with explicit tool permissions. Each run captures an `agentic_trace` in the reasoning trace. By default, agents execute in a deterministic order, and explanation/escalation run in parallel when `AGENTIC_ENABLE_TERMINAL_PARALLELISM=true`. Set `AGENTIC_COORDINATOR_MODEL` (and `OPENAI_API_KEY`) to allow a GPT-4o coordinator to select the next agent dynamically.

### LangGraph Orchestration + LangSmith

- Set `ORCHESTRATION_ENGINE=langgraph` to run the pipeline on LangGraph.
- LangGraph uses SQLite checkpoints (`LANGGRAPH_CHECKPOINT_DB_PATH`) with durable resume semantics.
- Worker screenings reuse thread IDs (`screening:<id>`) so retries resume from the most recent checkpointed node.
- Sync runs use `sync:<trace_id>` thread IDs.
- `reasoning_trace.orchestration` includes:
  - `engine`
  - `thread_id`
  - `resumed_from_checkpoint`
  - `checkpoint_namespace`
  - `durability_mode`
- LangSmith tracing is metadata-redacted by default:
  - Inputs and outputs are hidden.
  - Safe metadata fields are traced (trace IDs, stage, status, latency, engine, hashed candidate ID).

### Resume Inputs

Supported resume inputs:
- Plain text (paste into the UI or submit as `resume_text`)
- PDF, DOCX, DOC uploads

### Example Usage

```bash
curl -X POST http://localhost:8000/api/match \
  -H "Content-Type: application/json" \
  -d '{
    "job_description": {
      "title": "Senior Python Developer",
      "description": "We are looking for a senior Python developer with experience in AWS and Docker. Must have: Python, AWS. Preferred: Kubernetes, React",
      "mandatory_skills": ["Python", "AWS"],
      "preferred_skills": ["Kubernetes", "React"],
      "primary_skills": ["Python", "AWS"],
      "additional_skills": ["Kubernetes", "React"]
    },
    "resume": {
      "candidate_id": "cand_001",
      "content": "Senior Python developer with 8 years of experience. Expert in Python, AWS, and Docker. Have worked with Kubernetes clusters.",
      "skills": [],
      "experience_years": 8.0
    }
  }'
```

### New API Endpoints

- `POST /api/auth/register` — Account registration route (guarded by `AUTH_REGISTER_ENABLED`)
- `POST /api/auth/login` — Account login route with session issuance
- `POST /api/auth/refresh` — Refresh account session
- `POST /api/auth/logout` — Logout current or all sessions
- `GET /api/auth/me` — Fetch current authenticated account principal
- `GET /api/auth/sessions` — List current account sessions
- `POST /api/auth/sessions/{session_id}/revoke` — Revoke a specific session
- `POST /api/auth/password/update` — Rotate account password and refresh session
- `GET /api/admin/health` — Admin-only role guard health route
- `GET /api/candidate/health` — Candidate-only role guard health route
- `POST /api/ui/events` — Batched UI telemetry ingestion (redaction-safe metadata only)
- `GET /api/admin/ui-analytics/funnels` — Admin funnel conversion/drop-off summary from UI telemetry events
- `GET /api/admin/ui-analytics/paths` — Admin path + friction summary (rage-click, backtrack, repeat-action counts)
- `POST /api/candidate/auto-review/{run_id}/decision/per-job` — Feature-flagged per-job `APPLY`/`SKIP` decision commit for a pending auto-review run (suggestion payload includes deterministic `decision_reason_codes`, `uplift_reason_codes`, and `decision_path`)
- `GET /api/admin/contracts/foundation` — Canonical admin contract report for core API/UI route coverage
- `GET /api/admin/contracts/decision-intelligence` — Canonical admin contract report for decision-intelligence route coverage
- `GET /api/admin/parity/milestone-1..4` — Deprecated legacy aliases for the contract reports above
- `GET /api/admin/jobs/{job_id}/top-candidates` — Deterministic top `3`, `4`, or `5` candidate ranking for one job
- `POST /api/jobs` — Create a job (calls Job Requirement service + stores structured requirements)
- `GET /api/jobs` — List jobs (`include_archived=true` includes archived jobs)
- `POST /api/jobs/{job_id}/archive` — Archive a job (idempotent; blocked when active screenings exist)
- `DELETE /api/jobs/{job_id}` — Purge a job (hard delete; blocked while linked screenings exist)
- `POST /api/candidates` — Create a candidate from text or file upload (multipart)
- `GET /api/candidates` — List candidates (metadata only; `include_archived=true` includes archived candidates)
- `GET /api/candidates/{candidate_id}` — Fetch candidate detail (use `include_resume=true` for raw resume text)
- `PATCH /api/candidates/{candidate_id}` — Update candidate resume (text or file; use `include_resume=true` to return resume text)
- `DELETE /api/candidates/{candidate_id}` — Backward-compatible archive (soft delete)
- `POST /api/candidates/{candidate_id}/archive` — Explicit archive alias for candidate lifecycle
- `DELETE /api/candidates/{candidate_id}/purge` — Purge candidate (hard delete; blocked while linked screenings exist)
- `POST /api/candidates/generate` — Generate candidates with GPT-5 and save
- `GET /api/admin/candidates/generation-jobs` — List recent async bulk fictional-resume generation jobs with progress
- `GET /api/admin/candidates/generation-jobs/{job_id}` — Fetch one async bulk generation job status/detail
- `POST /api/admin/candidates/generation-jobs/{job_id}/cancel` — Cancel a queued/running async bulk generation job
- `POST /api/screenings` — Enqueue a screening job for a job + candidate
- `POST /api/screenings/batch` — Enqueue screening jobs for one job + multiple candidates (atomic validation)
- `GET /api/screenings` — List screening jobs with statuses (use `include_result=true` for full payload; `include_archived=true` includes archived rows)
- `GET /api/screenings/{id}` — Fetch screening status (use `include_result=true` for full result)
- `POST /api/screenings/{id}/archive` — Archive a screening job (blocked for `QUEUED`/`RUNNING`)
- `DELETE /api/screenings/{id}` — Purge a screening job (hard delete + review cleanup; blocked for `QUEUED`/`RUNNING`)
- `GET /api/reviews` — List human-review cases (`status`, `job_id`, `candidate_id` filters; use `include_result=true` for screening payload)
- `GET /api/reviews/{id}` — Fetch a specific human-review case (`include_result=true` includes screening payload and reviewer notes)
- `POST /api/reviews/{id}/resolve` — Resolve an open review with final action + reviewer metadata
- `GET /api/queue` — Queue backlog and availability
- `POST /api/matches` — Run a synchronous match for a job + candidate and store the result (`include_result=true` for full result)
- `GET /api/matches` — List matches (`include_result=true` for full results)
- `GET /api/matches/{id}` — Fetch a match by id (`include_result=true` for full result)
- `GET /api/perf/latency` — Lightweight in-process latency metrics for list endpoints plus Milestone 4 ranking/finalize paths
- `POST /api/match` — Legacy endpoint (kept for backward compatibility)

### Pagination

List endpoints accept:
- `page` (default: 1)
- `page_size` (default: 25, max: 100)
- `cursor` (optional opaque keyset cursor for `/api/matches`, `/api/screenings`, `/api/reviews`)

For `/api/matches`, `/api/screenings`, and `/api/reviews`:
- Offset mode is used when `cursor` is omitted and `(page - 1) * page_size <= KEYSET_OFFSET_THRESHOLD_ROWS`.
- High-offset requests return `400` with `PAGINATION_CURSOR_REQUIRED`.
- Cursor mode requires `page=1`, otherwise `400` with `PAGINATION_CONFLICT`.

Response format:
```json
{
  "items": [],
  "page": 1,
  "page_size": 25,
  "total": 0,
  "pages": 0,
  "next_cursor": null,
  "pagination_mode": "offset"
}
```

UI pagination (`GET /ui`) keeps page/offset controls for jobs and candidates. Screening and review tables use a hybrid model that mirrors the API:

- Low offsets use existing `screening_page` / `review_page` pagination.
- When requested offset exceeds `KEYSET_OFFSET_THRESHOLD_ROWS`, UI automatically switches to keyset mode (no deep offset scan), shows a warning banner, and continues with cursor-based links.
- Cursor state is carried in query params:
  - `screening_cursor`
  - `screening_cursor_stack`
  - `review_cursor`
  - `review_cursor_stack`
- Cursor stack parameters are opaque base64url payloads used to support full `Prev`/`Next` navigation in keyset mode.

### Full API Curl Examples

```bash
curl -X POST http://localhost:8000/api/jobs \
  -H "Content-Type: application/json" \
  -d '{"title":"Senior Python","description":"Must have Python","mandatory_skills":["Python"],"preferred_skills":["Docker"],"primary_skills":["Python"],"additional_skills":["Docker"]}'

curl http://localhost:8000/api/jobs

curl -X POST http://localhost:8000/api/jobs/1/archive

# Purge is blocked while linked screenings still exist.
curl -X DELETE http://localhost:8000/api/jobs/1

curl -X POST http://localhost:8000/api/candidates \
  -F "candidate_id=cand_001" \
  -F "resume_text=Python developer with 6 years experience"

curl -X POST http://localhost:8000/api/candidates \
  -F "candidate_id=cand_002" \
  -F "resume_file=@/path/to/resume.pdf"

curl http://localhost:8000/api/candidates

curl http://localhost:8000/api/candidates/cand_001

curl -X PATCH http://localhost:8000/api/candidates/cand_001 \
  -F "resume_text=Updated resume text"

curl "http://localhost:8000/api/candidates/cand_001?include_resume=true"

# Backward-compatible behavior: this endpoint archives (soft delete) candidate rows.
curl -X DELETE http://localhost:8000/api/candidates/cand_001

curl -X POST http://localhost:8000/api/candidates/cand_001/archive

# Purge is blocked while linked screenings still exist.
curl -X DELETE http://localhost:8000/api/candidates/cand_001/purge

curl -X POST http://localhost:8000/api/candidates/generate \
  -H "Content-Type: application/json" \
  -d '{"role_target":"Data Analyst","seniority":"mid","experience_years":3,"skills":["SQL","Python"],"location":"Austin, TX","count":2,"candidate_id_prefix":"cand_gen"}'

curl "http://localhost:8000/api/admin/candidates/generation-jobs?limit=10"

curl -X POST "http://localhost:8000/api/admin/candidates/generation-jobs/1/cancel"

curl "http://localhost:8000/api/candidates?page=2&page_size=5&include_archived=true"

curl -X POST http://localhost:8000/api/screenings \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: screening-001" \
  -d '{"job_id":1,"candidate_id":"cand_001"}'

curl -X POST http://localhost:8000/api/screenings/batch \
  -H "Content-Type: application/json" \
  -d '{"job_id":1,"candidate_ids":["cand_001","cand_002"],"idempotency_key_prefix":"screen-batch-2026-01-01"}'

curl "http://localhost:8000/api/screenings?include_archived=true"

curl "http://localhost:8000/api/screenings/1?include_result=true"

curl -X POST http://localhost:8000/api/screenings/1/archive

curl -X DELETE http://localhost:8000/api/screenings/1

curl "http://localhost:8000/api/reviews?status=OPEN"

curl "http://localhost:8000/api/reviews/1?include_result=true"

curl "http://localhost:8000/api/reviews?status=OPEN&page_size=25&cursor=<opaque-cursor>"

curl -X POST http://localhost:8000/api/reviews/1/resolve \
  -H "Content-Type: application/json" \
  -d '{"action":"ACCEPT","reviewer_id":"recruiter_01","reviewer_notes":"Manual review approved for interview."}'

curl http://localhost:8000/api/queue

curl -X POST "http://localhost:8000/api/matches?include_result=true" \
  -H "Content-Type: application/json" \
  -d '{"job_id":1,"candidate_id":"cand_001"}'

curl "http://localhost:8000/api/matches?include_result=true"

curl "http://localhost:8000/api/matches?page_size=25&cursor=<opaque-cursor>"

curl http://localhost:8000/api/matches/1

curl http://localhost:8000/api/perf/latency

curl -X POST http://localhost:8000/api/match \
  -H "Content-Type: application/json" \
  -d '{"job_description":{"title":"Senior Python","description":"Must have Python","mandatory_skills":["Python"],"preferred_skills":["Docker"],"primary_skills":["Python"],"additional_skills":["Docker"]},"resume":{"candidate_id":"cand_legacy","content":"Python developer","skills":[],"experience_years":5}}'
```

## 📊 Response Format

```json
{
  "candidate_id": "cand_001",
  "job_id": "job_001",
  "action": "ACCEPT",
  "score": 95.0,
  "explanation": "Candidate is strongly recommended for interview. Matched critical skills: Python, AWS, Kubernetes, Docker. Overall compatibility score: 95.0/100.",
  "reasoning_trace": { ... },
  "should_escalate": false
}
```

## 🔑 Key Features

### 1. Chain-of-Thought Reasoning
Every matching decision includes explicit reasoning steps for auditability and explainability.

### 2. Fairness Auditing
Automated checks for:
- Protected criteria (age, gender, race, etc.)
- Educational prestige bias
- Employment gap discrimination

### 3. Escalation Framework
Cases are escalated to human review when:
- Fairness concerns are detected
- Match confidence is moderate (50-80%)
- Ambiguous or borderline matches

Escalated cases automatically create an `OPEN` review record in the human review queue. Reviewers can resolve each case with a final `ACCEPT`, `REJECT`, or `ESCALATE` action, reviewer identity, and notes. Review payloads now also carry additive escalation metadata (category, SLA target, original automated decision), while final-decision provenance records reviewer actions, obligations, and original-vs-final disposition changes so clients can display the full human-escalation operating trail.

### 4. Sensitive Data Handling
Sensitive resume/result fields are redacted on selected read paths by default. Additional
PII minimization work is tracked in `docs/security_backlog.md`.

## 🧰 Suggested Next Features

- Role-based access control and audit access
- Admin UI for reviewing audit logs and fairness flags
- Vector search for richer semantic matching
- Metrics and tracing for latency and model costs

## 🧪 Testing

Run unit tests:

```bash
pytest tests/
```

One-command workflow:

```bash
make test
```

### E2E + Live OpenAI Tests

Run the Docker Compose end-to-end flow:

```bash
./scripts/run_e2e.sh
```

Or with one command:

```bash
make e2e
```

The script prefers a local venv (`.venv311`, `.venv`, or `venv`) and falls back to `python3`. To override:

```bash
PYTHON_BIN=/path/to/python ./scripts/run_e2e.sh
```

To include live OpenAI integration tests (hallucination checks, agent behavior):

```bash
RUN_LIVE_OPENAI=1 OPENAI_API_KEY=... ./scripts/run_e2e.sh
```

To run evaluation benchmark tests (requires full downstream service stack):

```bash
RUN_EVAL=1 OPENAI_API_KEY=... pytest tests/test_evaluation.py
```

The `CI-E2E` GitHub Actions workflow is manual-only (`workflow_dispatch`) to avoid cost/flakiness.

### Playwright UI Telemetry E2E

Run standalone admin UI desktop/mobile browser flows with telemetry assertions:

```bash
RUN_E2E_UI_PLAYWRIGHT=1 \
ORCHESTRATOR_URL=http://localhost:8000 \
BREAK_GLASS_API_AUTH_KEY=<YOUR_API_KEY> \
pytest tests/e2e/test_ui_playwright_flows.py
```

Notes:
- These tests are opt-in and skipped unless `RUN_E2E_UI_PLAYWRIGHT=1`.
- Install Playwright and browser binaries first if not already available:

```bash
uv sync --frozen --all-extras --group dev
uv run --frozen playwright install chromium
```

### Milestone 4 Release Hardening Runbook

Use these smoke checks before releasing Milestone 4 changes:

```bash
# 1) Top-candidates ranking (computed + cache path)
curl -sS "http://localhost:8000/api/admin/jobs/1/top-candidates?limit=3" \
  -H "Authorization: Bearer <ADMIN_ACCESS_TOKEN>" | jq

curl -sS "http://localhost:8000/api/admin/jobs/1/top-candidates?limit=3" \
  -H "Authorization: Bearer <ADMIN_ACCESS_TOKEN>" | jq '.snapshot'

# 2) Finalize review with generated summary metadata
curl -sS -X POST "http://localhost:8000/api/admin/reviews/1/finalize" \
  -H "Authorization: Bearer <ADMIN_ACCESS_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"action":"ACCEPT","reason":"Manual policy verification complete","summary":""}' | jq '.final_decision.provenance'

# 3) Latency instrumentation includes ranking/finalize endpoint series
curl -sS "http://localhost:8000/api/perf/latency" \
  -H "Authorization: Bearer <ADMIN_ACCESS_TOKEN>" | jq '.metrics'
```

Recommended staging SLO gates:
- `GET /api/admin/jobs/{job_id}/top-candidates`: `p95 <= 1200ms`, `p99 <= 2500ms` for candidate pools up to 200.
- `POST /api/admin/reviews/{review_id}/finalize`: manual path `p95 <= 1500ms`; GPT path `p95 <= 4000ms`.
- Fallback-template rate should remain below 5% in steady-state environments with valid OpenAI credentials/quota.

Ranking snapshot retention is intentionally indefinite. Monitor growth with:

```sql
SELECT COUNT(*) AS snapshot_rows FROM ranking_snapshots;
SELECT page_count * page_size AS db_bytes
FROM pragma_page_count(), pragma_page_size();
```

Alert guidance:
- warn when snapshot row growth exceeds `+50k/week`.
- warn when database size growth exceeds `+1 GiB/week`.

## 🔁 CI/CD (GitHub Actions)

- `CI` runs on pushes to `main` and `prod`, plus pull requests targeting either branch. It syncs dependencies from `pyproject.toml` + `uv.lock`, compiles Python sources, runs the main test suite, contract gates, UI quality gates, Bandit, `pip-audit`, and verifies that every service Dockerfile builds successfully.
- `Secret Scan` runs Gitleaks on pushes to `main` and `prod`, plus pull requests targeting either branch.
- `CI-E2E` is manual-only and can be run from `main` or `prod`; it executes Docker-backed E2E plus optional live OpenAI tests.
- `CD - Prod Verification` runs after successful `CD` pushes on `prod` and boots the production Compose overlay with generated one-off credentials to smoke-test health checks, break-glass auth scopes, and Redis authentication.
- `CD` builds and pushes Docker images for each service to Azure Container Registry (ACR) on `prod` pushes and manual dispatch.
- No additional secrets are required; `GITHUB_TOKEN` is used for GHCR publishing.
- Image names follow `<acr-login-server>/<repo>-<service>:<tag>`.
- Required registry secrets: `ACR_LOGIN_SERVER`, `ACR_USERNAME`, `ACR_PASSWORD`.
- Configure repository required status checks to include:
  - `CI / Test Suite`
  - `CI / Contract Gates`
  - `CI / Docker Build Verification`
  - `Secret Scan / Gitleaks`

## 🔁 CI / CD (GitHub Actions)

A CI workflow is included at `.github/workflows/ci.yml`. It runs linting (Black, Flake8), tests, builds the Job Requirement Docker image, and can push to ACR when credentials are configured.

Production CD is implemented in `.github/workflows/cd-prod.yml` and deploys to Kubernetes using manifests in `k8s/production/`.

For MVP demos, the `orchestrator` Service is exposed as `LoadBalancer` in `k8s/production/workloads.yaml`.
After deployment, get the public endpoint with:

```bash
kubectl -n hirewise-prod get svc orchestrator
```

Use the `EXTERNAL-IP` value with:
- UI: `http://<EXTERNAL-IP>:8000/ui`
- API docs: `http://<EXTERNAL-IP>:8000/docs`

> Demo note: the current CI/CD Kubernetes path exposes the frontend over HTTP (LoadBalancer on port 8000) for MVP speed. HTTPS is not configured in this demo path yet because there is no ingress/controller + certificate setup in place.

Use `DEPLOYMENT_PREREQUISITES.md` for the required secrets, database/state-store setup, and bucket recommendations.

Required repository secrets for CI/CD (add via GitHub Settings → Secrets):
- `OPENAI_API_KEY` — your LLM API key
- `ACR_LOGIN_SERVER`, `ACR_USERNAME`, `ACR_PASSWORD` — to push images to Azure Container Registry
- `KUBE_CONFIG_B64` (preferred) or `KUBE_CONFIG` — Kubernetes cluster access config for deploy workflow
- `REDIS_URL`, `REDIS_PASSWORD`, `INTERNAL_SERVICE_AUTH_TOKEN` — runtime connectivity/auth secrets

The CI will create a `.env` file in the workspace using these secrets during the build job; **do not** check production secrets into the repository.

## 📈 Future Enhancements (Out of Scope for MVP)

- Vector store implementation (Pinecone/Weaviate)
- Production database (PostgreSQL)
- Kubernetes deployment
- Advanced LLM integration (OpenAI/Anthropic)
- Fine-tuned bias detection models
- Comprehensive audit logging and compliance reporting

## 👥 Project Team

- Andreas Tang
- Koh Min Kae
- Wong Li Ying Leonard
- Sim Ming Jie
- Toh Jia Hui

## 📝 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🤝 Contributing

We welcome contributions! Please see our [Contributing Guidelines](CONTRIBUTING.md) for details on how to get started.

## 📞 Support

For support, please open an issue on our GitHub repository or contact the project maintainers at support@hirewise-ai.example.com.
