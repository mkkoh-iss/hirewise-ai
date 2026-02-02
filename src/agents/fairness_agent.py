"""Fairness Review Agent."""
from typing import Dict, Any, List
from src.agents.base import BaseAgent
from src.models.schemas import FairnessAudit


class FairnessAgent(BaseAgent):
    """Audits decisions for bias and fairness concerns."""
    
    def __init__(self):
        super().__init__(name="FairnessAgent")
        self.prohibited_criteria = [
            "age", "gender", "race", "ethnicity", "religion", 
            "disability", "marital status", "national origin"
        ]
    
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Audit matching decision for fairness and bias.
        
        Args:
            input_data: Contains matching_score and reasoning
            
        Returns:
            Dictionary with fairness audit results
        """
        matching_score = input_data.get("matching_score", {})
        reasoning = matching_score.get("reasoning", "")
        evidence = matching_score.get("evidence", [])
        score = matching_score.get("score", 0)
        
        # Check for bias indicators
        flags = self._check_for_bias(reasoning, evidence)
        bias_detected = len(flags) > 0
        
        # Determine recommendation
        recommendation = self._determine_recommendation(
            score, 
            bias_detected, 
            flags
        )
        
        fairness_audit = FairnessAudit(
            is_fair=not bias_detected,
            flags=flags,
            bias_detected=bias_detected,
            recommendation=recommendation
        )
        
        return {
            "fairness_audit": fairness_audit.model_dump(),
            "audit_passed": not bias_detected
        }
    
    def _check_for_bias(self, reasoning: str, evidence: List[str]) -> List[str]:
        """Check for potential bias indicators."""
        flags = []
        combined_text = (reasoning + " " + " ".join(evidence)).lower()
        
        # Check for prohibited criteria mentions
        for criterion in self.prohibited_criteria:
            if criterion in combined_text:
                flags.append(f"Potential reference to protected criterion: {criterion}")
        
        # Check for educational bias
        if "university prestige" in combined_text or "ivy league" in combined_text:
            flags.append("Potential educational prestige bias detected")
        
        # Check for employment gap discrimination
        if "employment gap" in combined_text or "gap in resume" in combined_text:
            flags.append("Potential employment gap discrimination detected")
        
        return flags
    
    def _determine_recommendation(self, score: float, bias_detected: bool, flags: List[str]) -> str:
        """Determine escalation recommendation."""
        if bias_detected:
            return "ESCALATE"
        
        if score >= 80:
            return "ACCEPT"
        elif score >= 60:
            return "ESCALATE"
        else:
            return "REJECT"
