from fastapi.testclient import TestClient

from services.constitution_api.app import app


def test_constitution_current_and_key_lookup() -> None:
    with TestClient(app) as client:
        current = client.get("/constitution/current")
        assert current.status_code == 200
        payload = current.json()
        assert payload["version"]
        assert payload["hash"]
        compatibility = payload["artifact"]["compatibility"]
        assert compatibility["decision_summary_required"] is True
        assert "decision_summary" in compatibility["required_recommendation_fields"]

        key = client.get("/keys/sse-ed25519-v1")
        assert key.status_code == 200
        assert key.json()["algorithm"] == "Ed25519"
