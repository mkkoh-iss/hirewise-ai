# HireWise Constitution Program: Full-Rollout Decision-Complete Execution Plan

## 1) Quick understanding
HireWise screening must be governed by a standalone, cryptographically enforced Constitution service that the existing orchestrator can read but cannot mutate. The screening algorithm must use adversarial multi-agent deliberation with explicit claims, challenges, rebuttals, unknowns, counterfactuals, transferable-skills reasoning, fairness guardrails, anti-gaming controls, deterministic replay, and strict human-in-the-loop dual approvals before closure.

## 2) Scope lock
In scope:
1. Standalone Constitution authority with signed artifacts and read-only production API.
2. Signed SSE recommendation envelopes and mandatory orchestrator verification.
3. Tamper-evident append-only audit chain plus verifier and daily anchors.
4. Evidence ontology, unknowns, counterfactuals, constitutional validators.
5. Anti-gaming confidence-only penalties where required.
6. Fairness incident workflow and policy amendment pipeline.
7. Dual-admin approval with separation-of-duties and override taxonomy.
8. Candidate/admin UX changes including applicant counts and per-job applicants.
9. Multistage constitutional behavior by stage.
10. Observability, drift detection, legal/compliance controls.

Out of scope:
1. Fully automated hiring decisions without human approvals.
2. Demographic optimization in ranking logic.
3. Non-job-related psychometric profiling.

## 3) Trust boundaries and system contracts
Inputs:
1. Untrusted: resumes, links, free text, appeal addenda.
2. Authenticated-but-validated: admin notes, overrides, bias reports.
3. Trusted-by-verification: signed constitution artifacts, signed envelopes, public keys.
4. Semi-trusted: operational metrics and downstream service health.

Outputs:
1. Signed recommendation envelopes.
2. Verified recommendation package records in orchestrator.
3. Deliberation transcript with claims/challenges/rebuttals/unknowns/counterfactuals.
4. Dual-approval and closure audit records.
5. Candidate-safe explanations and status updates.
6. Verified audit chain and anchors.

Hard trust rules:
1. Orchestrator never mutates constitution artifacts in production.
2. Trust failure always routes to manual-review-only path.
3. No trusted render state in UI/API without successful verification.

## 4) Failure modes and handling policy
1. Signature verification failure: mark `UNTRUSTED_OUTPUT`, block auto-reject, require manual review.
2. Constitution mismatch: reject ingest and escalate.
3. SSE timeout or partial failure: return `ESCALATE` with unknowns.
4. Approval race condition: unique constraints + transactional updates.
5. Replay mismatch: block release unless amendment reference exists.
6. Audit chain discontinuity: incident + automated-path freeze.
7. Unauthorized access attempt: deny by default + audit event.
8. Resource pressure: pagination, bounded rounds, queue caps.

## 5) Success criteria (release gate)
1. Every decision has verified constitution version/hash and verified signature envelope.
2. No auto-reject when trust, fairness certainty, or system health degrades.
3. Every package includes claims, citations, unknowns, counterfactuals, and debate trace.
4. Transferable skills are explicit, scored, and explained.
5. Two distinct admins are required for final approval and closure.
6. Candidate sees only own applications and per-job applicant count.
7. Admin can view per-job applicants with decision and approval trail.
8. Audit chain verification passes with anchored continuity.

## 6) Single-release execution model (no phased prod rollout)
1. Implement all codepaths, migrations, and runtime controls behind internal readiness checks in pre-production.
2. Complete full end-to-end certification in pre-production against production-like data and infra controls.
3. Execute one production release window with immediate cutover to verified constitution path.
4. Keep one emergency switch: manual-review-only mode.

## 7) Workstream backlog (task and sub-task level)

### A. Standalone `hirewise-constitution` service completion
1. Create/validate immutable constitution artifact model:
   - version, hash, signature, effective date, approval record, compatibility matrix.
2. Implement read-only constitution APIs:
   - `/constitution/current`, `/constitution/{version}`, `/constitution/{version}/changelog`, `/constitution/{version}/approval-record`, `/constitution/{version}/compatibility`.
3. Implement key distribution API:
   - `/keys/{key_id}` with validity/revocation metadata.
4. Enforce production profile read-only behavior:
   - reject non-GET for constitution routes.
5. Add artifact signature verification at load time.
6. Add DB projection for artifact metadata and keys.

Acceptance:
1. API returns immutable artifact payloads with stable hashes.
2. Mutation routes are unavailable in production profile.

### B. SSE deliberation engine finalization
1. Implement deterministic multi-agent rounds:
   - Round 1 independent claims.
   - Round 2 mandatory cross-agent challenges.
   - Round 3 rebuttals.
   - Round 4 consensus synthesis.
2. Require at least two external challenges per agent when claims exist.
3. Persist claim/challenge/rebuttal ledger with stable ordering and IDs.
4. Enforce unresolved-critical-challenge -> `ESCALATE`.
5. Add transferable skill ontology mapping and scoring.
6. Add confidence-only anti-gaming penalties for buzzword inflation and weak claim patterns.
7. Add do-not-auto-reject classes for low evidence/timeline ambiguity/fairness uncertainty/duplicate suspicion.
8. Add constitutional output validator:
   - citations required for claims.
   - unknowns mandatory.
   - counterfactual triplet mandatory.
   - prohibited language blocked.
