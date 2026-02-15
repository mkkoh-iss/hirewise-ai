# Job Requirement Agent (Service)

Overview
- Extracts structured job requirements from unstructured job descriptions
- Provides ambiguity detection and cultural-fit heuristics
- Designed to be LLM-driven with a safe rule-based fallback

Quick start (dev)
1. (Optional) Create a virtual environment and install packages:

   pip install -r services/job_requirement/dev-requirements.txt

2. Run tests:

   pytest -q

Optional integrations
- MLflow: install `mlflow` and set `ENABLE_MLFLOW=1` to enable experiment logging
- LangSmith: install `langsmith` and set `ENABLE_LANGSMITH=1` to enable traces

CI/Production notes
- Replace `_call_llm` in `agent.py` with your LLM implementation or client wrapper
- Implement a real `OrchestratorClient.publish_structured_jd` to push state into LangGraph
- Use `prompt_templates.py` and `PromptConfig` for prompt versioning and experiment tracking
