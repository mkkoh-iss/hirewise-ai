"""Job Requirement Interpretation Agent."""
from typing import Dict, Any, List, Optional
import logging
import os
import re

from shared.base import BaseAgent
from shared.schemas import JobDescription
from .schemas import JobRequirementResult, PromptConfig
from .prompt_templates import build_prompt


logger = logging.getLogger(__name__)


class JobRequirementAgent(BaseAgent):
    """Extracts and structures job requirements from job descriptions.

    This implementation supports:
    - building prompt templates for LLM calls
    - ambiguity detection for vague phrases
    - fallback rule-based extraction for offline use
    - optional experiment tracking with MLflow and traces with LangSmith
    """

    def __init__(self, prompt_config: Optional[PromptConfig] = None):
        super().__init__(name="JobRequirementAgent")
        self.strict_mode = os.getenv("STRICT_AGENT_MODE", "false").lower() in ("1", "true", "yes")
        # Ensure we have a meaningful prompt template. Default to built-in template when not provided.
        from .prompt_templates import DEFAULT_PROMPT
        if prompt_config is None or not getattr(prompt_config, "template", "").strip():
            self.prompt_config = PromptConfig(template=DEFAULT_PROMPT, version=(prompt_config.version if prompt_config else "v1"))
        else:
            self.prompt_config = prompt_config

        # Optional integrations enabled by environment variables
        self.enable_mlflow = os.getenv("ENABLE_MLFLOW", "false").lower() in ("1", "true", "yes")
        self.enable_langsmith = os.getenv("ENABLE_LANGSMITH", "false").lower() in ("1", "true", "yes")

        # Lazy imports for optional deps
        self.mlflow = None
        self.langsmith = None
        if self.enable_mlflow:
            try:
                import mlflow

                self.mlflow = mlflow
            except Exception:
                logger.warning("MLflow requested but not available in environment")
                self.mlflow = None
        if self.enable_langsmith:
            try:
                import langsmith

                self.langsmith = langsmith
            except Exception:
                logger.warning("LangSmith requested but not available in environment")
                self.langsmith = None

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Main entrypoint for the agent.

        Accepts a dict with a `job_description` key containing either a dict or `JobDescription` model.
        Returns a dict containing `structured_job_requirements` and `original_jd`.
        """
        job_desc = input_data.get("job_description")
        if isinstance(job_desc, dict):
            job_desc = JobDescription(**job_desc)

        prompt = build_prompt(job_desc.title, job_desc.description, self.prompt_config.model_dump())

        # Track prompt experiment if MLflow enabled
        if self.mlflow:
            try:
                self.mlflow.start_run(run_name=f"jobreq_prompt_{self.prompt_config.version}")
                self.mlflow.log_param("prompt_version", self.prompt_config.version)
                self.mlflow.log_param("temperature", self.prompt_config.temperature)
            except Exception:
                logger.exception("Failed to log to MLflow")

        # Call the LLM (or fallback rule-based)
        model_response = await self._call_llm(prompt)

        # Basic validation / structure enforcement
        result = self._merge_and_validate(model_response, job_desc)

        # Optionally log traces to LangSmith if available (non-fatal)
        if self.langsmith:
            try:
                # This is a lightweight trace - adapt for real LangSmith usage
                self.langsmith.log({"agent": self.name, "prompt_version": self.prompt_config.version})
            except Exception:
                logger.exception("Failed to send trace to LangSmith")

        return {
            "structured_job_requirements": result.model_dump(),
            #"original_jd": job_desc.model_dump(),
        }

    async def _call_llm(self, prompt: str) -> Dict[str, Any]:
        """Pluggable LLM call.

        If `OPENAI_API_KEY` is present and the `openai` package is available this
        will call the Live LLM. Otherwise it falls back to the heuristic parser.
        """
        # Prefer a real LLM if the API key is configured
        if os.getenv("OPENAI_API_KEY"):
            try:
                from . import llm
                import asyncio

                # Run sync call in executor to avoid blocking the event loop
                loop = asyncio.get_running_loop()
                model_name = os.getenv("OPENAI_MODEL", "").strip() or None
                resp = await loop.run_in_executor(
                    None,
                    llm.call_openai,
                    prompt,
                    model_name,
                    self.prompt_config.temperature,
                    self.prompt_config.top_k,
                )

                # If the model returned raw_text instead of structured JSON, attempt to parse using heuristic
                if not isinstance(resp, dict):
                    if self.strict_mode:
                        raise RuntimeError("STRICT_AGENT_MODE enabled: LLM returned non-structured output")
                    return self._heuristic_parse(prompt)
                if "raw_text" in resp and len(resp) > 1:
                    # Keep raw_text but also keep heuristic structure
                    if self.strict_mode:
                        raise RuntimeError("STRICT_AGENT_MODE enabled: LLM returned raw_text only")
                    parsed = self._heuristic_parse(prompt)
                    parsed["metadata"]["raw_text"] = resp.get("raw_text")
                    return parsed
                if "raw_text" in resp and len(resp) == 1:
                    # Nothing structured was returned; fallback
                    if self.strict_mode:
                        raise RuntimeError("STRICT_AGENT_MODE enabled: LLM returned raw_text only")
                    return self._heuristic_parse(prompt)
                return resp
            except Exception:
                logger.exception("LLM call failed, falling back to heuristic parser")
                if self.strict_mode:
                    raise
                return self._heuristic_parse(prompt)

        if self.strict_mode:
            raise RuntimeError("STRICT_AGENT_MODE enabled: OPENAI_API_KEY is required")

        # Offline fallback
        return self._heuristic_parse(prompt)

    def _heuristic_parse(self, prompt: str) -> Dict[str, Any]:
        """A simple parser that re-uses prior rule-based logic to create a model-like dict.

        Also identifies ambiguous phrases for later clarification.
        """
        # Extract title/description from prompt by last occurrences
        m = re.search(r"Job Title: (.*)\nJob Description: (.*)$", prompt, re.DOTALL)
        title = ""
        description = ""
        if m:
            title = m.group(1).strip()
            description = m.group(2).strip()

        # Skills
        mandatory = self._extract_by_keywords(description, ["must have", "required", "essential"])
        preferred = self._extract_by_keywords(description, ["preferred", "nice to have", "bonus"])
        nice = self._extract_by_keywords(description, ["nice to have", "nice-to-have"]) or []

        experience = self._infer_experience_level(description, title=title)

        ambiguous = self._detect_ambiguous_phrases(description)

        cultural_fit = self._estimate_cultural_fit(description)

        return {
            "position": title,
            "mandatory_skills": list(set(mandatory)),
            "preferred_skills": list(set(preferred)),
            "nice_to_have": list(set(nice)),
            "experience_level": experience,
            "ambiguous_terms": ambiguous,
            "cultural_fit": cultural_fit,
            "summary": description[:200],
            "prompt_version": self.prompt_config.version,
            "metadata": {"heuristic": True, "title": title},
        }

    def _merge_and_validate(self, model_output: Dict[str, Any], job_desc: JobDescription) -> JobRequirementResult:
        """Ensure output meets the `JobRequirementResult` schema and fill any missing fields.

        Also prioritize explicit fields found on `JobDescription` where applicable.
        """
        data = {
            "position": model_output.get("position", job_desc.title),
            "mandatory_skills": model_output.get("mandatory_skills", []),
            "preferred_skills": model_output.get("preferred_skills", []),
            #"nice_to_have": model_output.get("nice_to_have", []),
            "experience_level": model_output.get("experience_level", "mid-level"),
            #"cultural_fit": model_output.get("cultural_fit", {}),
            "summary": model_output.get("summary",job_desc.description),
            #"ambiguous_terms": model_output.get("ambiguous_terms", []),
            #"prompt_version": model_output.get("prompt_version", self.prompt_config.version),
            #"metadata": model_output.get("metadata", {}),
        }

        # If the incoming JobDescription already supplied mandatory/preferred lists, merge them.
        if job_desc.mandatory_skills:
            data["mandatory_skills"] = list(set(data["mandatory_skills"] + job_desc.mandatory_skills))
        if job_desc.preferred_skills:
            data["preferred_skills"] = list(set(data["preferred_skills"] + job_desc.preferred_skills))

        return JobRequirementResult(**data)

    def _extract_by_keywords(self, text: str, keywords: List[str]) -> List[str]:
        """Return found skills from a small lexicon when keywords appear."""
        if not any(k in text.lower() for k in keywords):
            return []
        return self._extract_skills_from_text(text)

    def _extract_skills_from_text(self, text: str) -> List[str]:
        common_skills = [
            "python",
            "java",
            "javascript",
            "sql",
            "aws",
            "docker",
            "kubernetes",
            "react",
            "machine learning",
            "data science",
            "communication",
            "leadership",
            "project management",
            "excel",
        ]
        found = []
        text_lower = text.lower()
        for skill in common_skills:
            if skill in text_lower:
                found.append(skill)
        return found

    def _infer_experience_level(self, description: str, title: str = "") -> str:
        text = (title + " " + description).lower()
        if "senior" in text or "lead" in text or "principal" in text:
            return "senior"
        if "junior" in text or "entry" in text or "graduate" in text:
            return "junior"
        return "mid-level"

    def _detect_ambiguous_phrases(self, text: str) -> List[str]:
        """Detect vague/ambiguous phrases that should be escalated for clarification."""
        ambiguous_patterns = [
            r"good (communication|communication skills)",
            r"strong (communication|understanding|problem[- ]solving)",
            r"excellent",
            r"familiar with",
            r"experience with",
            r"able to",
            r"must be able",
            r"knowledge of",
        ]
        found = set()
        for pat in ambiguous_patterns:
            for m in re.finditer(pat, text, flags=re.IGNORECASE):
                found.add(m.group(0))
        return list(found)

    def _estimate_cultural_fit(self, text: str) -> Dict[str, float]:
        """Produce heuristic cultural-fit scores for a few axes based on keywords."""
        axes = {
            "teamwork": ["team", "collaborate", "collaboration"],
            "ownership": ["ownership", "own", "self-starter", "proactive"],
            "communication": ["communication", "communicate", "present"],
        }
        scores = {}
        text_lower = text.lower()
        for axis, keys in axes.items():
            score = 0.0
            for k in keys:
                if k in text_lower:
                    score += 0.5
            scores[axis] = min(1.0, score)
        return scores

