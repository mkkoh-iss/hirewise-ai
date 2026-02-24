# HireWise Architecture Baseline

## Overview

HireWise is a multi-service screening system with a single orchestrator boundary for browser/API clients, internal scoring/fairness/explanation microservices, and an in-repo constitution authority stack for signed policy and recommendation integrity. The orchestrator persists application state and enforces trust checks before any governed output is shown in admin/candidate interfaces.

## Components

```text
Browser/API Clients
        |
        v
Orchestrator (FastAPI + Jinja2 + SQLite + RQ producer)
        |
        +--> job-requirement
        +--> resume-analysis
        +--> localization
        +--> skill-normalization
        +--> matching
        +--> fairness
        +--> explanation
        +--> escalation
        |
        +--> constitution-api (read-only policy + public keys)
        +--> sse (signed recommendation generation/replay)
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
  - SSE envelopes and recommendation package payloads (cryptographic verification required).
- Trusted only after verification:
  - Recommendation packages persisted as trusted state.
  - Constitution version/hash used for approval and closure records.

## Core Data Flows

### 1) Job creation and requirements

1. Admin submits job via orchestrator (`/api/jobs`).
2. Orchestrator calls job-requirement service.
3. Structured requirements persist in `jobs.structured_requirements_json`.
4. Job appears in admin/candidate listing according to role and status filters.

### 2) Candidate resume intake

1. Candidate uploads resume or submits text.
2. Orchestrator validates file/text size and type, extracts normalized text.
3. Candidate record updates in `candidates`; optional pool entry updates in `resume_pool`.
4. Application row links candidate to job in `applications`.

### 3) Evaluation run and governance gate

1. Orchestrator (sync or worker path) executes pipeline across matching/fairness/explanation/escalation services.
2. Orchestrator requests SSE signed recommendation envelope and package.
3. Orchestrator resolves constitution key/version, validates signature + digest + compatibility.
4. If verification passes, trusted package persists in `recommendation_packages`.
5. Trusted packages for policy versions requiring signed summaries must include `decision_summary` with claim refs and unknown refs.
6. If verification fails, package marked `UNTRUSTED_OUTPUT` and flow falls back to manual review only.

### 4) Review feedback and scoring control loop

1. Admin reviewers can attach requirement labels (`TRUE_BLOCKER`, `TRAINABLE_GAP`, `NOISE`) per review requirement skill.
2. Matching supports role-family-aware scoring profiles (`generalist`, `engineering`, `data`, `product`, `operations`, `go_to_market`) with optional JSON overrides.
3. Escalation thresholds are profile-driven by default and can be globally overridden for controlled experiments.
4. A weekly drift check can evaluate acceptance/rejection/escalation and fairness-flag rates and open/resolve policy incidents (`WEEKLY_DRIFT` scope).

## Decision Summary Contract

- `RecommendationPackage.decision_summary` is the canonical signed rationale payload for Why Panel summary rendering.
- Required fields when policy requires summaries:
  - `paragraph`
  - `claim_refs`
  - `unknown_refs` (required when unknowns exist)
  - `policy_ref`
  - `summary_source`
  - `generated_at`
- Validation guardrails:
  - Claim refs must point to existing evidence claim IDs.
  - Unknown refs must point to existing unknown IDs.
  - Summary text must mention uncertainty when unknowns exist.
  - Prohibited protected-trait language is rejected.
- UI fallback behavior:
  - Trusted + signed summary present: render signed summary with source/provenance.
  - Legacy trusted package without signed summary: render deterministic derived summary with `derived_legacy`.
  - Untrusted package: render deterministic `derived_untrusted` summary and force manual review path.

## Why Panel Experimentation

- Admin pages emit Why Panel summary experiment metadata via `data-why-summary-*` attributes.
- Telemetry events:
  - `variant_exposed` when the summary experiment variant is shown.
  - `variant_converted` and `task_completed` on review decision actions.
- Analytics aggregation is available through existing admin UI analytics endpoints:
  - `GET /api/admin/ui-analytics/funnels`
  - `GET /api/admin/ui-analytics/paths`
- The experiment is deterministic by stable bucket assignment and supports cohort rollouts.

## Invariants

- UI must not treat unverified recommendation output as trusted decision state.
- Every governed review/approval/closure record carries constitution version and hash.
- Every screening run is traceable via screening id + trace id + audit events.
- Failures in trust checks or degraded fairness certainty cannot trigger auto-reject paths.
- Constitution authority remains read-only from orchestrator perspective (GET-only runtime contract).

## Storage Model

- `orchestrator.db`: transactional app state, reviews, approvals, applications, audit chain, closure events.
- `constitution.db` (monorepo runtime): constitution artifacts, keys, signed envelope archive, constitution audit chain.
- Docker named volume `orchestrator_data` isolates orchestrator DB from microservices.

## Operational Baseline

- Local startup via `make up` brings the full stack from the monorepo compose file.
- Docker compose healthchecks gate service readiness to reduce startup race conditions.
- Reset/seed scripts provide deterministic local initialization for both DBs.
