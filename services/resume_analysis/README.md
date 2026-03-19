# Resume Analysis Service

## Responsibility

Parses resume input into structured candidate profile signals used by matching and explanation steps.

## Entrypoint

- Module: `services.resume_analysis.app:app`
- Default port: `8002`

## Endpoints

- `GET /health`
- `POST /run`

## Dependencies

- No downstream service dependencies.

## Local Run

```bash
uvicorn services.resume_analysis.app:app --host 0.0.0.0 --port 8002
```

