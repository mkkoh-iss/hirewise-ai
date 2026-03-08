# Deprecation Ledger

This ledger tracks surfaces that are still live but are transitional, misleadingly documented,
or candidates for staged removal or tightening. No item should be removed until usage is proven
absent or a replacement path is documented.

| Surface | Type | Current Behavior | Planned Direction | Evidence | Status |
| --- | --- | --- | --- | --- | --- |
| `API_AUTH_ENABLED` + `API_AUTH_KEY` | Env/Auth fallback alias | Deprecated aliases for the canonical break-glass API fallback env vars | Remove after the migration window once all deploy configs use `BREAK_GLASS_API_AUTH_*` | `services/orchestrator/app.py` env alias handling | Implemented |
| `UI_AUTH_ENABLED` + `UI_AUTH_USERNAME` + `UI_AUTH_PASSWORD` | Env/Auth fallback alias | Deprecated aliases for the canonical break-glass UI basic-auth env vars | Remove after the migration window once all deploy configs use `BREAK_GLASS_UI_BASIC_AUTH_*` | `services/orchestrator/app.py` env alias handling | Implemented |
| `LOGINLESS_MODE_ENABLED` | Env/Auth mode | Local/test loginless principals seeded by default | Keep only for local/test and document clearly; never expand scope | `services/orchestrator/app.py` startup validation and principal seeding | Constrained |
| `/sse/evaluate` | API | Legacy public evaluation endpoint | Keep temporarily, document as legacy SSE surface, revisit after callers are audited | `services/sse/app.py` | Review required |
| `/sse/replay` | API | Replay helper endpoint | Tightened to internal-only | `services/sse/app.py` | Implemented |
| `/sse/verify-claims` | API | Claim verification helper endpoint | Tightened to internal-only | `services/sse/app.py` | Implemented |
| `/sse/validate-links` | API | Link validation helper endpoint | Tightened to internal-only | `services/sse/app.py` | Implemented |
| `/api/admin/parity/milestone-*` | API | Deprecated milestone aliases that mirror the canonical contract endpoints | Remove after downstream callers migrate to `/api/admin/contracts/*` | `services/orchestrator/parity.py`, `services/orchestrator/app.py` | Implemented |
| `ORCHESTRATION_ENGINE=legacy` | Runtime switch | Default orchestration engine remains `legacy` | Keep while LangGraph remains supported; revisit once one path becomes canonical | `services/orchestrator/engine.py` | Review required |
| `LLM_MODEL`, `MATCHING_LLM_MODEL` | Legacy env vars | Compatibility model overrides still validated | Remove once all runtime/docs/config are on `OPENAI_MODEL` only | `shared/openai_client.py`, `services/job_requirement/llm.py` | Planned |
| Milestone/phase naming in tests and CI | Test/Workflow naming | Contract tests and CI job have been renamed; alias endpoints remain for compatibility | Remove legacy milestone language from remaining docs and route aliases in a later window | `.github/workflows/ci.yml`, contract test files | In progress |
