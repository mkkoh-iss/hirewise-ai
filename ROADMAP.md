# HireWise-AI Product Roadmap (API + UI Parity)

Last updated: 2026-02-16

## Status Legend

- `Planned`: scoped and approved, not started.
- `In Progress`: actively being implemented.
- `Blocked`: cannot proceed due to unresolved dependency or decision.
- `Done`: shipped with API and UI parity checks passed.

## Scope Rule (Non-Negotiable)

- Every roadmap item in this document applies to API and UI equally.
- No feature is complete unless both API and UI paths support the same capability and constraints.
- Release gate: if parity is missing for either surface, feature status remains `Blocked`.
- Backward compatibility for current endpoints and current UI routes is required until migration completion is explicitly approved.

## Boundaries, Trust, and Success Criteria

### Inputs

- Candidate credentials and profile data.
- Administrator credentials and delegation actions.
- Job postings, application submissions, screening/triage actions.
- Resume uploads and auto-review decisions.
- Filtering, sorting, and pagination query parameters.

### Outputs

- Auth/session state.
- Application records and assignment records.
- Ranking results and top-candidate selections.
- Final human decisions with rationale.
- Candidate-facing application status views.
- Immutable audit trails.

### Trust Levels

- Untrusted: all client-side input (candidate/admin payloads, query params, comments).
- Semi-trusted: model-generated recommendations and summaries (must still be validated).
- Trusted with validation: service config, database data, internal role claims.

### Failure Modes to Design For

- Invalid or oversized input.
- Duplicate applications for the same job.
- Assignment and ranking race conditions.
- Partial failures and timeouts in GPT-4o calls.
- Stale pagination state and deep-offset stress.
- Resource pressure during bulk operations.
- Inconsistent state across multi-step workflows.

### Success Criteria

- Consistent role-based behavior across API and UI.
- Deterministic enforcement of one-apply-per-job.
- Explicit recovery path for rejected auto-review suggestions.
- Auditable final decision workflow with mandatory human rationale.
- Measurable list/ranking performance with p95 and p99 tracking.

## Phased Milestone Table

| Task ID | Requirement | API Tasks | UI Tasks | Data/Schema Tasks | Acceptance Criteria | Phase | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R0 | Parity Gate Policy | Define endpoint-level parity checklist and release gate checks. | Define screen/action-level parity checklist and release gate checks. | None required. | Any missing parity blocks release. | 1 (Foundation) | Done |
| R1 | Separate admin and candidate experiences | Add role-aware route guards/claims to all relevant endpoints. | Split current single orchestrator interface into admin and candidate portals. | Add role mapping model (`ADMIN`, `CANDIDATE`). | Cross-role access is denied unless authorized. | 1 (Foundation) | Done |
| R2 | Login system for admins and candidates | Add register/login/refresh/logout/me; secure password and session handling. | Add role-appropriate login flows and session-expiry UX. | Add `users`, `sessions` (or equivalent token store), reset metadata. | Unauthorized access blocked on both portals and APIs. | 1 (Foundation) | Done |
| R3 | Candidate jobs page and one-apply-per-job | Add open-job listing and apply endpoint with unique `(candidate_id, job_id)` enforcement. | Add candidate jobs listing and apply action with duplicate-apply error handling. | Add `applications` with unique index `(candidate_id, job_id)`. | A second apply to same job is rejected deterministically. | 2 (Candidate Workflows) | Done |
| R4 | Resume drop and auto-eligibility across all open jobs | Add auto-review run endpoint and all-or-nothing accept/reject decision endpoint. | Add auto-review result page with only `Accept all` or `Reject all`. | Add `resume_pool`, `auto_match_runs`, `auto_match_suggestions`, decision states. | No per-job choice in this mode; reject returns resume to pool. | 2 (Candidate Workflows) | Done |
| R5 | Admin triage/delegation to other admins | Add assign/reassign endpoints for review ownership and delegation audit events. | Add assignment controls in admin queue and assignment visibility/status history. | Add `review_assignments` and immutable delegation logs. | Delegation is role-restricted and fully traceable. | 3 (Admin Operations) | Done |
| R6 | Candidate single-page application status with filtering | Add candidate-owned listing endpoint with filters for status/date/job/mode. | Add single status page with filtering, sorting, and pagination controls. | Add indexes for candidate ownership and status filter keys. | Candidates can view only their own applications with clear filters. | 2 (Candidate Workflows) | Done |
| R7 | Admin select single or multiple candidates for one job | Add bulk screening/review creation for one job plus many candidates with idempotency. | Add multi-select candidates within a job context and batch action UX. | Add batch action audit records and dedupe identifiers. | Bulk behavior matches single-select behavior and remains idempotent. | 3 (Admin Operations) | Done |
| R8 | Admin select single or multiple jobs for one candidate | Add reciprocal bulk action for one candidate plus many jobs with idempotency. | Add multi-select jobs within a candidate context and batch action UX. | Reuse/shared batch model with conflict-safe writes. | Candidate-to-many-job submission works without duplicates. | 3 (Admin Operations) | Done |
| R9 | Admin top 3-5 candidates per job (composite ranking) | Add ranking endpoint with server-enforced `limit` in `3..5` and deterministic scoring. | Add top-candidates panel with `3`, `4`, `5` selector and scoring transparency. | Add ranking snapshots/cache metadata for reproducibility. | Same inputs produce same ranking and limit rules are enforced. | 4 (Decision Intelligence) | Done |
| R10 | Mandatory admin reason before final sign-off + concise summary | Add finalize endpoint requiring non-empty reason and agent-summary payload. | Add mandatory reason field in final decision modal and summary preview. | Add `final_decisions` with reason, signer, summary, provenance, timestamps. | No final sign-off without comment; summary is persisted and auditable. | 3 (Admin Operations) | Done |
| R11 | Utilize GPT-4o where needed (for example summarization) | Add GPT-4o integration points with timeout/retry/fallback and observability hooks. | Label AI-generated summaries and show fallback text on failures. | Persist model metadata (model, latency, error code, run id). | GPT-4o path is optional, safe under failure, and observable. | 4 (Decision Intelligence) | Done |
## Task Cards (Decision-Complete)