9. Produce signed recommendation envelope only after validator pass.

Acceptance:
1. SSE never emits signed package when constitutional validation fails.
2. Replay of same tuple yields identical canonical signed bytes.

### C. Replay and verification utility endpoints
1. Implement `/sse/replay` using replay key tuple:
   - same input digest + constitution hash + sse version + config hash.
2. Implement replay diff report for expected vs actual envelope.
3. Implement `/sse/verify-claims` suspicious-claims checker.
4. Implement `/sse/validate-links` unknown-state mapping for failures.
5. Add golden fixture suite and CI gate.

Acceptance:
1. Fixture reruns are deterministic.
2. Diff report identifies mismatch cause.

### D. Orchestrator trust-gate integration
1. Implement constitution client in orchestrator for versions and key retrieval.
2. Implement `POST /api/admin/recommendations/verify`:
   - verify envelope signature.
   - verify digest and package-byte consistency.
   - resolve constitution hash/version.
   - persist trusted/untrusted package.
3. Enforce trusted-state rendering rule in admin paths.
4. Persist constitution hash/version in approval/closure records.
5. Deprecate `/api/admin/reviews/{review_id}/finalize` in production profile with explicit migration error.

Acceptance:
1. Invalid signatures always persist as `UNTRUSTED_OUTPUT`.
2. Trusted state never appears without successful verification.

### E. Governance state machine and closure transaction
1. Implement approval endpoints:
   - level-1, level-2.
2. Enforce unique approver identities by review and level.
3. Enforce requirement-author cannot close own-created job.
4. Implement level-2 atomic transaction:
   - finalize decision.
   - close job.
   - update candidate statuses.
   - enqueue notifications.
   - append audit event.
5. Add emergency override third-admin rule.

Acceptance:
1. Same admin cannot satisfy both levels.
2. Level-2 cannot execute without level-1.

### F. Override, bias incident, and appeals workflows
1. Implement override endpoint with taxonomy validation:
   - `EVIDENCE_REWEIGHT`, `FAIRNESS_SAFETY`, `DATA_QUALITY_EXCEPTION`, `LEGAL_POLICY_EXCEPTION`, `ACCESSIBILITY_ACCOMMODATION`, `EMERGENCY_OVERRIDE`.
2. Require evidence references or explicit human-judgment reason code.
3. Implement bias incident endpoint and lifecycle initialization.
4. Implement candidate appeal endpoint:
   - 10-day window.
   - addendum type constraints.
   - rerun package linkage.
5. Preserve original and appeal decision package lineage.

Acceptance:
1. Invalid override taxonomy or missing rationale is rejected.
2. Appeals outside window are rejected.

### G. Candidate identity and data isolation
1. Ensure deterministic candidate identity binding to authenticated user.
2. Ensure candidate application list is strictly candidate-scoped.
3. Ensure candidate cannot access other candidate application data.
4. Ensure admin can view per-job applicants.

Acceptance:
1. Candidate privacy tests pass.
2. Admin visibility tests pass.

### H. UI completion for candidate and admin
1. Candidate UI split:
   - jobs page for applications.
   - applications page for own statuses and appeal entry.
2. Show `applicant_count` per job on candidate jobs page.
3. Admin jobs view:
   - per-job applicants access.
4. Policy pill on admin pages with constitution version and short hash.
5. Add dual approval controls and separation warnings.
6. Add why panel data surfaces from package fields.

Acceptance:
1. Candidate never sees other applicant identities.
2. Policy pill is present on review/decision surfaces.

### I. Audit chain and verifier jobs
1. Implement chain append formula:
   - `hash = H(prev_hash || canonical_json(event_without_hash) || payload_digest)`.
2. Verify chain continuity on schedule.
3. Implement daily anchor persistence.
4. Raise incident on discontinuity.
5. Mirror anchors in local/dev fallback DB.

Acceptance:
1. Mid-chain tampering is detected.
2. Anchor records are produced daily.

### J. Compliance and jurisdiction controls
1. Add retention policy clocks for application, package, and audit data classes.
2. Implement deletion workflow with legal-hold override path.
3. Add jurisdiction policy flags with conservative disable-on-uncertainty behavior.
4. Add explanation safety validator to prevent protected-trait proxy wording.

Acceptance:
1. Restricted features disable on uncertain legality.
2. Deletion requests are fully audited.

### K. Observability and drift controls
1. Add metrics:
   - SSE latency, error rate, timeout rate, signature failure rate, borderline rate, queue depth, retries.
2. Add drift detectors:
   - score distribution shifts.
   - reject/advance swings.
   - uncertainty spikes.
   - fairness flag spikes.
3. Add alert routes and incident annotation.

Acceptance:
1. Drift threshold breach emits alerts.
2. Auto-reject path blocks on SSE degradation.

