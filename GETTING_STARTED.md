# Getting Started

This guide is the quickest way to get HireWise-AI running locally, open the admin UI, and run the most useful tests for the current GPT-5.4 screening stack.

## What You Need

- macOS or Linux
- Python 3.11
- Docker and Docker Compose
- `curl`
- A valid `OPENAI_API_KEY` for live end-to-end runs
- Optional: `antiword` if you plan to test `.doc` resume parsing

## Quick Start

If you want the shortest successful path:

```bash
cd /Users/leonardwongly/Developer/hirewise-ai

python -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt

cp .env.local.example .env
```

Edit `.env` and set:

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

Then run:

```bash
make reset-orchestrator-db
make seed-dev-data
make up
```

Open:

- `http://localhost:8000/ui`
- `http://localhost:8000/ui/admin/screenings`
- `http://localhost:8000/ui/admin/reviews`

## 1. Environment Setup

### Create a Virtual Environment

```bash
cd /Users/leonardwongly/Developer/hirewise-ai
python -m venv .venv
source .venv/bin/activate
```

### Install Dependencies

```bash
pip install -r requirements.txt
```

### Verify Python Version

The repository expects Python 3.11.

```bash
make check-python
```

## 2. Configure Environment Variables

### Local Development Baseline

Copy the local-safe environment template:

```bash
cp .env.local.example .env
```

This template already sets the local defaults for:

- `OPENAI_MODEL=gpt-5.4-2026-03-05`
- `OPENAI_REASONING_EFFORT=xhigh`
- `OPENAI_EXACT_MODEL_REQUIRED=true`
- `OPENAI_ANALYSIS_STRICT=true`
- `DELIBERATION_V2_ENABLED=true`
- `DELIBERATION_V2_SHADOW_MODE=false`
- `DELIBERATION_V2_ENFORCE_DECISION=true`
- `SSE_AUDIT_DB_PATH=sse_audit.db`
- `INTERNAL_SERVICE_AUTH_TOKEN=local-dev-internal-token-0123456789`

You still need to provide:

```bash
OPENAI_API_KEY=your_real_openai_key
```

### Important Runtime Notes

- All evaluative agents use OpenAI GPT-5.4 only.
- If the model pin or reasoning effort is wrong, startup fails fast in strict mode.
- `SSE_AUDIT_DB_PATH` is now the only active env for the SSE audit database.
- `CONSTITUTION_DB_PATH` is no longer used by the runtime.

## 3. Reset and Seed Local Data

If you want the UI to start with useful jobs, candidates, and applications, reset and seed the local orchestrator DB:

```bash
make reset-orchestrator-db
make seed-dev-data
```

There is also a combined target:

```bash
make bootstrap-dev-data
```

## 4. Start the Stack

### Recommended

Use the Make target. It starts Docker Compose in detached mode and waits for SSE and orchestrator health:

```bash
make up
```

### Alternative

If you want the raw Docker command:

```bash
docker compose -f infra/docker-compose.yml up --build -d
```

### Stop the Stack

```bash
make down
```

## 5. Verify Health

After startup, check these endpoints:

```bash
curl http://localhost:8000/health
curl http://localhost:8102/health
```

Expected outcome:

- Orchestrator returns healthy
- SSE returns healthy

## 6. Open the UI

Main local URLs:

- Dashboard: `http://localhost:8000/ui`
- Admin alias: `http://localhost:8000/ui/admin`
- Admin jobs: `http://localhost:8000/ui/admin/jobs`
- Admin candidates: `http://localhost:8000/ui/admin/candidates`
- Admin screenings: `http://localhost:8000/ui/admin/screenings`
- Admin reviews: `http://localhost:8000/ui/admin/reviews`
- Candidate portal: `http://localhost:8000/ui/candidate`
- API docs: `http://localhost:8000/docs`

## 7. Run Tests

There are three useful test levels.

### A. Fast Targeted Regression Suite

This is the best first pass after pulling changes. It verifies:

- shared audit DB env handling
- recommendation package DB migrations
- orchestrator client behavior
- orchestrator API behavior
- screening task orchestration
- verifier bridge behavior
- SSE API behavior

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
  tests/test_recommendation_trust_shadow.py \
  tests/test_sse.py \
  -q
```

### B. Full Unit/Integration Suite

```bash
make test
```

Equivalent:

```bash
./.venv/bin/python -m pytest tests/
```

### C. Docker-Backed E2E Suite

This starts services and runs the browser-backed end-to-end tests:

```bash
make e2e
```

Equivalent:

```bash
PYTHON_BIN=./.venv/bin/python ./scripts/run_e2e.sh
```

## 8. Live End-to-End Smoke Test

If you want to verify the full GPT-backed screening path after the services are up, run:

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

Expected model/runtime markers:

- `analysis_engine` is `gpt-5.4`
- model is `gpt-5.4-2026-03-05`
- reasoning effort is `xhigh`

## 9. UI-First Validation Path

If you prefer validating from the UI instead of the API:

1. Seed local data:

```bash
make bootstrap-dev-data
```

2. Start the stack:

```bash
make up
```

3. Open:

- `http://localhost:8000/ui/admin/screenings`

4. Verify the following:

- jobs and seeded candidates are visible elsewhere in the admin UI
- screenings can be created or reviewed
- the pipeline progresses through job requirement, resume analysis, matching, fairness, explanation, deliberation, escalation, and completion
- the timeline updates without signed-envelope terminology
- review pages show verifier-backed package status

## 10. Helpful Commands

### Stream Service Logs

```bash
docker compose -f infra/docker-compose.yml logs -f orchestrator sse job-requirement resume-analysis matching fairness explanation escalation
```

### Inspect Only Orchestrator Logs

```bash
docker compose -f infra/docker-compose.yml logs -f orchestrator
```

### Rebuild from Scratch

If you want a clean local Docker reset:

```bash
docker compose -f infra/docker-compose.yml down -v
make reset-orchestrator-db
make seed-dev-data
make up
```

## 11. Troubleshooting

### Problem: services fail to start with model/runtime errors

Check your `.env` values:

```bash
OPENAI_MODEL=gpt-5.4-2026-03-05
OPENAI_REASONING_EFFORT=xhigh
OPENAI_EXACT_MODEL_REQUIRED=true
OPENAI_ANALYSIS_STRICT=true
```

### Problem: `/api/match` fails immediately

Common causes:

- missing `OPENAI_API_KEY`
- wrong model or reasoning effort
- Docker services not healthy yet
- invalid internal service token configuration

Check:

```bash
curl http://localhost:8000/health
curl http://localhost:8102/health
docker compose -f infra/docker-compose.yml logs -f orchestrator sse
```

### Problem: UI loads but there is no useful data

Seed local fixtures:

```bash
make bootstrap-dev-data
```

### Problem: tests use the wrong Python interpreter

Use the repo virtual environment explicitly:

```bash
PYTHON_BIN=./.venv/bin/python make test
```

## 12. Suggested Local Workflow

For day-to-day development:

1. `source .venv/bin/activate`
2. `./.venv/bin/python -m pytest tests/test_shared_db_config.py tests/test_orchestrator_db_recommendation_package_migration.py tests/test_orchestrator_api.py tests/test_screening_tasks.py -q`
3. `make up`
4. `curl http://localhost:8000/health`
5. Open `http://localhost:8000/ui/admin/screenings`

For a full validation pass before merging:

1. `make test`
2. `make e2e`
3. Live smoke request against `/api/match`

