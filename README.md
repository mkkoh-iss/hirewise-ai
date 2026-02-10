# HireWise-AI: Glass Box Multi-Agent Recruitment Enhancement System

An MVP implementation of a transparent, multi-agent AI recruitment system designed to improve resume screening, candidate-job matching, and early-stage hiring decisions while emphasizing explainability, fairness, and accountability.

## 🎯 Project Overview

HireWise-AI addresses the limitations of traditional "Black Box" Applicant Tracking Systems (ATS) by providing:

- **Semantic Screening**: Matches candidates based on competencies, not just keywords
- **Transparency**: Every recommendation includes traceable evidence and clear reasoning
- **Fairness Controls**: Automated bias detection and escalation for edge cases
- **Explainability**: Chain-of-Thought reasoning and human-readable explanations
- **Human-in-the-Loop**: Critical decisions escalated for human review

## 🏗️ System Architecture

### Agent Ecosystem

The system comprises six specialized agents:

1. **Job Requirement Interpretation Agent**: Extracts mandatory vs. preferred skills from job descriptions
2. **Resume Analysis Agent**: Parses resumes and identifies skills, inferring proficiency levels
3. **Candidate Matching Agent**: Evaluates alignment with Chain-of-Thought scoring
4. **Fairness Review Agent**: Audits decisions for bias and protected criteria
5. **Explanation Agent**: Generates human-readable justifications
6. **Escalation Agent**: Routes decisions (ACCEPT/REJECT/ESCALATE)

### Workflow Stages

```
Job Description → Job Requirement Agent → Structured Requirements
                                                 ↓
Resume → Resume Analysis Agent → Candidate Profile
                                         ↓
                      Candidate Matching Agent → Match Score + CoT
                                         ↓
                      Fairness Review Agent → Audit Results
                                         ↓
                      Explanation Agent → Human-Readable Summary
                                         ↓
                      Escalation Agent → Final Decision (ACCEPT/REJECT/ESCALATE)
```

### Microservice Pipeline Diagram

```text
Client
  |
  v
Orchestrator (API Gateway)
  |
  +--> Job Requirement Service
  |       Input: JobDescription
  |       Output: StructuredJobRequirements
  |
  +--> Resume Analysis Service
  |       Input: Resume
  |       Output: CandidateProfile + redacted_resume
  |
  +--> Matching Service
  |       Input: CandidateProfile + StructuredJobRequirements
  |       Output: MatchingScore
  |
  +--> Fairness Service
  |       Input: MatchingScore
  |       Output: FairnessAudit
  |
  +--> Explanation Service
  |       Input: MatchingScore + FairnessAudit + CandidateProfile
  |       Output: Explanation
  |
  +--> Escalation Service
          Input: MatchingScore + FairnessAudit
          Output: EscalationDecision
```

### Service Interface Contracts (MVP)

| Service | Endpoint | Input | Output |
| --- | --- | --- | --- |
| Orchestrator | `POST /api/match` | `MatchingRequest` | `ScreeningResult` |
| Job Requirement | `POST /run` | `JobDescription` | `StructuredJobRequirements` |
| Resume Analysis | `POST /run` | `Resume` | `CandidateProfile`, `redacted_resume` |
| Matching | `POST /run` | `CandidateProfile`, `StructuredJobRequirements` | `MatchingScore` |
| Fairness | `POST /run` | `MatchingScore` | `FairnessAudit` |
| Explanation | `POST /run` | `MatchingScore`, `FairnessAudit`, `CandidateProfile` | `Explanation` |
| Escalation | `POST /run` | `MatchingScore`, `FairnessAudit` | `EscalationDecision` |

## 📁 Project Structure

```
hirewise-ai/
├── services/
│   ├── job_requirement/         # Job requirement microservice
│   ├── resume_analysis/         # Resume analysis microservice
│   ├── matching/                # Matching microservice
│   ├── fairness/                # Fairness microservice
│   ├── explanation/             # Explanation microservice
│   ├── escalation/              # Escalation microservice
│   └── orchestrator/            # Orchestrator service
├── shared/                      # Shared schemas and base classes
├── infra/
│   └── docker-compose.yml        # Local orchestration
├── main.py                       # Orchestrator entry point
├── requirements.txt              # Python dependencies
├── .env.example                  # Environment variables template
└── README.md                     # This file
```