### L. Infra hardening and non-interference enforcement
1. Configure orchestrator credentials to GET-only constitution scopes.
2. Enforce network policy for orchestrator -> constitution read endpoints only.
3. Run SSE as non-root with read-only filesystem.
4. Drop capabilities, enforce seccomp/AppArmor.
5. Deny egress by default.
6. If link validation egress is needed, route via allowlist proxy with logs and timeout.

Acceptance:
1. Attempted mutation from orchestrator to constitution fails.
2. Runtime scans confirm non-root/read-only/container hardening.

## 8) Data model implementation checklist
Constitution-side:
1. `constitution_artifacts`
2. `public_keys`
3. `sse_recommendation_archive`
4. `audit_events_chain`
5. `audit_anchors`

Orchestrator-side:
1. `recommendation_packages`
2. `review_approvals`
3. `review_overrides`
4. `bias_incidents`
5. `appeals`
6. `audit_events_chain`
7. `audit_anchors`
8. `job_closure_events`
9. `jobs.closed_at`, `jobs.closed_by_user_id`, `jobs.closure_review_id`, `jobs.created_by_user_id`
10. `applications.decision_package_id`
11. indexes for applicant count path `(job_id, status)`

## 9) API implementation checklist
Constitution:
1. `GET /constitution/current`
2. `GET /constitution/{version}`
3. `GET /constitution/{version}/changelog`
4. `GET /constitution/{version}/approval-record`
5. `GET /constitution/{version}/compatibility`
6. `GET /keys/{key_id}`

SSE:
1. `POST /sse/evaluate`
2. `POST /sse/replay`
3. `POST /sse/verify-claims`
4. `POST /sse/validate-links`

Orchestrator:
1. `POST /api/admin/recommendations/verify`
2. `GET /api/admin/jobs/{job_id}/applications`
3. `POST /api/admin/reviews/{review_id}/approve-level-1`
4. `POST /api/admin/reviews/{review_id}/approve-level-2`
5. `POST /api/admin/reviews/{review_id}/override`
6. `POST /api/admin/reviews/{review_id}/report-bias`
7. `POST /api/candidate/applications/{application_id}/appeal`
8. `GET /api/candidate/jobs` with `applicant_count`
9. `GET /api/admin/constitution/versions`

## 10) Required test matrix
Unit:
1. Signature verification valid/invalid/revoked.
2. Canonicalization determinism.
3. Deliberation validator missing-citation/missing-unknown/prohibited-language.
4. Transferable skill mapping.
5. Approval state machine + separation checks.
6. Override taxonomy validation.
7. Appeal window and type validation.

Integration:
1. Invalid envelope -> `UNTRUSTED_OUTPUT` + blocked auto path.
2. Valid envelope -> trusted persistence.
3. Chain tampering detection.
4. Candidate privacy isolation.
5. Applicant count non-leak behavior.
6. Admin per-job applicant visibility.
7. Dual-approval distinct admins.
8. Requirement-author closure restriction.
9. Level-2 atomic closure/status update.
10. Bias incident creation and lifecycle start.
11. Appeal rerun linkage.
12. Link failure -> unknown, not negative reject by itself.
13. Buzzword penalty cannot be sole reject reason.
14. Drift alert emission.
15. Jurisdiction uncertainty disables restricted features.

E2E:
1. Job create -> apply -> SSE evaluate -> verify -> approvals -> closure -> portal status update.
2. Replay fixture deterministic output.

## 11) Release readiness checklist (single cutover)
1. All migrations backward compatible and applied.
2. Full integration test pass in pre-production.
3. Security validation pass (key handling, authz, non-interference).
4. Performance baseline pass at expected load.
5. Incident runbooks validated.
6. Manual-review-only emergency mode validated.
7. Production release window approved by engineering, security, and operations.

## 12) Runbook commands
Constitution:
1. `cd /Users/leonardwongly/Developer/hirewise-constitution`
2. `python -m venv .venv && source .venv/bin/activate`
3. `pip install -r requirements.txt`
4. `docker compose -f infra/docker-compose.yml up --build -d`
5. `pytest tests/ -q`

Orchestrator:
1. `cd /Users/leonardwongly/Developer/hirewise-ai`
2. `python -m venv .venv && source .venv/bin/activate`
3. `pip install -r requirements.txt`
4. `docker compose -f infra/docker-compose.yml up --build -d`
5. `pytest tests/test_constitution_integration.py -q`
6. `pytest tests/test_dual_approval_workflow.py -q`
7. `pytest tests/test_candidate_privacy_and_applicant_counts.py -q`
8. `pytest tests/test_audit_chain_integrity.py -q`
9. `pytest tests/test_bias_incident_and_appeals.py -q`

## 13) Full-rollout risk controls
1. If trust checks fail, route to manual-review-only mode and block auto-reject.
2. If fairness certainty degrades, route to escalation queue.
3. If SSE unavailable, preserve workflow continuity via manual queue and SLA alerts.
4. Keep constitutional provenance visible on all admin decision and closure surfaces.
