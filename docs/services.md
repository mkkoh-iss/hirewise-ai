# Service Inventory And Ownership

This document is the baseline service map for local/dev in the monorepo (`hirewise-ai`).

## Service Map

| Service | Repository | Owner Group | Responsibility | Port | Base URL (compose network) | Entrypoint | Health endpoint | Upstream callers | Downstream dependencies |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| orchestrator | hirewise-ai | Platform Runtime | API/UI gateway, workflow orchestration, verifier-backed recommendation bridge, persistence | `8000` | `http://orchestrator:8000` | `services.orchestrator.app:app` | `GET /health` | Browser clients, API clients | job-requirement, resume-analysis, matching, fairness, explanation, escalation, sse, redis |
| orchestrator-worker | hirewise-ai | Platform Runtime | Async pipeline worker for queued screenings | n/a | n/a | `python -m services.orchestrator.worker` | n/a | RQ queue producer (orchestrator) | job-requirement, resume-analysis, matching, fairness, explanation, escalation, sse, redis |
| job-requirement | hirewise-ai | Screening Intelligence | GPT-5.4 job description extraction, review, and requirement structuring | `8001` | `http://job-requirement:8001` | `services.job_requirement.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| resume-analysis | hirewise-ai | Screening Intelligence | GPT-5.4 resume parsing, review, and candidate profile extraction | `8002` | `http://resume-analysis:8002` | `services.resume_analysis.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| matching | hirewise-ai | Screening Intelligence | GPT-5.4 merit scoring with structured evidence and review output | `8003` | `http://matching:8003` | `services.matching.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| fairness | hirewise-ai | Governance Risk | GPT-5.4 fairness risk review, penalty assignment, and escalation flags | `8004` | `http://fairness:8004` | `services.fairness.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| explanation | hirewise-ai | Screening Intelligence | GPT-5.4 human-readable explanation generation and review output | `8005` | `http://explanation:8005` | `services.explanation.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| escalation | hirewise-ai | Screening Intelligence | GPT-5.4 final routing recommendation with policy clamps | `8006` | `http://escalation:8006` | `services.escalation.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| sse | hirewise-ai | Governance Risk | GPT-5.4 deliberation council, timeline events, replay, claim/link checks | `8102` | `http://sse:8102` | `services.sse.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| redis | hirewise-ai | Platform Runtime | Queue broker for RQ jobs | `6379` | `redis://redis:6379/0` | `redis-server` | `redis-cli ping` | orchestrator, orchestrator-worker | none |

## Human Ownership Map

| Owner Group | Primary Scope | Responsibilities |
| --- | --- | --- |
| Platform Runtime | `services/orchestrator`, `shared`, `infra`, CI/workflows, top-level contributor docs | Runtime defaults, auth boundary wiring, dependency policy, service inventory, release hygiene |
| Screening Intelligence | `services/job_requirement`, `services/resume_analysis`, `services/matching`, `services/explanation`, `services/escalation` | Model prompts, scoring semantics, payload shaping, role/task behavior |
| Governance Risk | `services/fairness`, `services/sse`, audit paths, security backlog | Fairness controls, deliberation policy, auditability, security-sensitive review |
| Experience QA | `services/orchestrator/templates`, `services/orchestrator/static`, `docs/UI_*`, `tests/e2e` | UI contracts, telemetry schemas, accessibility, browser coverage |

## Source-Of-Truth Ownership

| Domain object | Source-of-truth owner | Canonical IDs | Lifecycle states |
| --- | --- | --- | --- |
| Candidate identity + resume artifacts | `orchestrator.db` (`candidates`, `resume_pool`, `applications`) | `candidate_id` | `created`, `updated`, `deleted/archived`, `resume_pool status (AVAILABLE/CONSUMED/RETURNED_TO_POOL)` |
| Job requirements | `orchestrator.db` (`jobs.structured_requirements_json`) | internal `job_id`, external `job_public_id` | `created`, `updated`, `closed`, `archived` |
| Match/evaluation results | `orchestrator.db` (`screening_jobs`, `screening_reviews`, `recommendation_packages`, `final_decisions`) | internal `screening_id` / `review_id`, external `screening_public_id` / `review_public_id`, `package_id` | `queued/running/succeeded/failed`, review approval states, final decision state |
| Verifier audit trail | `orchestrator.db` (`audit_events_chain`, `screening_timeline_events`) | `event_id`, `screening_id`, `seq` | `appended`, `replayed`, `audited` |

## Boundary Checks

- Orchestrator to microservices is HTTP-only (`services/orchestrator/client.py` URLs).
- Non-orchestrator microservices do not import orchestrator modules.
- Microservices do not share orchestrator SQLite volume; only orchestrator/orchestrator-worker mount `orchestrator_data`.
- Evaluation and review decisions are unsigned; verifier audit records and timeline events are the audit surface.
- GPT-calling services enforce one shared runtime contract: exact model `gpt-5.4-2026-03-05`, reasoning effort `xhigh`, strict mode enabled in compose/env.
- `/run` endpoints on internal services require `X-Internal-Service-Token`.
- SSE helper endpoints (`/sse/replay`, `/sse/verify-claims`, `/sse/validate-links`) are internal-only surfaces.
- Account-session auth is the primary user auth model; break-glass API key and basic-auth fallbacks are restricted to admin/internal surfaces and tracked in `docs/deprecation_ledger.md` as transitional aliases and controls.

## Scoring And Review Controls

- Matching owns `merit_score`.
- Fairness applies `fairness_penalty_points` and may hard-gate to `ESCALATE` when risk is `HIGH` or `CRITICAL`.
- Escalation consumes the adjusted score plus deliberation recommendation and clamps the final action to `ACCEPT`, `REJECT`, or `ESCALATE`.
- Orchestrator records reviewer requirement labels (`TRUE_BLOCKER`, `TRAINABLE_GAP`, `NOISE`) in `review_requirement_labels`.
- Weekly drift checks (`scripts/run_scoring_drift_checks.py` or `make scoring-drift-check`) can open/resolve policy incidents (`WEEKLY_DRIFT` scope).

## Known Gaps To Close Next

- Add per-service OpenAPI contract snapshots and provider/consumer contract tests.
- Add explicit auth requirements and error schema matrix per endpoint family.
- Add CI jobs that boot SSE and execute its contract tests.
- Remove compatibility-only `requirements*.txt` exports once pip-only consumers and legacy deployment paths are retired.
