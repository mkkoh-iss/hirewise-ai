import base64
import json

from fastapi.testclient import TestClient

from services.constitution_api.app import app as constitution_app
from services.sse.app import app as sse_app
from services.sse.deliberation import build_recommendation as build_recommendation_impl


def _build_request() -> dict:
    with TestClient(constitution_app) as constitution_client:
        current = constitution_client.get("/constitution/current").json()

    return {
        "job_package": {
            "job_id": 1,
            "job_family": "engineering",
            "stage": "application",
            "requirements": {"mandatory_skills": ["python", "fastapi"], "preferred_skills": ["sql"]},
            "role_success_profile": {"impact": "high"},
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        "candidate_package": {
            "candidate_id": "cand-1",
            "resume_artifacts": [{"text": "Python FastAPI coaching experience mentoring teams"}],
            "portfolio_links": ["https://example.com"],
            "application_metadata": {},
            "stage_inputs": {},
        },
        "evaluation_context": {
            "constitution_version": current["version"],
            "constitution_hash": current["hash"],
            "sse_version": "1.0.0",
            "config_hash": "a" * 64,
            "feature_flags": {"group_blind": True},
            "jurisdiction": "US",
        },
    }


def test_evaluate_and_replay_deterministic() -> None:
    with TestClient(sse_app) as client:
        payload = _build_request()

        first = client.post("/sse/evaluate", json=payload)
        assert first.status_code == 200
        envelope = first.json()["envelope"]

        package_bytes = base64.b64decode(envelope["package_bytes"])
        package = json.loads(package_bytes.decode("utf-8"))
        assert package["decision"] in {"ACCEPT", "REJECT", "ESCALATE"}
        assert "decision_summary" in package
        assert package["decision_summary"]["paragraph"]
        assert package["decision_summary"]["summary_source"] == "signed_deterministic"
        assert "debate_transcript" in package
        transcript = package["debate_transcript"]
        assert transcript["challenge_minimum_satisfied"] is True
        assert len(transcript["independent_claims"]) == 8
        # Two deterministic challenges per agent in round 2.
        assert len(transcript["challenges"]) == 16
        assert len(transcript["rebuttals"]) == 16

        replay = client.post("/sse/replay", json={**payload, "expected_envelope": envelope})
        assert replay.status_code == 200
        assert replay.json()["diff"]["matches_expected"] is True


def test_buzzword_penalty_only_affects_confidence_not_merit_reject_path() -> None:
    with TestClient(constitution_app) as constitution_client:
        current = constitution_client.get("/constitution/current").json()

    payload = {
        "job_package": {
            "job_id": 2,
            "job_family": "engineering",
            "stage": "application",
            "requirements": {"mandatory_skills": ["python"], "preferred_skills": ["fastapi"]},
            "role_success_profile": {"impact": "high"},
            "created_at": "2026-02-22T00:00:00+00:00",
        },
        "candidate_package": {
            "candidate_id": "cand-buzzword-1",
            "resume_artifacts": [
                {
                    "text": (
                        "Python FastAPI engineer with delivery experience. "
                        "Results-driven innovative ninja guru disruptive synergy world-class leader."
                    )
                }
            ],
            "portfolio_links": ["https://example.com/portfolio"],
            "application_metadata": {},
            "stage_inputs": {},
        },
        "evaluation_context": {
            "constitution_version": current["version"],
            "constitution_hash": current["hash"],
            "sse_version": "1.0.0",
            "config_hash": "b" * 64,
            "feature_flags": {"group_blind": True},
            "jurisdiction": "US",
        },
    }

    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=payload)
        assert response.status_code == 200
        envelope = response.json()["envelope"]
        package = json.loads(base64.b64decode(envelope["package_bytes"]).decode("utf-8"))
        scores = package["score_components"]
        assert float(scores["buzzword_penalty"]) > 0.0
        assert float(scores["merit_score"]) > 0.0
        # Buzzwords alone cannot trigger outright reject when merit is positive.
        assert package["decision"] in {"ACCEPT", "ESCALATE"}


def test_evaluate_rejects_invalid_decision_summary(monkeypatch) -> None:
    payload = _build_request()

    def _invalid_summary_builder(*, job_package, candidate_package, constitution_hash, policy):
        recommendation = build_recommendation_impl(
            job_package=job_package,
            candidate_package=candidate_package,
            constitution_hash=constitution_hash,
            policy=policy,
        )
        summary = recommendation.decision_summary.model_copy(
            update={
                "paragraph": "Decision ESCALATE is final.",
                "claim_refs": [],
                "unknown_refs": [],
            }
        )
        return recommendation.model_copy(update={"decision_summary": summary})

    monkeypatch.setattr("services.sse.app.build_recommendation", _invalid_summary_builder)

    with TestClient(sse_app) as client:
        response = client.post("/sse/evaluate", json=payload)
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["error_code"] == "CONSTITUTION_VALIDATION_FAILED"
        violations = detail["violations"]
        assert "decision_summary_claim_refs_missing" in violations
        assert "decision_summary_unknown_refs_missing" in violations
