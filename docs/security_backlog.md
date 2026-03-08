# Security Backlog

This is the living security remediation backlog. It supersedes the archived point-in-time
review report and should be kept current as issues are resolved or re-scoped.

## Priority 0

| Item | Risk | Scope | Current State | Next Action |
| --- | --- | --- | --- | --- |
| Auth model drift | High | Docs, fallback auth, loginless mode | README previously claimed auth surfaces were removed while runtime kept account auth, API key fallback, and UI basic auth | Keep docs truthful, track fallback auth in deprecation ledger, and require explicit product decision before removal |
| SSE helper endpoint exposure | High | `/sse/replay`, `/sse/verify-claims`, `/sse/validate-links` | Helper endpoints were public | Require internal auth on helper endpoints and align tests/docs |

## Priority 1

| Item | Risk | Scope | Current State | Next Action |
| --- | --- | --- | --- | --- |
| PII retention in audit logs and checkpoints | High | Orchestrator audit logs, LangGraph checkpoints | Audit-log TTL, restricted timeline ciphertext scrubbing, retention audit-chain events, and workflow retention observability are now implemented; checkpoint cleanup is still advisory-only | Add LangGraph checkpoint GC once the external SQLite schema can be pruned safely |
| PII leakage to model payloads | High | Explanation and escalation payloads | Existing archived security report identifies candidate profile exposure | Audit prompt payloads and redact unnecessary personal fields before outbound model calls |
| Multipart size enforcement | Medium | Upload middleware | App enforces declared limits but not full streamed-body limits | Add streaming guards and edge/body-size policy documentation |
| Predictable public identifiers | Medium | Job, screening, candidate identifiers | Integer and structured IDs remain externally visible | Plan opaque identifier migration before public interface cleanup |
| Shared model schema strictness | Medium | Shared schemas and internal service boundaries | `extra="forbid"` is inconsistent across models and endpoints | Tighten model strictness in a dedicated validation pass |

## Priority 2

| Item | Risk | Scope | Current State | Next Action |
| --- | --- | --- | --- | --- |
| Single shared internal token | Medium | Service-to-service auth | One token shared across services and environments | Add rotation procedure now; evaluate scoped identities later |
| Security CI policy clarity | Medium | CI/workflows/docs | Bandit, `pip-audit`, and Gitleaks are now blocking CI gates; Semgrep policy is intentionally undecided rather than prohibited | Keep the blocking baseline documented and add Semgrep only through an explicit policy decision |
| Default dev secrets in examples | Low | `.env.local.example`, helper scripts | Dev-only placeholder credentials are repo-visible | Keep placeholders, reduce sprawl, and document them as local-only defaults |

## Review Cadence

- Update this file whenever a security-sensitive change lands.
- Closed items should remain listed with a short resolution note and date.
- New public endpoints, auth paths, upload flows, and outbound integrations must add an entry here or explicitly state why no backlog item is needed.
