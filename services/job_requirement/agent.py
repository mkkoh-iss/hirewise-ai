"""Job Requirement Interpretation Agent."""
from typing import Dict, Any, List, Optional, Tuple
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
                    # Keep heuristic structure when the model does not return valid JSON
                    if self.strict_mode:
                        raise RuntimeError("STRICT_AGENT_MODE enabled: LLM returned raw_text only")
                    return self._heuristic_parse(prompt)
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
        """A simple parser that re-uses rule-based logic to create a model-like dict."""
        # Extract title/description from prompt by last occurrences
        m = re.search(r"Job Title: (.*)\nJob Description: (.*)$", prompt, re.DOTALL)
        title = ""
        description = ""
        if m:
            title = m.group(1).strip()
            description = m.group(2).strip()

        # Skills
        mandatory, preferred = self._extract_requirements(description)
        experience = self._infer_experience_level(description, title=title)

        return {
            "position": title,
            "mandatory_skills": mandatory,
            "preferred_skills": preferred,
            "experience_level": experience,
            "summary": self._summarize_text(description),
        }

    def _merge_and_validate(self, model_output: Dict[str, Any], job_desc: JobDescription) -> JobRequirementResult:
        """Ensure output meets the `JobRequirementResult` schema and fill any missing fields.

        Also prioritize explicit fields found on `JobDescription` where applicable.
        """
        data = {
            "position": model_output.get("position", job_desc.title),
            "mandatory_skills": model_output.get("mandatory_skills", []),
            "preferred_skills": model_output.get("preferred_skills", []),
            "experience_level": model_output.get("experience_level", "mid-level"),
            "summary": model_output.get("summary") or self._summarize_text(job_desc.description),
        }

        # If the incoming JobDescription already supplied mandatory/preferred lists, merge them.
        if job_desc.mandatory_skills:
            data["mandatory_skills"] = data["mandatory_skills"] + job_desc.mandatory_skills
        if job_desc.preferred_skills:
            data["preferred_skills"] = data["preferred_skills"] + job_desc.preferred_skills

        data["mandatory_skills"] = self._normalize_skill_list(data["mandatory_skills"])
        data["preferred_skills"] = self._normalize_skill_list(data["preferred_skills"])
        data["experience_level"] = self._normalize_experience_level(data["experience_level"])

        return JobRequirementResult(**data)

    def _infer_experience_level(self, description: str, title: str = "") -> str:
        text = (title + " " + description).lower()
        if "senior" in text or "lead" in text or "principal" in text:
            return "senior"
        if "junior" in text or "entry" in text or "graduate" in text:
            return "junior"
        return "mid-level"

    def _extract_requirements(self, description: str) -> Tuple[List[str], List[str]]:
        lines = self._split_lines(description)
        mandatory: List[str] = []
        preferred: List[str] = []
        current_section = None

        for line in lines:
            section = self._section_from_header(line)
            if section:
                current_section = section
                continue

            bucket = self._bucket_for_line(line, current_section)
            if not bucket:
                continue

            if self._has_mixed_signals(line):
                for segment in self._split_mixed_line(line):
                    segment_bucket = self._bucket_for_line(segment, current_section)
                    if not segment_bucket:
                        continue
                    phrases = self._split_skill_phrases(segment)
                    if segment_bucket == "preferred":
                        preferred.extend(phrases)
                    else:
                        mandatory.extend(phrases)
            else:
                phrases = self._split_skill_phrases(line)
                if bucket == "preferred":
                    preferred.extend(phrases)
                else:
                    mandatory.extend(phrases)

        return self._normalize_skill_list(mandatory), self._normalize_skill_list(preferred)

    def _split_lines(self, text: str) -> List[str]:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            return lines
        return [line.strip() for line in re.split(r"(?<=[.!?])\s+", text) if line.strip()]

    def _section_from_header(self, line: str) -> Optional[str]:
        cleaned = re.sub(r"[:\-]+$", "", line.strip()).lower()
        if len(cleaned.split()) > 4:
            return None
        if cleaned in {
            "requirements",
            "qualifications",
            "minimum qualifications",
            "required qualifications",
            "basic qualifications",
            "must have",
            "must-haves",
        }:
            return "mandatory"
        if cleaned in {
            "preferred qualifications",
            "preferred",
            "nice to have",
            "nice-to-have",
            "bonus",
            "desired",
            "plus",
        }:
            return "preferred"
        return None

    def _bucket_for_line(self, line: str, current_section: Optional[str]) -> Optional[str]:
        lower = line.lower()
        if re.search(r"\b(preferred|nice to have|nice-to-have|bonus|plus|desired)\b", lower):
            return "preferred"
        if re.search(r"\b(must|required|minimum|need to|essential|familiar with|experience with|knowledge of)\b", lower):
            return "mandatory"
        if current_section:
            return current_section
        if self._is_bullet_line(line) and self._looks_like_requirement(lower):
            return "mandatory"
        return None

    def _is_bullet_line(self, line: str) -> bool:
        return bool(re.match(r"^\s*(?:[-*]|\d+[.)])\s+", line))

    def _looks_like_requirement(self, line: str) -> bool:
        return bool(re.search(r"\b(experience|knowledge|proficiency|familiarity|familiar|ability|hands-on|expertise|proficient|solid|strong|working knowledge)\b", line))

    def _split_skill_phrases(self, line: str) -> List[str]:
        cleaned = re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", line).strip()
        cleaned = re.sub(
            r"\b(must have|required|preferred|nice to have|nice-to-have|bonus|plus|desired|experience with|experience in|knowledge of|familiar with|ability to)\b",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        parts = re.split(r",|;|/|\\|\band\b|\bor\b", cleaned, flags=re.IGNORECASE)
        phrases: List[str] = []
        for part in parts:
            value = re.sub(r"\s+", " ", part).strip(" .:")
            value = re.sub(r"\b(minimum|years?|plus)\b.*$", "", value, flags=re.IGNORECASE).strip()
            value = re.sub(r"\bexperience\b$", "", value, flags=re.IGNORECASE).strip()
            if not value:
                continue
            if len(value.split()) > 6:
                continue
            if self._is_generic_phrase(value):
                continue
            phrases.append(value)
        return phrases

    def _has_mixed_signals(self, line: str) -> bool:
        lower = line.lower()
        has_preferred = bool(re.search(r"\b(preferred|nice to have|nice-to-have|bonus|plus|desired)\b", lower))
        has_mandatory = bool(re.search(r"\b(must|required|minimum|need to|essential|familiar with|experience with|knowledge of)\b", lower))
        return has_preferred and has_mandatory

    def _split_mixed_line(self, line: str) -> List[str]:
        parts = re.split(r"(?i)\b(preferred|nice to have|nice-to-have|bonus|plus|desired)\b", line)
        if len(parts) <= 1:
            return [line]
        rebuilt: List[str] = []
        it = iter(parts)
        first = next(it, "")
        if first.strip():
            rebuilt.append(first)
        for cue in it:
            segment = next(it, "")
            rebuilt.append(f"{cue} {segment}".strip())
        return [seg for seg in rebuilt if seg.strip()]

    def _is_generic_phrase(self, phrase: str) -> bool:
        tokens = {t.strip().lower() for t in re.split(r"\s+", phrase) if t.strip()}
        if not tokens:
            return True
        stop = {"experience", "skills", "skill", "knowledge", "ability", "familiarity", "understanding"}
        return tokens.issubset(stop)

    def _normalize_skill_list(self, items: List[str]) -> List[str]:
        if items is None:
            return []
        if isinstance(items, str):
            items = [items]
        cleaned: List[str] = []
        seen = set()
        for item in items or []:
            if not isinstance(item, str):
                continue
            value = re.sub(r"\s+", " ", item).strip()
            if not value:
                continue
            key = value.lower()
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(value)
        return cleaned

    def _normalize_experience_level(self, value: str) -> str:
        if not isinstance(value, str):
            return "mid-level"
        text = value.strip().lower()
        if any(k in text for k in ["senior", "lead", "principal", "staff"]):
            return "senior"
        if any(k in text for k in ["junior", "entry", "graduate", "intern"]):
            return "junior"
        return "mid-level"

    def _summarize_text(self, text: str) -> str:
        text = text.strip()
        if not text:
            return ""
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        summary = " ".join(sentences[:2]) if sentences else text
        if len(summary) > 240:
            summary = summary[:237].rstrip() + "..."
        return summary

