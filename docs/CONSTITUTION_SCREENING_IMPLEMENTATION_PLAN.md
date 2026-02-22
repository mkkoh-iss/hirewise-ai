# Constitution-Driven Screening Plan (Standalone + Read-Only Integration)

## 1) Quick understanding
You want a robust candidate-screening algorithm that is treated as a strict Constitution: standalone from the existing app, immutable from the orchestrator side, and mandatory for all screening decisions. You also want deeper adversarial reasoning across all existing agents (not passive acceptance), explicit handling of transferable skills, consensus-based outcomes, detailed decision narratives, dual-admin human approval before final closure, and UI updates so candidates/admins each see only what they should.

## 2) System boundaries before coding

### Inputs
- Candidate-provided data: resume files/text, profile metadata (untrusted).
- Recruiter/admin-provided data: job description, mandatory/preferred skills, review notes (trusted by identity, but still validated).
- Agent outputs from microservices (semi-trusted; must be schema-validated and challengeable).
- Constitution artifacts (trusted only when signature + hash + version validation passes).

### Outputs
- Per-candidate screening recommendation (`ACCEPT`, `REJECT`, `ESCALATE`) with rationale.
- Deliberation transcript showing challenge/rebuttal across agents.
- Consensus artifact with weighted merits, demerits, transferable-skill impact.
- Human-review artifacts (assignment, approval steps, final closure event).
- Candidate-visible application statuses and admin-visible job applicant views.

### Trust levels
- Untrusted: all external request payloads, uploaded files, free text from resumes/JDs.
- Conditionally trusted: outputs of downstream agents (must be validated against schemas).
- Highly trusted: signed Constitution bundles loaded read-only.
- Trusted identities: authenticated admin and candidate accounts.

## 3) Failure modes and guardrails

### Failure modes
- Invalid or adversarial resume/job text causing malformed scoring.
- Partial downstream service failures (timeouts, malformed payloads, retries exhausted).
- Conflicting agent conclusions with no clear winner.
- Race conditions on approvals (two admins approving concurrently).
- Data inconsistency (job closed while approvals still pending).
- Unauthorized visibility (candidate sees other applicants).
- Resource exhaustion during large applicant pools or deep deliberation rounds.

### Guardrails
- Strict input schema validation and bounded text sizes.
- Timeouts + bounded retries + idempotency keys on all cross-service calls.
- Deterministic fallback scoring path when LLM/debate step fails.
- Optimistic concurrency tokens for approval transitions.
- Transactional state changes for `approval -> close job -> notify/update statuses`.
- Explicit ownership filters for candidate views (`candidate_id` scoped only).
- Pagination + ranking snapshots + queue-backed processing for scale.

## 4) Success criteria

### Functional
- Every screening decision references a Constitution version and hash.
- Agents perform explicit challenge/rebuttal before consensus.
- Transferable skills materially affect scoring and rationale (with traceable evidence).
- Final recommendation includes detailed merits/demerits + impact statement.
- Two distinct admin approvals required before job closure.
- Candidate sees own applications and per-job applicant count only.
- Admin sees all candidates per job.

### Reliability and safety
- No write path from orchestrator into Constitution artifacts.
- Deterministic behavior under retry/idempotency.
- No cross-candidate data leakage in API/UI.
- Audit trail complete for deliberation + approvals + closure events.

## 5) Step-by-step plan

### 1. Create a standalone Constitution codebase and immutable artifact pipeline
1. Create a new repository (recommended) named `hirewise-constitution`.
2. Define a machine-readable Constitution spec (YAML/JSON) with:
   - Principles, disallowed criteria, required evidence policy.
   - Agent roles and debate protocol.
   - Scoring/weighting model, including transferable-skill rules.
   - Consensus and tie-break policy.
   - Human-approval policy requiring two unique admins.
3. Add JSON Schema and static validator for Constitution bundles.
4. Version each Constitution bundle (`version`, `created_at`, `author`, `hash`).
5. Sign artifacts (for example Ed25519) and publish signed bundles.
6. Expose read-only API endpoints from Constitution service:
   - `GET /constitution/current`
   - `GET /constitution/{version}`
   - `GET /constitution/{version}/hash`
7. Enforce no write endpoints in production mode.
8. Integrate orchestrator as read-only consumer via internal token and hash check.

