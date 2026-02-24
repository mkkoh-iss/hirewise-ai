from fastapi.testclient import TestClient

from services.verifier.app import app


def test_verifier_endpoints() -> None:
    with TestClient(app) as client:
        run = client.get("/verifier/run")
        assert run.status_code == 200
        assert "ok" in run.json()

        anchor = client.post("/verifier/anchor")
        assert anchor.status_code == 200
        assert anchor.json()["anchor_date"]
