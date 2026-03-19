# Matching Service

## Responsibility

Computes candidate-job fit scores with component-level breakdowns and deterministic ranking signals.

## Entrypoint

- Module: `services.matching.app:app`
- Default port: `8003`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- No downstream service dependencies.

## Local Run

```bash
uvicorn services.matching.app:app --host 0.0.0.0 --port 8003
```

