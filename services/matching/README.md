# Matching Service

## Responsibility

Evaluates candidate-to-job merit fit using deterministic scoring and GPT-assisted assessment, producing a matching score and structured review.

## Entrypoint

- Module: `services.matching.app:app`
- Default port: `8003`

## Endpoints

- `GET /health`
- `POST /run`
- `GET /prefs`
- `POST /prefs`
- `GET /metrics`

## Dependencies

- Redis (preference storage and ranking cache)
- OpenAI API (GPT matching assessment)

## Local Run

```bash
uvicorn services.matching.app:app --host 0.0.0.0 --port 8003
```
