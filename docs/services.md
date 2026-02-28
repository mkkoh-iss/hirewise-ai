# Service Inventory And Ownership

This document is the baseline service map for local/dev in the monorepo (`hirewise-ai`).

## Service Map

| Service | Repository | Responsibility | Port | Base URL (compose network) | Entrypoint | Health endpoint | Upstream callers | Downstream dependencies |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| orchestrator | hirewise-ai | API/UI gateway, workflow orchestration, trust gate, persistence | `8000` | `http://orchestrator:8000` | `services.orchestrator.app:app` | `GET /health` | Browser clients, API clients | job-requirement, resume-analysis, localization, skill-normalization, matching, fairness, explanation, escalation, constitution-api, sse, redis |
| orchestrator-worker | hirewise-ai | Async pipeline worker for queued screenings | n/a | n/a | `python -m services.orchestrator.worker` | n/a | RQ queue producer (orchestrator) | job-requirement, resume-analysis, localization, skill-normalization, matching, fairness, explanation, escalation, constitution-api, sse, redis |
| job-requirement | hirewise-ai | Job description extraction and structuring | `8001` | `http://job-requirement:8001` | `services.job_requirement.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| resume-analysis | hirewise-ai | Resume parsing and profile extraction | `8002` | `http://resume-analysis:8002` | `services.resume_analysis.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| matching | hirewise-ai | Candidate/job scoring and rationale signals | `8003` | `http://matching:8003` | `services.matching.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| fairness | hirewise-ai | Fairness rule checks and escalation flags | `8004` | `http://fairness:8004` | `services.fairness.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| explanation | hirewise-ai | Human-readable explanations from computed signals | `8005` | `http://explanation:8005` | `services.explanation.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| escalation | hirewise-ai | Escalation action recommendation | `8006` | `http://escalation:8006` | `services.escalation.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| localization | hirewise-ai | Language detection/translation support | `8007` | `http://localization:8007` | `services.localization.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| skill-normalization | hirewise-ai | Skill taxonomy normalization and alias handling | `8008` | `http://skill-normalization:8008` | `services.skill_normalization.app:app` | `GET /health` | orchestrator, orchestrator-worker | none |
| constitution-api | hirewise-ai | Read-only constitution authority and key distribution | `8101` | `http://constitution-api:8101` | `services.constitution_api.app:app` | `GET /health` | orchestrator, orchestrator-worker, sse | constitution artifact storage projection |
| sse | hirewise-ai | Signed recommendation generation, replay, claim/link checks | `8102` | `http://sse:8102` | `services.sse.app:app` | `GET /health` | orchestrator, orchestrator-worker | constitution-api data projection, key material |
| verifier | hirewise-ai | Independent constitution verification endpoint | `8103` | `http://verifier:8103` | `services.verifier.app:app` | `GET /health` | optional admin/ops verification callers | none |
| redis | hirewise-ai | Queue broker for RQ jobs | `6379` | `redis://redis:6379/0` | `redis-server` | `redis-cli ping` | orchestrator, orchestrator-worker | none |

## Source-Of-Truth Ownership

| Domain object | Source-of-truth owner | Canonical IDs | Lifecycle states |
| --- | --- | --- | --- |
| Candidate identity + resume artifacts | `orchestrator.db` (`candidates`, `resume_pool`, `applications`) | `candidate_id` | `created`, `updated`, `deleted/archived`, `resume_pool status (AVAILABLE/CONSUMED/RETURNED_TO_POOL)` |
| Job requirements | `orchestrator.db` (`jobs.structured_requirements_json`) | `job_id` (integer PK) | `created`, `updated`, `closed`, `archived` |
| Match/evaluation results | `orchestrator.db` (`screening_jobs`, `screening_reviews`, `recommendation_packages`, `final_decisions`) | `screening_id`, `review_id`, `package_id` | `queued/running/succeeded/failed`, review approval states, final decision state |
| Governance policy artifacts | `hirewise-ai` storage projection (`constitution_artifacts`) | `constitution version`, `constitution hash` | `draft external artifact`, `effective`, `superseded` |

## Boundary Checks

- Orchestrator to microservices is HTTP-only (`services/orchestrator/client.py` URLs).
- Non-orchestrator microservices do not import orchestrator modules.
- Microservices do not share orchestrator SQLite volume; only orchestrator/orchestrator-worker mount `orchestrator_data`.
- Constitution services use `CONSTITUTION_DB_PATH` within this monorepo runtime.
- Trusted UI state is gated by recommendation signature verification and constitution metadata binding before persistence.
- Policy versions that require signed decision summaries enforce `decision_summary` validation before recommendations can be marked `TRUSTED`.

## Scoring And Review Controls

- Matching service supports role-family scoring profiles with optional `MATCHING_ROLE_PROFILES_JSON` overrides.
- Matching scoring uses a deterministic mandatory-free eligibility criteria model (`capability_coverage`, `transferable_readiness`, `experience_alignment`, `impact_evidence`, `learnability_signal`, `collaboration_signal`) while preserving legacy skill components for compatibility traces.
- Escalation service consumes profile thresholds by default and applies conservative reject routing with no mandatory-gap hard blockers; decisions now include structured `reason_code` and `decision_path` traces.
- Fairness-to-escalation coupling defaults to `ESCALATION_FAIRNESS_MIN_RISK=MEDIUM`, so medium/high fairness risks route to manual review.
- Candidate auto-review uses role-family-aware thresholds (via scoring profiles) and emits deterministic suggestion traces (`decision_reason_codes`, `uplift_reason_codes`, `decision_path`) while preserving legacy compatibility fields.
- Orchestrator records reviewer requirement labels (`TRUE_BLOCKER`, `TRAINABLE_GAP`, `NOISE`) in `review_requirement_labels`.
- Weekly drift checks (`scripts/run_scoring_drift_checks.py` or `make scoring-drift-check`) can open/resolve `policy_guardrail_incidents` under scope `WEEKLY_DRIFT`; `--enforce` also persists enforced guardrail state and exits non-zero on breach for rollback automation.

## Known Gaps To Close Next

- Add per-service OpenAPI contract snapshots and provider/consumer contract tests.
- Add explicit auth requirements and error schema matrix per endpoint family.
- Add CI jobs that boot constitution-api/sse/verifier and execute their contract tests.
