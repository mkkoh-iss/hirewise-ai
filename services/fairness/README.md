# Fairness Service

## Responsibility

Evaluates decision artifacts for fairness and policy-risk flags, returning pass/escalate style outputs.

## Entrypoint

- Module: `services.fairness.app:app`
- Default port: `8004`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- No downstream service dependencies.

## Local Run

```bash
uvicorn services.fairness.app:app --host 0.0.0.0 --port 8004
```