### R0 - Parity Gate Policy

- Objective: make API/UI feature parity a hard release requirement.
- API work: parity checklist per endpoint including auth, payload contract, validation, and error semantics.
- UI work: parity checklist per user-facing workflow including success path, empty states, and error states.
- Data/model work: none.
- Failure modes and safeguards: block release when either surface lacks feature equivalence.
- Acceptance criteria: parity checklist is versioned, enforced in release checklist, and referenced by every feature task.
- Security/performance note: parity checks must include authorization and rate-limit behavior parity.

### R1 - Separate Administrator and Candidate Experiences

- Objective: split workflows by role while keeping common primitives reusable.
- API work: enforce role claims on all protected endpoints; define `/api/admin/*` and `/api/candidate/*` migration path.
- UI work: separate admin and candidate entry points, route guards, and navigation.
- Data/model work: role identity mapping and ownership context.
- Failure modes and safeguards: deny role-confused access with explicit 403 errors and audit logs.
- Acceptance criteria: admin-only and candidate-only capabilities are inaccessible across roles unless explicitly allowed.
- Security/performance note: default-deny authorization policy at route boundary.

### R2 - Login System for Administrators and Candidates

- Objective: replace basic/static auth with account-based authentication.
- API work: add register/login/refresh/logout/me; hash passwords; revoke sessions/tokens; throttle brute-force attempts.
- UI work: login/logout flows for both roles, token/session expiry handling, access denied pages.
- Data/model work: `users`, `sessions` or refresh-token store, reset/rotation metadata.
- Failure modes and safeguards: protect against credential stuffing, replay, and stale token reuse.
- Acceptance criteria: unauthenticated requests are rejected and authenticated role-bound requests succeed.
- Security/performance note: no secret leakage in logs and constant-time secret comparisons where required.

### R3 - Candidate Jobs Page With One-Apply-Per-Job Rule

- Objective: allow candidates to intentionally apply to specific jobs, once per job.
- API work: `GET` open jobs and `POST` application with uniqueness constraints at service and DB levels.
- UI work: candidate jobs list and per-job apply action with duplicate-application messaging.
- Data/model work: `applications` table with unique `(candidate_id, job_id)` index.
- Failure modes and safeguards: race-safe duplicate checks must fail consistently.
- Acceptance criteria: repeated apply on same job is rejected; applying to many different jobs is allowed.
- Security/performance note: candidate can only apply as self; list/apply endpoints paginated and rate-limited.

