# Security Best Practices Review Report (Updated 2026-02-18)

## Executive Summary
This report provides an updated security assessment of the HireWise-AI project. Since the last review, significant progress has been made in hardening the system, resolving several critical and high-severity issues related to authentication, deployment defaults, and administrative access. However, new concerns have emerged regarding PII over-retention in audit logs/checkpoints and PII leakage to third-party LLM services via internal agents. Additionally, the use of predictable resource identifiers remains a concern for large-scale deployments.

## Scope
- Reviewed Python/FastAPI microservices.
- Analyzed Agentic and LangGraph orchestration pipelines.
- Evaluated PII handling, logging, and third-party AI integrations.
- Verified status of previous findings (SBP-001 through SBP-009).

## Resolved Findings (From Previous Report)
- **[SBP-001] Admin self-registration**: FIXED. `_register_account_user` now enforces `CANDIDATE` role for public registration.
- **[SBP-002] Insecure Compose defaults**: FIXED. `infra/docker-compose.yml` now defaults to secure values (`API_AUTH_ENABLED=true`, `SECURITY_STRICT_MODE=true`).
- **[SBP-003] UI mutation routes unauthenticated**: FIXED. All non-public UI routes now require a valid account principal.
- **[SBP-005] /redoc protection**: FIXED. `/redoc` is now included in `DOCS_PATHS` and protected by auth middleware.
- **[SBP-006] Missing security headers**: FIXED. `security_headers_middleware` adds CSP, X-Frame-Options, etc.
- **[SBP-009] Internal service trust**: FIXED. Service-to-service calls now require `INTERNAL_SERVICE_AUTH_TOKEN`.

## Remaining and New Findings

### [SBP-010] PII Over-retention in Audit Logs and Checkpoints
- **Severity**: High
- **Impact (one sentence)**: Sensitive candidate data, including full resume text, is stored indefinitely in `audit_logs` and `langgraph_checkpoints.db`, increasing the risk and impact of a database compromise.
- **Location**:
  - `services/orchestrator/agentic.py:411` (`localization_result` containing `normalized_text` is added to trace)
  - `services/orchestrator/app.py:5070` (`log_audit` stores the full trace)
  - `services/orchestrator/langgraph_engine.py` (LangGraph state checkpoints full `data` payload)
- **Evidence**:
  - The `audit_logs` table persists the entire orchestration trace, which includes the output of the localization agent (the full resume text).
  - LangGraph's `AsyncSqliteSaver` persists the entire state at every node, including the `data` dictionary which holds the full resume.
- **Recommended Fix**:
  1. Redact the `normalized_text` from the trace before logging to `audit_logs` once it has been processed by the resume analysis agent.
  2. Implement a TTL or cleanup job for LangGraph checkpoints after a screening is finished or failed.
  3. Ensure `SCREENING_COMPACT_RESULT_MODE` is enabled by default and truly minimizes the stored payload.

### [SBP-011] PII Leak to Third-Party LLM (Explanation Service)
- **Severity**: High
- **Impact (one sentence)**: Unredacted PII (names, addresses) in the `candidate_profile` is sent to OpenAI, potentially violating privacy policies or data protection regulations.
- **Location**:
  - `services/orchestrator/agentic.py:315` (payload for `explanation` tool includes full `candidate_profile`)
  - `services/explanation/agent.py:75` (`_generate_with_llm` sends `candidate_profile` to OpenAI)
- **Evidence**:
  - Unlike the `final_summary` logic in the orchestrator which uses hashing and thorough redaction, the `ExplanationAgent` passes the `candidate_profile` directly to the LLM.
  - The `ResumeAnalysisAgent` only redacts emails and phone numbers; names and addresses often remain in the `experience_summary` field.
- **Recommended Fix**:
  1. Apply the same thorough redaction and identifier hashing used in `_build_final_summary_ai_prompt_payload` to the payloads sent to the Explanation and Escalation services.
  2. Update the `ExplanationAgent` system prompt to explicitly forbid including PII in the generated summary.

### [SBP-012] Predictable and Auto-incrementing Resource Identifiers
- **Severity**: Medium
- **Impact (one sentence)**: Use of sequential integer IDs allows attackers to guess resource URLs and estimate total system volume (Insecure Direct Object Reference / Information Disclosure).
- **Location**:
  - `services/orchestrator/db.py` (Multiple `CREATE TABLE` statements using `INTEGER PRIMARY KEY AUTOINCREMENT`)
  - `services/orchestrator/app.py:1089` (`_candidate_id_for_user` uses sequential `user_id`)
- **Evidence**:
  - `job_id`, `screening_id`, and `match_id` are all auto-incrementing integers exposed in the public API.
  - Candidate IDs for registered users are formatted as `cand_user_{id}`, making them trivially guessable.
- **Recommended Fix**:
  1. Switch to UUIDv4 or random hex strings for all publicly exposed identifiers.
  2. For `candidate_id`, use a random suffix even for user-bound profiles.

### [SBP-013] Gaps in Multipart Request Size Enforcement
- **Severity**: Medium
- **Impact (one sentence)**: Malicious actors could potentially bypass application-level size checks by sending chunked uploads, leading to resource exhaustion (DoS).
- **Location**:
  - `services/orchestrator/app.py:438` (Middleware relies on `Content-Length` header for multipart)
- **Evidence**:
  - The `request_size_middleware` checks the `Content-Length` header but does not bound the actual stream size if the header is missing or manipulated (though Starlette provides some protection).
- **Recommended Fix**:
  1. Configure `client_max_body_size` at the Nginx/Load Balancer level.
  2. Use a streaming size limit in the middleware that disconnects the client if the actual bytes read exceed the limit.

## Suggested Improvement Plan
1. **Short Term**: Implement thorough redaction for the Explanation and Escalation service payloads (SBP-011).
2. **Short Term**: Redact full resume text from orchestration traces before persistence in `audit_logs` (SBP-010).
3. **Medium Term**: Introduce UUIDs for new resources and migrate `candidate_id` generation to use random suffixes (SBP-012).
4. **Medium Term**: Add streaming size limits to the request middleware (SBP-013).

## Verification Checklist
- [ ] Verify `audit_logs` no longer contain full `normalized_text` after screening.
- [ ] Verify `candidate_profile` sent to Explanation service has hashed identifiers and redacted summaries.
- [ ] Verify new jobs and screenings use non-predictable IDs.
- [ ] Verify oversized multipart uploads are rejected even without a `Content-Length` header.
