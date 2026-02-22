"""Escalation Agent."""
import json
import os
from typing import Dict, Any, Optional, Tuple

from pydantic import ValidationError

from shared.base import BaseAgent
from shared.openai_client import (
    OpenAIError,
    create_model_response,
    extract_response_text,
    get_openai_client,
    get_openai_settings,
    safe_json_loads,
)
from shared.schemas import EscalationDecision


class EscalationAgent(BaseAgent):
    """Routes decisions: ACCEPT, REJECT, or ESCALATE for human review."""

    def __init__(self):
        super().__init__(name="EscalationAgent")
        self.accept_threshold = 80.0
        self.reject_threshold = 50.0
        self.strict_mode = os.getenv("STRICT_AGENT_MODE", "false").lower() in ("1", "true", "yes")

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        matching_score = input_data.get("matching_score", {})
        fairness_audit = input_data.get("fairness_audit", {})

        score = matching_score.get("score", 0)
        bias_detected = fairness_audit.get("bias_detected", False)
        fairness_recommendation = fairness_audit.get("recommendation", "ESCALATE")

        if not bias_detected:
            llm_decision = await self._generate_with_llm(matching_score, fairness_audit)
            if llm_decision is not None:
                return {
                    "escalation_decision": llm_decision.model_dump(),
                    "should_escalate": llm_decision.action == "ESCALATE",
                }
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation LLM failed")

        action, confidence, reason = self._determine_action(
            score,
            bias_detected,
            fairness_recommendation,
        )

        escalation_decision = EscalationDecision(
            action=action,
            confidence=confidence,
            reason=reason,
        )

        return {
            "escalation_decision": escalation_decision.model_dump(),
            "should_escalate": action == "ESCALATE",
        }

    async def _generate_with_llm(
        self,
        matching_score: Dict[str, Any],
        fairness_audit: Dict[str, Any],
    ) -> Optional[EscalationDecision]:
        client = get_openai_client()
        if client is None:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation requires OpenAI client")
            return None

        settings = get_openai_settings()
        system_prompt = (
            "You are an assistant that makes a hiring decision of ACCEPT, REJECT, or ESCALATE. "
            "Decision criteria based on matching score (0-100): "
            "- Score 80+: Likely ACCEPT (unless fairness issues) "
            "- Score 50-79: ESCALATE for human review "
            "- Score <50: Likely REJECT (unless exceptional circumstances) "
            "- Any fairness bias_detected=true: must explain why in reason "
            "Your 'reason' must accurately reflect the actual scores, not invent positive attributes that don't exist. "
            "Return only valid JSON matching the provided schema. Do not include extra keys."
        )

        user_payload = {
            "matching_score": matching_score,
            "fairness_audit": fairness_audit,
        }
        user_text = json.dumps(user_payload, ensure_ascii=True)
        if len(user_text) > 8000:
            user_text = user_text[:8000] + "...(truncated)"

        schema = {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["ACCEPT", "REJECT", "ESCALATE"]},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "reason": {"type": "string"},
            },
            "required": ["action", "confidence", "reason"],
            "additionalProperties": False,
        }

        try:
            response = await create_model_response(
                client=client,
                model=settings["model"],
                system_prompt=system_prompt,
                user_text=user_text,
                schema_name="escalation_decision",
                schema=schema,
                temperature=0.2,
                max_output_tokens=200,
            )
        except OpenAIError:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation OpenAI error")
            return None
        except Exception:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation error")
            return None

        raw_text = extract_response_text(response)
        if not raw_text:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation empty response")
            return None

        parsed = safe_json_loads(raw_text)
        if not parsed:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation invalid JSON")
            return None

        try:
            decision = EscalationDecision(**parsed)
        except ValidationError:
            if self.strict_mode:
                raise RuntimeError("STRICT_AGENT_MODE enabled: escalation schema validation failed")
            return None

        return decision

    def _determine_action(self, score: float, bias_detected: bool, fairness_rec: str) -> Tuple[str, float, str]:
        if bias_detected:
            return ("ESCALATE", 0.5, "Fairness concerns require human review")

        if fairness_rec == "ESCALATE":
            confidence = score / 100.0
            reason = f"Score {score:.1f}/100 falls in review range (50-80)"
            return ("ESCALATE", confidence, reason)

        if fairness_rec == "ACCEPT":
            confidence = min(score / 100.0, 0.95)
            reason = f"Strong match ({score:.1f}/100) with no fairness concerns"
            return ("ACCEPT", confidence, reason)

        if fairness_rec == "REJECT":
            confidence = 1.0 - (score / 100.0)
            reason = f"Insufficient match ({score:.1f}/100) against requirements"
            return ("REJECT", confidence, reason)

        return ("ESCALATE", 0.5, "Unable to determine clear recommendation")
