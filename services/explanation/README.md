# Explanation Service

## Responsibility

Builds human-readable explanation output constrained to computed signals from matching/fairness context.

## Entrypoint

- Module: `services.explanation.app:app`
- Default port: `8005`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- Optional OpenAI API integration for generation.

## Local Run

```bash
uvicorn services.explanation.app:app --host 0.0.0.0 --port 8005
```

