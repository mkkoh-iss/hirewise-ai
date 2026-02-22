"""Localization and translation agent."""
from __future__ import annotations

import os
import re
from typing import Dict, Any, List, Tuple

from shared.base import BaseAgent
from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
)
from shared.schemas import LocalizationResult, Resume

_LANGUAGE_STOPWORDS: Dict[str, List[str]] = {
    "en": ["the", "and", "with", "for", "to", "in", "of", "on", "at", "from"],
    "es": ["el", "la", "los", "las", "y", "en", "de", "para", "con", "por"],
    "fr": ["le", "la", "les", "et", "de", "des", "pour", "avec", "en", "dans"],
    "de": ["der", "die", "das", "und", "mit", "fur", "von", "zu", "im", "auf"],
    "pt": ["o", "a", "os", "as", "e", "de", "para", "com", "em", "por"],
    "it": ["il", "la", "lo", "gli", "e", "di", "per", "con", "in", "su"],
}


class LocalizationAgent(BaseAgent):
    """Detects language and optionally translates text to a target language."""

    def __init__(self) -> None:
        super().__init__(name="LocalizationAgent")
        self._translation_mode = os.getenv("LOCALIZATION_TRANSLATION_MODE", "disabled").strip().lower()
        self._target_language = os.getenv("LOCALIZATION_TARGET_LANGUAGE", "en").strip().lower() or "en"
        self._max_chars = int(os.getenv("LOCALIZATION_MAX_CHARS", "12000"))
        self._detect_max_chars = int(os.getenv("LOCALIZATION_DETECT_MAX_CHARS", "5000"))
        self._max_output_tokens = int(os.getenv("LOCALIZATION_MAX_OUTPUT_TOKENS", "2000"))
        self.strict_mode = os.getenv("STRICT_AGENT_MODE", "false").lower() in ("1", "true", "yes")

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        resume = input_data.get("resume", input_data)
        if isinstance(resume, dict):
            resume = Resume(**resume)

        text = self._normalize_whitespace(resume.content or "")
        detect_sample = text[: self._detect_max_chars] if text else ""
        detected_language, confidence = self._detect_language(detect_sample)

        translation_applied = False
        translation_provider = "none"
        notes: List[str] = []
        normalized_text = text

        if detected_language == "unknown":
            if text and self.strict_mode:
                detected_language, confidence = await self._detect_language_with_llm(text)
                if detected_language == "unknown":
                    raise RuntimeError("STRICT_AGENT_MODE enabled: unable to detect language")
            else:
                notes.append("translation_skipped_unknown_language")
        elif detected_language != self._target_language and text:
            normalized_text, translation_applied, translation_provider = await self._translate_if_enabled(
                text, detected_language, notes
            )

        result = LocalizationResult(
            candidate_id=resume.candidate_id,
            detected_language=detected_language,
            confidence=confidence,
            normalized_text=normalized_text,
            translation_applied=translation_applied,
            translation_provider=translation_provider,
            notes=notes,
        )
        return {"localization_result": result.model_dump()}

    def _normalize_whitespace(self, text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.rstrip() for line in text.split("\n")]
        return "\n".join(lines).strip()

    def _tokenize(self, text: str) -> List[str]:
        return re.findall(r"[A-Za-z]+", text.lower())

    def _detect_language(self, text: str) -> Tuple[str, float]:
        tokens = self._tokenize(text)
        if not tokens:
            return "unknown", 0.0

        scores: Dict[str, int] = {}
        for lang, stopwords in _LANGUAGE_STOPWORDS.items():
            stopword_set = set(stopwords)
            scores[lang] = sum(1 for token in tokens if token in stopword_set)

        best_lang, best_hits = max(scores.items(), key=lambda item: item[1])
        if best_hits < 2:
            return "unknown", 0.0

        token_count = min(len(tokens), 40)
        confidence = min(1.0, best_hits / max(1, token_count))
        return best_lang, confidence

    async def _translate_if_enabled(
        self, text: str, source_language: str, notes: List[str]
    ) -> Tuple[str, bool, str]:
        if self._translation_mode != "openai":
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: translation disabled")
            notes.append("translation_disabled")
            return text, False, "none"

        if len(text) > self._max_chars:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: translation input too long")
            notes.append("translation_skipped_too_long")
            return text, False, "none"

        client = get_openai_client()
        if client is None:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: translation missing API key")
            notes.append("translation_missing_api_key")
            return text, False, "none"

        settings = get_openai_settings()
        model = os.getenv("LOCALIZATION_TRANSLATION_MODEL", settings["model"]).strip() or settings["model"]

        system_prompt = (
            "You translate resume text into the target language. "
            "Preserve formatting, line breaks, and bullet points. "
            "Keep names, emails, phone numbers, URLs, and proper nouns unchanged. "
            "Return only the translated text without commentary."
        )
        user_prompt = (
            f"Source language: {source_language}\n"
            f"Target language: {self._target_language}\n\n"
            f"Text:\n{text}"
        )

        try:
            response = await create_model_response(
                client=client,
                model=model,
                system_prompt=system_prompt,
                user_text=user_prompt,
                temperature=0.0,
                max_output_tokens=self._max_output_tokens,
            )
        except OpenAIError:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: translation OpenAI error")
            notes.append("translation_openai_error")
            return text, False, "none"
        except Exception:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: translation error")
            notes.append("translation_unexpected_error")
            return text, False, "none"

        translated = extract_response_text(response)
        if not translated:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: translation empty response")
            notes.append("translation_empty_response")
            return text, False, "none"

        return translated.strip(), True, "openai"

    async def _detect_language_with_llm(self, text: str) -> Tuple[str, float]:
        client = get_openai_client()
        if client is None:
            raise RuntimeError("STRICT_AGENT_MODE enabled: missing OpenAI client")

        settings = get_openai_settings()
        model = os.getenv("LOCALIZATION_TRANSLATION_MODEL", settings["model"]).strip() or settings["model"]

        schema = {
            "type": "object",
            "properties": {
                "language": {"type": "string"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            },
            "required": ["language", "confidence"],
            "additionalProperties": False,
        }

        system_prompt = (
            "Detect the language of the provided resume text. "
            "Return only JSON with fields: language (ISO 639-1 code) and confidence (0-1)."
        )

        response = await create_model_response(
            client=client,
            model=model,
            system_prompt=system_prompt,
            user_text=text[: self._detect_max_chars],
            schema_name="language_detection",
            schema=schema,
            temperature=0.0,
            max_output_tokens=80,
        )

        raw_text = extract_response_text(response)
        if not raw_text:
            return "unknown", 0.0

        parsed = safe_json_loads(raw_text)
        if not parsed:
            return "unknown", 0.0

        language = str(parsed.get("language", "unknown") or "unknown").strip().lower()
        try:
            confidence = float(parsed.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0

        if not language:
            language = "unknown"
        if confidence < 0:
            confidence = 0.0
        if confidence > 1:
            confidence = 1.0
        return language, confidence
