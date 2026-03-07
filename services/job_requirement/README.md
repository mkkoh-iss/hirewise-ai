# Job Requirement Service

## Responsibility

- Extract structured job requirements from free-form job descriptions.
- Produce review metadata alongside normalized requirement payloads.
- Enforce the shared GPT runtime contract used across screening services.

## Local Development

1. Create and activate a virtual environment.
2. Install the shared repo dependencies:

   ```bash
   uv sync --frozen --all-extras --group dev
   ```

3. Optional observability extras when testing MLflow-specific paths:

   ```bash
   uv sync --frozen --extra job-requirement-observability
   ```

4. Run the focused tests:

   ```bash
   uv run --frozen pytest tests/test_job_requirement_agent.py tests/test_job_requirement_llm.py -q
   ```

## Notes

- MLflow is optional and only active when `ENABLE_MLFLOW=1`.
- LangSmith is optional and only active when tracing is explicitly enabled.
- `prompt_templates.py` and `PromptConfig` are the active prompt-versioning surfaces for this service.