### R4 - Resume Drop + Auto-Eligibility Across All Open Positions

- Objective: allow candidates to submit a resume for system-led matching across all open jobs.
- API work: create auto-review run endpoint and decision endpoint supporting only all-or-nothing acceptance.
- UI work: auto-review summary page with only two decisions: accept all suggestions or reject all suggestions.
- Data/model work: `resume_pool`, `auto_match_runs`, `auto_match_suggestions`; decision states include `ACCEPTED_ALL`, `REJECTED_ALL`, `RETURNED_TO_POOL`.
- Failure modes and safeguards: no per-job override in this flow; rejected set returns candidate resume to pool.
- Acceptance criteria: per-job selection is impossible in auto-review mode; rejection returns to reusable pool.
- Security/performance note: enforce ownership checks and bounded matching execution for large open-job sets.

### R5 - Admin Triage and Decision Delegation

- Objective: enable admins to assign and reassign review ownership.
- API work: single and bulk assignment/reassignment endpoints with immutable event logs.
- UI work: assignment controls with assignee status, history, and clear ownership indicators.
- Data/model work: `review_assignments` plus append-only delegation audit events.
- Failure modes and safeguards: prevent unauthorized delegation and conflicting concurrent assignments.
- Acceptance criteria: each delegation has actor, target, timestamp, and reason/note captured.
- Security/performance note: confused-deputy prevention through server-side role validation.

### R6 - Candidate Application Status Page With Filtering

- Objective: provide one candidate page for all application statuses.
- API work: candidate-owned status endpoint with filters for status/date/job/application mode and paginated response.
- UI work: a single status page with clear filters, sorting, and pagination controls.
- Data/model work: index filter fields and candidate ownership keys.
- Failure modes and safeguards: prevent data leakage across candidates; resilient handling of stale cursors.
- Acceptance criteria: candidate can view and filter all own applications from one page only.
- Security/performance note: enforce ownership predicates in every query path.

### R7 - Admin Multi-Candidate Selection for a Single Job

- Objective: let admins screen many candidates against one selected job efficiently.
- API work: bulk endpoint for one `job_id` and multiple `candidate_id` values with idempotency semantics.
- UI work: multi-select candidate controls within a job detail/context page.
- Data/model work: batch request records, dedupe keys, and operation audit entries.
- Failure modes and safeguards: avoid partial corruption; return per-item failure details where needed.
- Acceptance criteria: single and bulk operations are behaviorally consistent and idempotent.
- Security/performance note: chunk large batches and bound memory/cpu usage.

### R8 - Admin Multi-Job Selection for a Single Candidate

- Objective: let admins screen one candidate against many selected jobs efficiently.
- API work: reciprocal bulk endpoint for one `candidate_id` and multiple `job_id` values with idempotency.
- UI work: multi-select jobs controls within candidate context.
- Data/model work: shared batching model and conflict-safe writes.
- Failure modes and safeguards: dedupe duplicate inputs and prevent duplicate records.
- Acceptance criteria: one candidate can be submitted to multiple jobs in one action without duplication.
- Security/performance note: enforce ownership/visibility rules on all jobs included in batch.

### R9 - Admin Top 3-5 Candidate Selection (Composite Ranking)

- Objective: support deterministic top candidate lists per job.
- API work: ranking endpoint with `limit` constrained to `3`, `4`, or `5`; composite scoring uses match score + fairness risk + confidence/reviewability.
- UI work: top-candidates panel and `3/4/5` selector with scoring explanation fields.
- Data/model work: ranking snapshots and optional cache metadata for reproducibility and audit.
- Failure modes and safeguards: deterministic tie-breakers and bounded query complexity.
- Acceptance criteria: same inputs yield same output order; invalid limits are rejected.
- Security/performance note: protect sensitive scoring details by role and avoid unbounded ranking scans.

### R10 - Mandatory Admin Reason Before Final Human Sign-Off