## 🚀 Getting Started

### Prerequisites

- Python 3.8+
- pip or conda

### Installation

1. **Clone the repository**
   ```bash
   cd hirewise-ai
   ```

2. **Create virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure environment**
   ```bash
   cp .env.example .env
   # Edit .env with your configuration
   ```

### Running the Application (Microservices)

Run all services via Docker Compose:

```bash
docker compose -f infra/docker-compose.yml up --build
```

The Orchestrator API will be available at `http://localhost:8000`

- API Documentation: `http://localhost:8000/docs`
- Health: `http://localhost:8000/health`

### Example Usage

```bash
curl -X POST http://localhost:8000/api/match \
  -H "Content-Type: application/json" \
  -d '{
    "job_description": {
      "title": "Senior Python Developer",
      "description": "We are looking for a senior Python developer with experience in AWS and Docker. Must have: Python, AWS. Preferred: Kubernetes, React",
      "mandatory_skills": ["Python", "AWS"],
      "preferred_skills": ["Kubernetes", "React"]
    },
    "resume": {
      "candidate_id": "cand_001",
      "content": "Senior Python developer with 8 years of experience. Expert in Python, AWS, and Docker. Have worked with Kubernetes clusters.",
      "skills": [],
      "experience_years": 8.0
    }
  }'
```

## 📊 Response Format

```json
{
  "candidate_id": "cand_001",
  "job_id": "job_001",
  "action": "ACCEPT",
  "score": 95.0,
  "explanation": "Candidate is strongly recommended for interview. Matched critical skills: Python, AWS, Kubernetes, Docker. Overall compatibility score: 95.0/100.",
  "reasoning_trace": { ... },
  "should_escalate": false
}
```

## 🔑 Key Features

### 1. Chain-of-Thought Reasoning
Every matching decision includes explicit reasoning steps for auditability and explainability.

### 2. Fairness Auditing
Automated checks for:
- Protected criteria (age, gender, race, etc.)
- Educational prestige bias
- Employment gap discrimination

### 3. Escalation Framework
Cases are escalated to human review when:
- Fairness concerns are detected
- Match confidence is moderate (50-80%)
- Ambiguous or borderline matches

### 4. PII Redaction
Candidate data is anonymized before processing to ensure blind screening.

## 🧪 Testing

Run unit tests:

```bash
pytest tests/
```

## 🔁 CI / CD (GitHub Actions)

A CI workflow is included at `.github/workflows/ci.yml`. It runs linting (Black, Flake8), tests, builds the Job Requirement Docker image, and can push to Docker Hub when push credentials are configured.

Required repository secrets for CI/CD (add via GitHub Settings → Secrets):
- `OPENAI_API_KEY` — your LLM API key
- `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` — to push images to Docker Hub (optional)
- `ENABLE_MLFLOW`, `ENABLE_LANGSMITH` — set to `1` to enable those integrations
- `KUBE_CONFIG` — optional kubeconfig for staging deploys

The CI will create a `.env` file in the workspace using these secrets during the build job; **do not** check production secrets into the repository.

## 📈 Future Enhancements (Out of Scope for MVP)

- LangGraph-based orchestration with advanced state management
- LangSmith integration for comprehensive observability
- Vector store implementation (Pinecone/Weaviate)
- Production database (PostgreSQL)
- Kubernetes deployment
- Advanced LLM integration (OpenAI/Anthropic)
- Fine-tuned bias detection models
- Comprehensive audit logging and compliance reporting

## 👥 Project Team

- Andreas Tang
- Koh Min Kae
- Wong Li Ying Leonard
- Sim Ming Jie
- Toh Jia Hui

## 📝 License

[Add license information]

## 🤝 Contributing

[Add contribution guidelines]

## 📞 Support

[Add support information]