### 2. Add a Constitution execution contract in shared schemas
1. Extend shared models with:
   - `constitution_version`
   - `constitution_hash`
   - `deliberation_session_id`
   - `consensus_metadata`
2. Add strict schema for:
   - Agent claim
   - Agent challenge
   - Rebuttal
   - Consensus vote and confidence
3. Make response assembly fail-fast if Constitution metadata is missing or invalid.

### 3. Implement adversarial multi-agent deliberation protocol
1. Replace pure linear handoff with structured rounds:
   - Round 1: independent agent claims.
   - Round 2: targeted challenges (each agent must challenge at least one other output when weak evidence is detected).
   - Round 3: rebuttals with citation to candidate/job evidence.
   - Round 4: consensus proposal by synthesis node.
2. Add challenge requirements:
   - Mandatory-skill evidence gaps.
   - Fairness/ambiguity flags.
   - Overconfidence penalties when rationale lacks citations.
3. Add conflict-resolution policy:
   - If unresolved conflicts remain, force `ESCALATE`.
4. Persist full deliberation trace for audit and UI display.

### 4. Model transferable skills as first-class signals
1. Create transferable-skill ontology:
   - Source domain signals (for example coaching, customer support, teaching).
   - Target competencies (for example public speaking, stakeholder management, conflict resolution).
   - Confidence mapping + evidence requirements.
2. Add extraction in resume-analysis path:
   - Detect activity/experience contexts.
   - Map to competencies with confidence and supporting text spans.
3. Add normalization and scoring hooks:
   - Explicit transferable score component (bounded weight).
   - Never allow transferable score to override hard mandatory disqualifiers unless Constitution permits and records exception rationale.
4. Require explanation output to show:
   - Which transferable skills were credited.
   - Why they are relevant to this job.
   - Confidence and uncertainty.

### 5. Implement consensus and ranking logic based on merits and demerits
1. Add a consensus engine that combines:
   - Match quality.
   - Fairness risk.
   - Transferable-skill contribution.
   - Confidence calibration.
2. Produce per-candidate merit/demerit matrix.
3. Generate comparative rationale when multiple candidates are considered:
   - Why Candidate A over Candidate B.
   - Trade-offs and expected role impact.
4. Add deterministic tie-breakers (or forced escalation).
5. Keep final machine decision as recommendation, not authoritative hire.

### 6. Add two-step human approval and closure workflow
1. Introduce approval states:
   - `PENDING_APPROVAL_1`
   - `PENDING_APPROVAL_2`
   - `APPROVED_FINAL`
   - `REJECTED_FINAL`
2. Require two unique admin user IDs for approval.
3. Block same-admin double-approval.
4. On second approval, atomically:
   - Finalize selected candidate(s).
   - Close job posting.
   - Update candidate application statuses.
   - Emit notification events to portal.
5. Keep full audit trail of who approved what and when.

### 7. UI and API updates for candidate/admin separation and visibility rules
1. Candidate pages:
   - Keep dedicated Jobs page for applying.
   - Keep dedicated My Applications page.
   - Show applicant count for each job.
   - Never show other candidates’ identities or applications.
2. Admin pages:
   - Add per-job applicant table (all candidates who applied to that job).
   - Add dual-approval panel with approval progression.
   - Show Constitution version/hash used for each decision.
3. Decision details:
   - Render merits, demerits, transferable-skill impact, and consensus reasoning clearly.

### 8. Identity model updates for reliable candidate scoping and multi-admin demos
1. Keep deterministic candidate identity mapping (`candidate_id` tied to account identity).
2. Add startup/bootstrap utility to ensure 2-3 admin accounts exist in demo/local mode.
3. Add authorization tests to verify:
   - Candidate cannot query other candidates’ data.
   - Admin can query applicants by job.
   - Approval endpoints restricted to admins.

### 9. Storage, observability, and audit hardening
1. Add tables (or equivalent event store entities):
   - `constitution_versions`
   - `deliberation_sessions`
   - `deliberation_turns`
   - `decision_consensus`
   - `decision_approvals`
   - `job_closure_events`
2. Add immutable audit records for key transitions.
3. Emit metrics:
   - Deliberation latency by round.
   - Escalation rate.
   - Approval lead time.
   - Applicant visibility authz denials.

