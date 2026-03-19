# HireWise Architecture Baseline

## Overview

HireWise is a multi-service screening system with a single orchestrator boundary for browser/API clients and internal GPT-5.4 evaluation microservices. All evaluative analysis is performed exclusively by GPT-5.4 with no exceptions and no fallback to earlier models. The orchestrator persists application state, unsigned recommendation packages, and verifier audit traces before governed output is shown in admin/candidate interfaces.

## Components

```text
Browser/API Clients
        |
        v
Orchestrator (FastAPI + Jinja2 + SQLite + RQ producer)
        |
        +--> job-requirement
        +--> resume-analysis
        +--> matching
        +--> fairness
        +--> explanation
        +--> escalation
        |
        +--> redis (queue broker)
                |
                v
      orchestrator-worker (RQ consumer)
```

## Trust Boundaries

- Untrusted:
  - Browser request bodies, query params, form/multipart uploads, and file contents.
  - Candidate-provided links, resume text, and appeal addenda.
- Internal but validated:
  - Responses from downstream microservices (still parsed and schema-validated).
  - Recommendation packages and timeline events (validated for shape and correlated with job/candidate ids).
- Trusted only after validation and persistence:
  - Recommendation packages persisted with verifier audit refs.
  - Timeline events persisted by orchestrator for replay and debugging.

## Authentication Notes

- Account-session auth is the primary browser/API auth path for role-scoped access.
- API key and UI basic-auth fallbacks still exist as explicitly configured break-glass paths and
  are tracked in `docs/deprecation_ledger.md`.
- Loginless principals are local/test-only conveniences and must not be treated as a production
  auth model.

## Core Data Flows

### 1) Job creation and requirements

1. Admin submits job via orchestrator (`/api/jobs`).
2. Orchestrator calls job-requirement service.
3. Structured requirements plus `review` output persist in the screening trace.
4. Job appears in admin/candidate listing according to role and status filters.

### 2) Candidate resume intake

1. Candidate uploads resume or submits text.
2. Orchestrator validates file/text size and type, extracts normalized text.
3. Candidate record updates in `candidates`; optional pool entry updates in `resume_pool`.
4. Application row links candidate to job in `applications`.

### 3) Evaluation run and escalation

1. Orchestrator runs `job_requirement` and `resume_analysis` in parallel via GPT-5.4.
2. Orchestrator sends both stage reviews to `matching` (GPT-5.4).
3. `matching` returns `merit_score`, evidence, and a detailed review.
4. `fairness` receives all upstream reviews, runs deterministic bias detection as input context, then GPT-5.4 produces the authoritative `fairness_risk`, `fairness_penalty_points`, and review.
5. `explanation` returns human-readable output plus a review.
6. `escalation` receives the full upstream review chain (job_requirement, resume_analysis, matching, fairness, explanation) and applies final policy clamps using adjusted score, fairness risk, and GPT-5.4 arbitration.
7. Orchestrator persists the unsigned package, timeline events, and verifier audit refs.

## Why Panel Contract

- Why Panel data now comes from the unsigned recommendation package plus verifier audit state.
- Preferred inputs:
  - `decision_summary`
  - `escalation_decision` (action, confidence, reason, reason_code, decision_path)
  - `verifier_refs`
- Fallback behavior:
  - Package includes `decision_summary`: render it directly.
  - Legacy or partial package: derive a deterministic summary from evidence and unknowns.
  - Degraded package: render a degraded summary and force manual review.

## Invariants

- All evaluative analysis is performed exclusively by GPT-5.4 (`gpt-5.4-2026-03-05`); no fallback to earlier models is permitted.
- Schema-bound role agents use `reasoning_effort="none"` for reliable structured output generation.
- Deterministic code only validates, sanitizes, clamps, or provides input context (e.g., fairness bias flags).
- High fairness risk cannot result in automated accept/reject.
- Every screening run is traceable via screening id, trace id, timeline events, and audit events.
- Degraded model/runtime conditions cannot silently fall back to heuristic final decisions.
- UI must not treat unverified recommendation output as trusted decision state.

## Storage Model

- `orchestrator.db`: transactional app state, reviews, approvals, applications, audit chain, timeline events, closure events.
- Docker named volume `orchestrator_data` isolates orchestrator DB from microservices.

## Operational Baseline

- Local startup via `make up` or `docker compose -f infra/docker-compose.yml up --build` brings the stack up.
- Docker compose healthchecks gate service readiness to reduce startup race conditions.
- Reset/seed scripts provide deterministic local initialization for the orchestrator DB.
