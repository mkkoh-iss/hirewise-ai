# Escalation Service

## Responsibility

Produces escalation action guidance (accept/reject/escalate) and confidence based on pipeline artifacts.

## Entrypoint

- Module: `services.escalation.app:app`
- Default port: `8006`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- Optional OpenAI API integration for reasoning assist.

## Local Run

```bash
uvicorn services.escalation.app:app --host 0.0.0.0 --port 8006
```

