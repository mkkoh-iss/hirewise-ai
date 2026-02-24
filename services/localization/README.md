# Localization Service

## Responsibility

Detects source language and optionally translates resume/explanation text for consistent downstream scoring and presentation.

## Entrypoint

- Module: `services.localization.app:app`
- Default port: `8007`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- Optional OpenAI API access depending on translation mode.

## Local Run

```bash
uvicorn services.localization.app:app --host 0.0.0.0 --port 8007
```