- Objective: enforce accountable final human decisions.
- API work: finalize endpoint requiring non-empty admin reason plus concise summary derived from agent analyses.
- UI work: final-signoff modal with required reason input and summary preview before submission.
- Data/model work: `final_decisions` storing reason, summary, signer, timestamp, and provenance.
- Failure modes and safeguards: reject empty reason and duplicate finalization attempts.
- Acceptance criteria: final decision cannot be completed without reason; audit record is complete.
- Security/performance note: redact sensitive text in logs; enforce finalization permissions strictly.

### R11 - GPT-4o Utilization for Summarization and Decision Support

- Objective: use GPT-4o where it improves summary quality and operational clarity.
- API work: integrate GPT-4o for summary/reason generation with timeouts, retries, and fallback templates.
- UI work: clearly label AI-generated content and fallback states.
- Data/model work: capture model metadata (model, latency, error code, run id) without storing secrets.
- Failure modes and safeguards: fail safely when model is unavailable and preserve manual workflow continuity.
- Acceptance criteria: GPT-4o path is observable, optional, and does not block critical actions.
- Security/performance note: sanitize prompts/outputs for PII exposure and cap request sizes.

## Planned Public API and Interface Additions

### Authentication

- `POST /api/auth/register`
- `POST /api/auth/login`
- `POST /api/auth/refresh`
- `POST /api/auth/logout`
- `GET /api/auth/me`

### Candidate Routes

- `GET /api/candidate/jobs`
- `POST /api/candidate/applications`
- `GET /api/candidate/applications`
- `POST /api/candidate/auto-review`
- `POST /api/candidate/auto-review/{run_id}/decision`

### Administrator Routes

- `POST /api/admin/reviews/{id}/assign`
- `POST /api/admin/reviews/assign-bulk`
- `POST /api/admin/jobs/{id}/screenings/batch`
- `POST /api/admin/candidates/{id}/screenings/batch`
- `GET /api/admin/jobs/{id}/top-candidates`
- `POST /api/admin/reviews/{id}/finalize`

### Shared Type Additions

- `UserRole`
- `ApplicationMode`
- `ApplicationStatus`
- `DelegationEvent`
- `RankingFactors`
- `FinalDecisionRecord`

### Compatibility Rule

- Existing endpoints remain available during migration.
- Deprecation notices must be documented before removal and include replacement paths.

## Roadmap-Level Security Checklist

- Validate role-bound identifiers against authenticated principal ownership.
- Enforce one-apply-per-job at both DB and service layers.
- Use parameterized queries and strict schema validation for all new endpoints.
- Prevent assignment/delegation confused-deputy behavior with server-side authorization.
- Store passwords using vetted hashing and rotate/revoke sessions on auth events.
- Redact PII from logs and AI prompts unless explicitly required.
- Record immutable audit events for delegation, ranking generation, and final sign-off.
- Add timeout/retry/circuit behavior for GPT-4o integrations and fail closed on sensitive actions.

## Performance Notes and Targets

- Application status and admin queue filters must be indexed and paginated.
- Batch operations must be idempotent and avoid N+1 query behavior.
- Ranking endpoint target complexity: `O(n log n)` per job candidate pool.
- GPT-4o summarization should be async-capable and non-blocking for list pages.
- Bulk candidate/job selections must use chunked processing with bounded memory.
- Monitoring targets include `p95` and `p99` latency for list and ranking endpoints.
- Monitoring targets include queue depth and batch processing throughput.
- Monitoring targets include GPT-4o latency and failure-rate metrics.

## Test Matrix (Implementation Gate)

