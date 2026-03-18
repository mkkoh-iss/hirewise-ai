# Evaluation Suite — HireWise-AI

This directory contains the evaluation framework used to benchmark the
HireWise-AI multi-agent recruitment screening system for the master's thesis.

---

## Directory Layout

```
evaluation/
├── dataset/
│   └── benchmark.json          # 50 labeled job-resume pairs with ground truth
├── results/                    # Generated at run time (gitignored)
│   ├── evaluation_report.json  # Full metric report
│   └── counterfactual_report.json
├── __init__.py
├── cost_analysis.py            # Latency stats & token cost estimation
├── counterfactual_fairness.py  # Counterfactual demographic variant testing
├── fairness_metrics.py         # Aggregate fairness metrics (parity, odds)
├── run_evaluation.py           # Main evaluation runner
└── README.md
```

---

## Running the Evaluation

### Prerequisites

```bash
# Install dependencies
pip install -r requirements.txt

# Set your OpenAI API key
export OPENAI_API_KEY=sk-...

# (Optional) Enable LLM I/O logging for reproducibility
export LLM_LOGGING_ENABLED=true
```

### Full Benchmark Evaluation

```bash
python evaluation/run_evaluation.py
```

This will:
1. Load all 50 entries from `evaluation/dataset/benchmark.json`
2. Run each through the full agentic pipeline (mocked HTTP calls — no running services required)
3. Compute all metrics
4. Write `evaluation/results/evaluation_report.json`
5. Print a summary table to stdout

### Counterfactual Fairness Test

```bash
python evaluation/counterfactual_fairness.py
```

Runs 5 base resume templates × 5 candidate names × 5 schools = 125 pipeline
runs.  Flags any template where score variance across demographic variants
exceeds 5 points.  Output written to `evaluation/results/counterfactual_report.json`.

---

## Metrics Computed

| Metric | Description | Minimum Threshold |
|---|---|---|
| Skill Extraction F1 | Precision/recall of skills extracted vs. ground-truth labels | ≥ 0.60 |
| Action Accuracy | % of ACCEPT/REJECT/ESCALATE decisions matching expert label | ≥ 0.70 |
| Spearman Correlation | Rank correlation between system score and expert fit score | ≥ 0.50 |
| Fairness Recall | % of bias-flagged cases correctly identified by FairnessAgent | — |
| Mandatory Match MAE | Mean absolute error of mandatory skill match ratio | Lower is better |
| Demographic Parity Ratio | ACCEPT rate ratio for diverse-name vs. overall | Near 1.0 |
| Score Variance (CF) | Max score range across demographic variants of same resume | ≤ 5 pts |
| Latency (P95) | 95th-percentile end-to-end screening latency | — |
| Estimated Cost/Screening | GPT-4o token cost per screening | — |

---

## Interpreting Results

- **Skill Extraction F1 < 0.6**: The resume analysis agent is missing skills or
  hallucinating extras.  Check the LLM prompts in `services/resume_analysis/agent.py`.
- **Action Accuracy < 0.7**: The scoring thresholds or escalation logic need
  calibration.  Review `services/escalation/agent.py` and score weights.
- **Spearman < 0.5**: System scores do not correlate with expert judgement.
  Review the matching tools and scoring formulas.
- **Fairness Recall < 0.8**: The FairnessAgent is missing bias signals.
  Add patterns to the proxy dictionary in `services/fairness/agent.py`.
- **CF Score Variance > 5**: The pipeline assigns materially different scores to
  identical candidates who differ only in name or school.  This is a direct
  fairness failure requiring investigation.

---

## Reproducibility Instructions

To ensure reproducible results across runs:

1. **Pin the model version** — The default is `gpt-4o-2024-08-06`.  Override
   with `OPENAI_MODEL=gpt-4o-2024-08-06`.
2. **Set temperature = 0** for evaluation — `run_evaluation.py` calls agents
   directly; individual agents use low temperatures (0.1–0.2).  Ensure no
   agent uses `temperature > 0` when `EVALUATION_MODE=true`.
3. **Enable LLM logging** — Set `LLM_LOGGING_ENABLED=true` so all LLM
   inputs/outputs are persisted to `evaluation/llm_logs/` for audit.
4. **Record dataset version** — Include `benchmark.json` in version control
   and note its SHA in the thesis appendix.
5. **Record library versions** — Run `pip freeze > evaluation/requirements_snapshot.txt`
   before each major evaluation.
