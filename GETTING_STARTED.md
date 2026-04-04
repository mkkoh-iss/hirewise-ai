# Getting Started

## 1. Purpose

This is the fastest path to get HireWise-AI running locally, open the UI, and validate the current GPT-5.4 screening stack.

Use this guide for local setup, startup, smoke checks, and test runs.
Use `README.md` for product background and `docs/` for deeper architecture details.

## 2. Prerequisites

- Python 3.11
- Docker and Docker Compose
- `curl`
- `OPENAI_API_KEY`
- Optional: `antiword` for `.doc` resume parsing
- `uv` for repo Make targets such as `make test`, `make reset-orchestrator-db`, and `make seed-dev-data`

If `uv` is missing:

```bash
pip install uv
```

## 3. Quick Start

```bash
cd /Users/leonardwongly/Developer/hirewise-ai

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.local.example .env
```

Keep or set these values in `.env`:

```bash
OPENAI_API_KEY=your_real_openai_key
OPENAI_MODEL=gpt-5.4-2026-03-05
OPENAI_REASONING_EFFORT=xhigh
OPENAI_EXACT_MODEL_REQUIRED=true
OPENAI_ANALYSIS_STRICT=true
DELIBERATION_V2_ENABLED=true
DELIBERATION_V2_SHADOW_MODE=false
DELIBERATION_V2_ENFORCE_DECISION=true
SSE_AUDIT_DB_PATH=sse_audit.db
INTERNAL_SERVICE_AUTH_TOKEN=local-dev-internal-token-0123456789
```

## 4. Reset and Seed Local Data

Reset the local orchestrator database and load deterministic fixtures:

```bash
make reset-orchestrator-db
make seed-dev-data
```

Combined option:

```bash
make bootstrap-dev-data
```

## 5. Start the Stack

Recommended:

```bash
make up
```

Raw Docker Compose alternative:

```bash
docker compose -f infra/docker-compose.yml up --build -d
```

`make up` already waits for SSE container health, orchestrator health, and orchestrator-to-SSE connectivity before returning success.

## 6. Verify Health

Orchestrator host health:

```bash
curl http://localhost:8000/health
```

SSE is an internal service in the default Docker Compose setup. `make up` already verifies SSE health and orchestrator-to-SSE connectivity for you. If you need an explicit SSE check on the Docker network, run it from the orchestrator container against `http://sse:8102/health`:

```bash
docker compose -f infra/docker-compose.yml exec -T orchestrator \
  python -c "import urllib.request; urllib.request.urlopen('http://sse:8102/health', timeout=3).read()"
```

## 7. Open the UI

Current local URLs:

- `http://localhost:8000/ui`
- `http://localhost:8000/ui/admin`
- `http://localhost:8000/ui/admin/jobs`
- `http://localhost:8000/ui/admin/candidates`
- `http://localhost:8000/ui/admin/screenings`
- `http://localhost:8000/ui/admin/reviews`
- `http://localhost:8000/docs`

## 8. Run Tests

### Targeted regression suite

Use this first. It validates the current patched runtime, orchestrator flow, verifier-backed package path, SSE behavior, and DB migrations.

```bash
./.venv/bin/python -m pytest \
  tests/test_shared_db_config.py \
  tests/test_orchestrator_db_recommendation_package_migration.py \
  tests/test_orchestrator_client.py \
  tests/test_orchestrator_api.py \
  tests/test_bias_incident_and_appeals.py \
  tests/test_dual_approval_workflow.py \
  tests/test_orchestrator_worker_perf.py \
  tests/test_screening_tasks.py \
  tests/test_recommendation_trust_dual_run.py \
  tests/test_sse.py \
  -q
```

### Full unit and integration suite

```bash
make test
```

### Docker-backed end-to-end suite

```bash
make e2e
```

## 9. Live Smoke Test

Run one end-to-end screening request against the orchestrator:

```bash
curl -X POST http://localhost:8000/api/match \
  -H "Content-Type: application/json" \
  -d '{
    "job_description": {
      "title": "Senior Python Developer",
      "description": "We are looking for a senior Python developer with experience in AWS and Docker. Must have Python and AWS. Preferred Kubernetes and React.",
      "mandatory_skills": ["Python", "AWS"],
      "preferred_skills": ["Kubernetes", "React"],
      "primary_skills": ["Python", "AWS"],
      "additional_skills": ["Kubernetes", "React"]
    },
    "resume": {
      "candidate_id": "cand_live_001",
      "content": "Senior Python developer with 8 years of experience. Strong in Python, AWS, Docker, and Kubernetes.",
      "skills": [],
      "experience_years": 8
    }
  }'
```

Check the response for:

- `action`
- `score`
- `reasoning_trace.analysis_engine`
- `reasoning_trace.sse_deliberation`
- `reasoning_trace.escalation_decision`
- `reasoning_trace.verifier_audit`

Expected runtime markers:

- `reasoning_trace.analysis_engine` is `gpt-5.4`
- model is `gpt-5.4-2026-03-05`
- reasoning effort is `xhigh`

## 10. UI-First Validation Path

Use this if you want to validate from the UI instead of starting with the API:

```bash
make bootstrap-dev-data
make up
```

Then open:

- `http://localhost:8000/ui/admin/screenings`

Validate that:

- seeded jobs and candidates are visible in the admin surfaces
- screenings are visible and reviewable
- the flow reflects job requirement, resume analysis, matching, fairness, explanation, deliberation, escalation, and completion
- screening and review pages reflect the current verifier-backed deliberation flow

## 11. Troubleshooting

### Missing `OPENAI_API_KEY`

Symptoms: `/api/match` fails, evaluative services degrade immediately, or the stack refuses to produce a live GPT-backed result.

Fix:

```bash
grep '^OPENAI_API_KEY=' .env
```

Add a real key if it is blank.

### Wrong model or reasoning effort values

Fix the strict runtime settings in `.env`:

```bash
OPENAI_MODEL=gpt-5.4-2026-03-05
OPENAI_REASONING_EFFORT=xhigh
OPENAI_EXACT_MODEL_REQUIRED=true
OPENAI_ANALYSIS_STRICT=true
```

### Services are not healthy yet

Check:

```bash
curl http://localhost:8000/health
docker compose -f infra/docker-compose.yml logs -f orchestrator sse
```

### UI is empty

Seed local data:

```bash
make bootstrap-dev-data
```

### Python interpreter mismatch

Check the local runtime:

```bash
make check-python
```

If needed, activate the repo virtual environment explicitly:

```bash
source .venv/bin/activate
```

## 12. Suggested Daily Workflow

Short path for local development:

```bash
source .venv/bin/activate
./.venv/bin/python -m pytest tests/test_shared_db_config.py tests/test_orchestrator_api.py tests/test_screening_tasks.py tests/test_sse.py -q
make up
curl http://localhost:8000/health
```

Then open:

- `http://localhost:8000/ui/admin/screenings`

Broader path before merge:

```bash
make test
make e2e
```

Optional final smoke check:

```bash
curl -X POST http://localhost:8000/api/match \
  -H "Content-Type: application/json" \
  -d '{
    "job_description": {
      "title": "Senior Python Developer",
      "description": "Must have Python and AWS. Preferred Kubernetes and React.",
      "mandatory_skills": ["Python", "AWS"],
      "preferred_skills": ["Kubernetes", "React"],
      "primary_skills": ["Python", "AWS"],
      "additional_skills": ["Kubernetes", "React"]
    },
    "resume": {
      "candidate_id": "cand_daily_001",
      "content": "Python developer with AWS and Kubernetes experience.",
      "skills": [],
      "experience_years": 8
    }
  }'
```