### 10. Rollout strategy
1. Feature flags:
   - `CONSTITUTION_ENFORCED=true/false`
   - `DELIBERATION_PROTOCOL_ENABLED=true/false`
   - `DUAL_APPROVAL_REQUIRED=true/false`
2. Shadow mode first:
   - Run Constitution decisions in parallel with current path.
   - Compare outputs and disagreement rates.
3. Gradual cutover by job cohorts.
4. Backout plan:
   - Revert to current deterministic pipeline while preserving audit logs.

## 6) Suggested implementation map in this repository

### New components
- Add new service module:
  - `services/constitution/` (or remote service client if truly separate repo)
- Add orchestrator integration:
  - `services/orchestrator/client.py` (new Constitution endpoint)
  - `services/orchestrator/agentic.py` and/or `services/orchestrator/langgraph_engine.py` (debate rounds)
- Add schema updates:
  - `shared/schemas.py`
- Add DB migrations:
  - `services/orchestrator/db.py`

### UI/API components to extend
- Candidate routes and payloads:
  - `services/orchestrator/app.py` (`/api/candidate/jobs`, `/api/candidate/applications`)
  - `services/orchestrator/templates/candidate.html`
- Admin routes/pages:
  - `services/orchestrator/app.py` (new `/api/admin/jobs/{job_id}/applications`, approval endpoints)
  - `services/orchestrator/templates/index.html` (dual approval UI)
  - `services/orchestrator/templates/admin_jobs.html` (applicant visibility per job)

## 7) Security checklist

### Protected by this design
- Read-only Constitution consumption with signature/hash validation.
- Strong role-based access separation for candidate vs admin data.
- Dual-approval control with unique-admin constraint.
- Full auditability of deliberation and approval decisions.
- Input validation + bounded payloads to reduce injection/resource abuse.

### Remaining risks to manage
- LLM hallucination risk during debate rounds.
- Prompt-injection attempts from resume/job text.
- Operational key management for Constitution signing keys.
- Potential drift between Constitution text and executable interpretation.

## 8) Performance notes

### Complexity and bottlenecks
- Deliberation adds extra rounds and network calls; naive latency increases linearly with round count.
- Ranking over large applicant pools can become expensive if not snapshot/cached.
- Approval workflows are lightweight; contention mainly around concurrent updates.

### Mitigations
- Run independent claims in parallel where possible.
- Cap debate rounds and token budgets.
- Use cached ranking snapshots per job watermark.
- Keep heavy deliberation async/queue-backed for bulk operations.

## 9) Test plan

### Unit tests
- Constitution parser/validator/signature verification.
- Transferable skill mapping and scoring bounds.
- Consensus logic and tie-break rules.
- Approval state machine + unique-admin enforcement.

### Integration tests
- End-to-end deliberation trace generation.
- Candidate visibility constraints (cannot see others).
- Admin per-job applicant visibility.
- Two-step approval -> job closure -> status propagation.

### Abuse/negative tests
- Malformed Constitution bundle/signature mismatch.
- Oversized resume/job payloads.
- Prompt-injection strings in resume/JD.
- Concurrent second approvals/race collisions.
- Unauthorized role attempting approval or applicant enumeration.

### Performance sanity tests
- Debate latency under N candidates and M jobs.
- Ranking non-quadratic regression checks.
- Queue throughput with Constitution mode enabled.

## 10) How to run (target state after implementation)

### Local services
1. `python -m venv venv`
2. `source venv/bin/activate`
3. `pip install -r requirements.txt`
4. `docker compose -f infra/docker-compose.yml up --build`

### Focused test commands
1. `pytest tests/test_milestone2_candidate_workflows.py -q`
2. `pytest tests/test_milestone3_admin_operations.py -q`
3. `pytest tests/test_milestone4_decision_intelligence.py -q`
4. `pytest tests/test_ui_pipeline.py -q`
5. `pytest tests/test_ui_pagination.py -q`
6. `pytest tests/test_constitution_pipeline.py -q` (new)

## 11) Follow-ups
- Add policy-diff tooling to explain what changed between Constitution versions.
- Add calibration dashboard for fairness vs false-reject trade-offs.
- Add structured reviewer guidance prompts to standardize human approvals.