| Task ID | Unit | Integration | Abuse/Negative | Concurrency | Performance Sanity |
| --- | --- | --- | --- | --- | --- |
| R0 | Parity checklist validators | Release checklist integration | Missing parity should block release | N/A | N/A |
| R1 | Role guard logic | Admin/candidate route segregation | Cross-role access attempts | Concurrent role updates | Route-guard overhead remains bounded |
| R2 | Token/session lifecycle | End-to-end auth flows | Auth bypass, brute-force, stale token reuse | Parallel login/logout/revoke | Login endpoint remains rate-limited |
| R3 | Duplicate apply validation | Apply workflow end-to-end | Duplicate and malformed apply payloads | Simultaneous duplicate apply attempts | Job listing/apply remains paginated |
| R4 | Decision-state transitions | Auto-review run plus accept/reject | Invalid decision types, oversized resume | Parallel decision submits for same run | Matching remains bounded on large open-job sets |
| R5 | Assignment state transitions | Delegation and reassignment flow | Unauthorized assignment attempts | Parallel reassignment contention | Queue listing stays performant |
| R6 | Filter parsing and ownership checks | Candidate status page API/UI | Cross-candidate data access attempts | Parallel filter requests with cursor updates | Filter queries remain indexed |
| R7 | Batch payload/idempotency validation | One-job-to-many-candidates flow | Invalid candidate IDs and duplicates | Parallel batch submission with same key | Batch processing avoids N+1 |
| R8 | Reciprocal batch validation | One-candidate-to-many-jobs flow | Invalid job IDs and duplicates | Parallel reciprocal batch submission | Batch throughput remains bounded |
| R9 | Composite ranking calculation | Top-3/4/5 retrieval flow | Invalid limit and unauthorized access | Parallel ranking requests for same job | Ranking avoids quadratic behavior |
| R10 | Finalize preconditions | Final sign-off end-to-end | Empty reason, unauthorized finalize | Parallel finalize attempts | Finalize path latency remains bounded |
| R11 | GPT fallback selection logic | Summarization integration flow | Prompt injection strings, timeout failures | Parallel GPT calls under retry policy | AI path latency and error budget tracked |

## Rollout and Risk Mitigation

### Milestone 1 (Foundation) Rollout

- R0 must be completed first to enforce parity gates for all following work.
- R1 and R2 should ship behind feature flags per role/route group.
- Fallback: keep current authentication path available until role-based auth proves stable.

#### Milestone 1 Iteration Notes (2026-02-15)

- Added parity gate implementation for Milestone 1 with automated route checklist validation and an admin-facing parity endpoint.
- Added role mapping model (`ADMIN`, `CANDIDATE`) and role-guarded route groups (`/api/admin/*`, `/api/candidate/*`) while preserving backward-compatible legacy endpoints.
- Added account auth API (`/api/auth/register`, `/api/auth/login`, `/api/auth/refresh`, `/api/auth/logout`, `/api/auth/me`) with PBKDF2 password hashing, session rotation/revocation, login lockout, and token hashing at rest.
- Added split UI entry points (`/ui/admin`, `/ui/candidate`) and account login/logout UI (`/ui/login`, `/ui/logout`) with CSRF validation and secure cookie handling.
- Added middleware-enforced UI role guards so candidate principals cannot call admin UI routes directly.
- Milestone 1 implementation status: R0, R1, and R2 are functionally complete with parity and regression tests.

### Milestone 2 (Candidate Workflows) Rollout

- Ship R3 before R4 so explicit job-application path exists as fallback.
- Ship R6 with strict ownership checks and pagination defaults.
- Fallback: if auto-review service degrades, keep manual apply (R3) available.

#### Milestone 2 Iteration Notes (2026-02-15)

- Added candidate routes for jobs, applications, and auto-review (`GET /api/candidate/jobs`, `POST /api/candidate/applications`, `GET /api/candidate/applications`, `POST /api/candidate/auto-review`, and `POST /api/candidate/auto-review/{run_id}/decision`).
- Added database models and indexes for `applications`, `resume_pool`, `auto_match_runs`, and `auto_match_suggestions`, including unique one-apply-per-job enforcement.
- Added candidate portal workflows for manual apply, auto-review all-or-nothing decisioning, and single-page application status filtering with pagination.
- Added Milestone 2 parity gate (`GET /api/admin/parity/milestone-2`) plus regression tests for ownership checks, duplicate apply rejection, and auto-review decision-state transitions.
- Milestone 2 implementation status: R3, R4, and R6 are functionally complete with parity and regression coverage.

### Milestone 3 (Admin Operations) Rollout

- Ship R5 before R7/R8 to establish assignment ownership and audit foundation.
- Ship R10 with mandatory reason after delegation model stabilizes.
- Fallback: degrade bulk actions to single-action mode if conflict/error thresholds spike.

#### Milestone 3 Iteration Notes (2026-02-15)

