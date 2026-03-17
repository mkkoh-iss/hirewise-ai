# Thesis Limitations — HireWise-AI

This document provides a candid assessment of the limitations of the
HireWise-AI system as presented in the master's thesis
*"Glass Box Multi-Agent Recruitment Enhancement System"*.
It is intended to be included directly in the thesis discussion chapter.

---

## 1. Fairness Detection

**Limitation:** The FairnessAgent's bias detection is entirely heuristic and
keyword-based.  It checks for word-boundary matches against a manually curated
list of prohibited criteria and proxy phrases.

**Consequences:**
- Novel forms of bias (paraphrased language, subtle implicature, counterfactual
  framing) will not be detected.
- There is no fine-tuned classifier for protected-attribute language.
- The proxy dictionary covers common Western bias patterns but is not
  culturally universal.
- False positive rate is unknown because no held-out annotated test set was used
  to calibrate.

**Future work:** Train or fine-tune a dedicated bias detection model (e.g.,
a fine-tuned BERT variant on the BIASBIOS or SEAT benchmarks).

---

## 2. LLM Non-Determinism and Reproducibility

**Limitation:** Several agents (JobRequirementAgent, ResumeAnalysisAgent,
ExplanationAgent) call GPT-4o to extract or generate structured outputs.  Even
with `temperature=0`, the responses are not guaranteed to be identical across
independent runs due to model updates, sampling non-determinism, and API
infrastructure variability.

**Consequences:**
- Evaluation results may differ between thesis submission and replication
  attempts.
- Prompt regression can silently change agent behaviour if OpenAI updates the
  model behind a version alias (e.g., `gpt-4o` vs `gpt-4o-2024-08-06`).

**Mitigations applied:**
- Model version pinned to `gpt-4o-2024-08-06` via `_DEFAULT_MODEL`.
- `LLM_LOGGING_ENABLED` flag captures all prompts and responses.

**Remaining gap:** Full reproducibility would require a deterministic
open-source LLM (e.g., Llama 3) run locally, which was out of scope for
this MVP.

---

## 3. Scalability

**Limitation:** The system uses SQLite as its audit log store and Redis as a
simple key-value cache.  The orchestrator is deployed as a single-process
FastAPI application.

**Consequences:**
- SQLite has a single-writer constraint, making horizontal scaling impossible
  without migration to PostgreSQL or another multi-writer RDBMS.
- There is no message broker for asynchronous job processing at scale; the
  current task queue is an in-process asyncio queue.
- Deployment is via Docker Compose only.  A production deployment would require
  Kubernetes with autoscaling configurations (see `KUBERNETES_DEPLOYMENT.md`
  for a draft, not yet production-validated).

**Future work:** Migrate the audit store to PostgreSQL, introduce a proper
task queue (Celery + Redis Streams or AWS SQS), and validate the Kubernetes
manifests under load.

---

## 4. Evaluation Dataset

**Limitation:** The benchmark dataset (`evaluation/dataset/benchmark.json`)
consists of 50 synthetic job-resume pairs authored by the thesis author, not
real recruiter-assessed resumes.

**Consequences:**
- Ground-truth `expert_fit_score` values and action labels are subjective
  and untested against inter-rater reliability.
- The dataset does not capture the full variance of real-world resumes
  (formatting diversity, domain specificity, multilingual content, OCR artefacts).
- There was no user study with practising recruiters to validate the quality
  of the generated explanations or the calibration of the scoring model.
- Dataset size (50) is small; statistical power of the Spearman correlation
  and action accuracy metrics is limited.

**Future work:** Collect a corpus of real (anonymised) application-decision
pairs from recruitment partners and compute inter-annotator agreement (Cohen's
κ) before reporting evaluation metrics.

---

## 5. Agent Definition and Architecture

**Limitation:** The eight processing units (job_requirement, resume_analysis,
matching, etc.) are more accurately described as *orchestrated pipeline stages*
rather than autonomous BDI (Belief-Desire-Intention) agents in the traditional
multi-agent systems sense.

**Consequences:**
- The orchestrator drives execution order deterministically (or via a simple
  LLM-based coordinator), not via autonomous self-scheduling.
- Agents do not maintain persistent beliefs, goals, or long-term memory across
  sessions; each run is stateless.
- The "agentic" framing is partially a design aspiration supported by the
  LangGraph integration, but the MVP does not expose the full autonomous
  decision-making loop that characterises classical BDI architectures.

**Note for examiners:** The term "agent" is used in the modern ML/LLM sense
(a component backed by an LLM that can use tools and produce structured
outputs), consistent with current industry usage (LangChain Agents, AutoGPT,
etc.).

---

## 6. Skill Matching

**Limitation:** Skill matching relies on exact token overlap after synonym
normalisation via a manually curated taxonomy (`shared/skill_taxonomy.py`).

**Consequences:**
- The taxonomy covers ~30 canonical skill groups.  Rare or domain-specific
  skills that are absent from the taxonomy will be compared by raw lowercase
  string equality, missing synonyms not in the dictionary.
- There is no embedding-based semantic similarity fallback.  Skills such as
  "Pandas" and "data manipulation" would not be matched even though they are
  semantically related.
- The taxonomy is English-language only; multilingual resumes may lose
  translation fidelity even after localisation.

**Future work:** Augment the taxonomy with a cosine-similarity fallback using
a sentence-transformer model (e.g., `all-MiniLM-L6-v2`) so that semantically
close but lexically different skill terms are still correctly matched.
