# Hallucination Detection Tests

## Overview

These tests detect and prevent LLM hallucination issues where the explanation and escalation services generate misleading positive assessments despite low matching scores.

## Problem Context

**Issue discovered**: The explanation service generated text like "strong technical match" for a candidate with a 6/100 score (AI specialist evaluated for Java backend developer role). This is a classic LLM hallucination where the model fabricates positive attributes that contradict the actual data.

## Solution Implemented

### 1. Improved System Prompts

**Explanation Service** (`services/explanation/agent.py`):
- Added explicit guidance: "A score below 50 is NOT a 'strong match' or 'good fit'"
- Provided score thresholds: 0-30 poor, 30-60 weak, 60-80 moderate, 80+ strong
- Warned against fabricating positive assessments when scores are low

**Escalation Service** (`services/escalation/agent.py`):
- Added score-based decision criteria
- Score 80+: Likely ACCEPT (unless fairness issues)
- Score 50-79: ESCALATE for human review  
- Score <50: Likely REJECT (unless exceptional circumstances)
- Required accurate reflection of actual scores in reasoning

### 2. Comprehensive Test Suite

Added hallucination detection tests to `tests/test_agents.py`:

#### Core Tests

**`test_explanation_no_hallucination_low_score()`**
- Regression test for the 6/100 score hallucination issue
- Verifies no "strong match" or positive language for low scores
- Ensures rejection/negative language is present

**`test_escalation_no_hallucination_low_score()`**
- Verifies low scores result in REJECT action
- Ensures decision reasons don't fabricate positive attributes

**`test_explanation_llm_hallucination_prevention()`**
- Verifies the improved system prompt is being used
- Checks prompt contains hallucination prevention guidance

**Test Coverage**:
- Low scores (6/100, 12/100, 25/100) - should NOT have positive language
- Medium scores (55/100, 65/100) - should use cautious language
- High scores (85/100, 88/100) - can appropriately use positive language
- Score-decision alignment across all ranges

## Running the Tests

### Local Execution

```bash
# Run all hallucination tests
pytest tests/test_agents.py::test_explanation_no_hallucination_low_score -v
pytest tests/test_agents.py::test_escalation_no_hallucination_low_score -v
pytest tests/test_agents.py::test_explanation_llm_hallucination_prevention -v

# Run all agent tests including hallucination detection
pytest tests/test_agents.py -v

# Run with coverage
pytest tests/test_agents.py --cov=services.explanation --cov=services.escalation -v
```

### CI/CD Integration

These tests are part of the standard test suite and will run automatically in CI/CD pipelines:

```bash
# In GitHub Actions or other CI
pytest tests/ -v --tb=short
```

## Test Expectations

### ✅ Tests Should PASS When:
- Low scores (< 30) generate rejection/negative language
- Medium scores (50-75) use cautious, not strongly positive language
- High scores (80+) can use positive language appropriately
- System prompts include hallucination prevention guidance
- Decisions align with score ranges (REJECT < 50, ESCALATE 50-79, ACCEPT 80+)

### 🚨 Tests Should FAIL When:
- Low scores generate "strong match" or "highly qualified" language
- Decision reasons fabricate positive attributes not supported by data
- System prompts missing hallucination prevention guidance
- Decisions don't align with actual scores

## False Positives / Maintenance

The tests use specific phrase detection. If legitimate use cases arise where the phrases need adjustment:

1. Review the specific test case and score
2. Ensure the LLM is not actually hallucinating
3. Update the `hallucination_phrases` list if needed
4. Document why the change is legitimate

## Integration With Other Tests

These hallucination tests complement:
- `test_agents.py` - Basic agent functionality
- `test_orchestration.py` - End-to-end screening workflows
- `test_milestone4_decision_intelligence.py` - Decision quality validation

## Monitoring in Production

While tests prevent regressions, also monitor:
- Explanation summaries for low-scoring candidates
- Escalation decisions where action doesn't match score range
- User feedback about misleading assessments

Log samples of low-score explanations periodically for manual review.

## Future Enhancements

Potential improvements:
1. Add automated semantic similarity checks (explanation vs. actual scores)
2. Implement confidence calibration metrics
3. Add adversarial test cases with edge conditions
4. Monitor LLM prompt effectiveness over time with different models
5. A/B test different prompt formulations

## References

- Issue: "strong technical match" generated for 6/100 score
- Fixed: February 22, 2026
- Related files:
  - `services/explanation/agent.py`
  - `services/escalation/agent.py`
  - `tests/test_agents.py`
  - `tests/test_explanation_hallucination.py` (standalone test file)
