# Repository Cleanup Matrix

This matrix is the working inventory for the first cleanup wave. It records why an asset
exists, whether it is still active, and the default disposition to apply.

| Asset | Type | Owner Group | Business Purpose | Active Evidence | Security Sensitivity | Recommended Action | Rollback Risk |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `README.md` | Doc | Platform Runtime | Product overview and quick start | Root entrypoint for contributors | Medium | Retain and simplify as top-level overview | Medium |
| `GETTING_STARTED.md` | Doc | Platform Runtime | Local setup and test workflow | Referenced by contributors, now scoped to setup only | Medium | Retain as setup-only document | Low |
| `docs/architecture.md` | Doc | Platform Runtime | Trust boundaries, invariants, data flow | Baseline tests assert required sections | High | Retain as architecture source of truth | Medium |
| `docs/services.md` | Doc | Platform Runtime | Service inventory, ownership, dependency map | Baseline tests assert required sections | High | Retain and extend with owner metadata and auth notes | Medium |
| `ROADMAP.md` | Doc | Platform Runtime | Delivery history and feature roadmap | Human-readable planning artifact | Low | Retain for now, treat as roadmap/history only | Low |
| `docs/UI_CONTRACT_MANIFEST.json` | Doc/Artifact | Experience QA | UI contract manifest used by tests | Referenced by `test_ui_contract_manifest` and telemetry tests | Medium | Retain as enforced artifact | Medium |
| `docs/UI_CONTRACT_MANIFEST.md` | Doc | Experience QA | Human-readable UI contract summary | Referenced by tests | Low | Retain, consolidate related UI docs over time | Low |
| `docs/UI_STEP_ID_REGISTRY.md` | Doc | Experience QA | UI telemetry step registry | Referenced by telemetry tests | Low | Retain as enforced registry | Low |
| `docs/ui_redesign_audit.md` | Doc | Experience QA | Point-in-time redesign review | No automated references found | Low | Archive or fold into a dedicated UI history doc later | Low |
| `security_best_practices_report.md` | Report | Governance Risk | Point-in-time security review | Historical report only | High | Archived under `docs/archive/` and replaced by a living backlog | Low |
| `agent_persona.docx` | Binary Artifact | Screening Intelligence | Historical working doc | No active references found | Low | Archived under `docs/archive/` | Low |
| `services/job_requirement/client.py` | Code | Screening Intelligence | Stub client for unused publish path | No runtime imports; README called it out as TODO-only | Low | Remove | Low |
| `services/orchestrator/parity.py` | Code | Platform Runtime | Deprecated alias shim for roadmap-era parity endpoints | Imported only by legacy route aliases and historical references | Medium | Retain as deprecation shim, remove after alias window closes | Medium |
| `services/orchestrator/engine.py` | Code | Platform Runtime | Legacy vs LangGraph orchestration selection | Runtime imports and tests | High | Retain; track transitional cleanup in deprecation ledger | High |
| `.github/workflows/ci.yml` | Workflow | Platform Runtime | Core CI, UI quality gates, security tooling | Active in CI | High | Retain; keep docs aligned with actual checks | High |
| `requirements.txt` | Dependency Manifest | Platform Runtime | Compatibility export for pip-only consumers during migration | Transitional only; canonical sync moved to `pyproject.toml` + `uv.lock` | Medium | Retain temporarily as compatibility-only export | Medium |
| `pyproject.toml` | Dependency Manifest | Platform Runtime | Canonical Python dependency declarations and runtime constraints | Used by `uv sync`, CI, and Docker build flows | High | Retain as the only hand-edited Python dependency source | High |
| `services/matching/requirements.txt` | Dependency Manifest | Screening Intelligence | Legacy service-local compatibility export | No longer part of CI or Docker install flow | Low | Retain temporarily, plan export-or-remove follow-up | Low |
| `tests/test_phase0_baseline_artifacts.py` | Repo Policy Test | Platform Runtime | Ensures docs/runtime baseline stays aligned | Active in test suite | Medium | Retain and update to current policy | Low |
| `tests/test_owasp_regression.py` | Security Test | Governance Risk | Guards hardening invariants and threat-model regressions | Active in test suite | High | Retain, clarify loginless coverage, add no-auth denial case | Low |

Disposition meanings:

- `Retain`: active source of truth or runtime behavior.
- `Refactor`: active but overly transitional or coupled to historical rollout naming.
- `Consolidate`: keep one canonical source and reduce duplicates.
- `Archive`: historical context kept without implying current ownership or support.
- `Remove`: unused and unreferenced asset with low rollback risk.
