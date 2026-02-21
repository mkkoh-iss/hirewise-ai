# HireWise-AI Summary

## What it is
HireWise-AI is an MVP, multi-agent recruitment screening system that improves resume screening and candidate-job matching with explainable, fairness-aware decisions. It provides a transparent pipeline from job descriptions and resumes to an accept/reject/escalate recommendation.

## Who it is for
Recruiters and hiring teams making early-stage candidate screening decisions.

## What it does
- Extracts structured job requirements (mandatory and preferred skills, experience level) from job descriptions.
- Builds candidate profiles from resumes with extracted skills, experience summaries, and proficiency hints.
- Computes match scores and matched-skill evidence with a reasoning trace.
- Runs fairness checks for protected-criteria indicators and bias heuristics.
- Generates human-readable explanations and key points for each decision.
- Issues ACCEPT/REJECT/ESCALATE recommendations and logs audit traces to SQLite.

## How it works
- Client calls Orchestrator FastAPI /api/match with job_description and resume (MatchingRequest).
- Orchestrator invokes eight HTTP microservices: job-requirement, localization, resume-analysis, skill_normalization, matching, fairness, explanation, escalation (default ports 8001-8008; Docker Compose wiring).
- Services share Pydantic schemas for StructuredJobRequirements, CandidateProfile, MatchingResponse, FairnessAudit, Explanation, and EscalationDecision.
- Orchestrator aggregates outputs into ScreeningResult, stores an audit trace in orchestrator.db, and returns the result.

## How to run
- python -m venv venv and source venv/bin/activate
- pip install -r requirements.txt
- cp .env.example .env (edit as needed)
- docker compose -f infra/docker-compose.yml up --build
- API available at http://localhost:8000 (docs at /docs)