- Added review assignment + delegation APIs (`POST /api/admin/reviews/{id}/assign`, `POST /api/admin/reviews/assign-bulk`) and immutable assignment event logs.
- Added reciprocal batch screening APIs for admin workflows (`POST /api/admin/jobs/{id}/screenings/batch`, `POST /api/admin/candidates/{id}/screenings/batch`) with idempotency-prefix support.
- Added mandatory finalize endpoint (`POST /api/admin/reviews/{id}/finalize`) enforcing non-empty reason and persisting final decision artifacts.
- Added data models for `review_assignments`, `review_assignment_events`, and `final_decisions`, plus cleanup handling on screening purge paths.
- Added admin UI controls for assignment/reassignment, candidate-to-many-jobs batch submission, and finalize-with-reason flow.
- Added Milestone 3 parity gate (`GET /api/admin/parity/milestone-3`) and regression tests for assignment security, batch semantics, and finalization preconditions.
- Added admin final-decision reporting endpoint (`GET /api/admin/final-decisions`) with filter/sort/pagination support for audit-friendly retrieval.
- Added optimistic concurrency tokens for reassignment updates (`expected_assignment_updated_at`) to prevent stale overwrite races.
- Milestone 3 implementation status: R5, R7, R8, and R10 are functionally complete with parity and regression coverage.

### Milestone 4 (Decision Intelligence) Rollout

- Ship R9 deterministic ranking with audit snapshots before enabling broad use.
- Ship R11 in shadow mode first to validate summary quality and latency.
- Fallback: revert to deterministic non-LLM summary templates when GPT-4o fails.

#### Milestone 4 Iteration Notes (2026-02-16)

- Added deterministic admin ranking endpoint (`GET /api/admin/jobs/{job_id}/top-candidates`) with strict `limit` validation (`3`, `4`, `5`) and stable tie-breakers.
- Added composite score calculation with explicit factors (match score, fairness risk, confidence) and bounded normalization for robust ranking behavior.
- Added ranking snapshot persistence (`ranking_snapshots`) keyed by input hash and algorithm version, plus watermark-based early cache short-circuiting to avoid repeated JSON factor extraction.
- Added admin UI ranking workflow (`POST /ui/top-candidates`) with job selector, `3/4/5` selector, and factor-level transparency.
- Added GPT-4o final-summary generation path for review finalization with timeout/fallback behavior, decision-support metadata capture, and persisted model metadata (`model`, `latency_ms`, `error_code`, `run_id`) in final decision provenance.
- Added stronger GPT prompt redaction for summary generation (email, phone, bearer/token-style secrets) with candidate identifier hashing to reduce prompt-side PII exposure.
- Added UI labeling for GPT-generated versus fallback summaries in finalize flow messaging and summary field guidance.
- Added Milestone 4 parity gate (`GET /api/admin/parity/milestone-4`) and regression tests for authz, invalid-limit abuse handling, dedupe behavior, snapshot watermark cache semantics, GPT summary metadata, and lightweight large-pool ranking performance sanity.
- Release hardening follow-up: cache correctness now includes a ranking config fingerprint (`weights + algorithm + fairness cap`) in snapshot lookup keys to prevent stale watermark-hit reuse when ranking config changes.
- Release hardening follow-up: final summary output sanitization now redacts sensitive tokens/PII before persistence, with automatic fallback and `OPENAI_OUTPUT_REDACTED` metadata when post-redaction output is empty.
- Release hardening follow-up: latency metrics now include Milestone 4 endpoint series (`GET /api/admin/jobs/{job_id}/top-candidates`, `POST /api/admin/reviews/{review_id}/finalize`) with mode breakdown.
- Milestone 4 implementation status: R9 and R11 are functionally complete with parity and regression coverage.

## Definition of Done (Per Milestone)

- API endpoints implemented and documented.
- UI workflows implemented for corresponding role and capability.
- Parity checklist passed for all included tasks.
- Security and negative-path tests are passing.
- Audit fields are populated and queryable.
- Backward compatibility and rollback notes are documented.

## Notes for Implementation Handoff

- Convert each `R*` item into tracked engineering issues with owners and timeline.
- Keep this roadmap updated as statuses change and dependencies are resolved.
