# Orchestrator Service

## Responsibility

`services/orchestrator` is the primary API/UI gateway. It orchestrates screening steps across internal microservices, enforces governance trust checks, and persists operational state in SQLite.

## Entrypoint

- Module: `services.orchestrator.app:app`
- Default port: `8000`

## Key Endpoints

- `GET /health`
- `POST /api/match`
- `POST /api/admin/recommendations/verify`
- `POST /api/admin/reviews/{review_id}/approve-level-1`
- `POST /api/admin/reviews/{review_id}/approve-level-2`

## Dependencies

- Internal services: job-requirement, resume-analysis, localization, skill-normalization, matching, fairness, explanation, escalation
- Constitution services: constitution-api, sse
- Data/queue: SQLite (`ORCHESTRATOR_DB_PATH`), Redis (`REDIS_URL`)

## Local Run

```bash
uvicorn services.orchestrator.app:app --host 0.0.0.0 --port 8000
```

