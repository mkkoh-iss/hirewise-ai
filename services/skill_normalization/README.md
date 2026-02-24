# Skill Normalization Service

## Responsibility

Normalizes raw extracted skills to canonical taxonomy labels and categories.

## Entrypoint

- Module: `services.skill_normalization.app:app`
- Default port: `8008`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- Optional taxonomy file/DB configured through environment variables.

## Local Run

```bash
uvicorn services.skill_normalization.app:app --host 0.0.0.0 --port 8008
```

