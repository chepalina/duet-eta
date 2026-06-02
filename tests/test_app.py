from fastapi.testclient import TestClient

from duet_eta.app import build_app
from tests.conftest import FakeDuetClient


def _client(duet):
    app = build_app(duet=duet)
    return TestClient(app, raise_server_exceptions=False)


def test_health_ok():
    assert _client(FakeDuetClient([])).get("/health").status_code == 200


def test_eta_200(running_task):
    resp = _client(FakeDuetClient([running_task])).post(
        "/v1/eta", json={"table_name": "schema.users", "endpoint_id": 42}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["predictions"][0]["task_id"] == 12345
    assert body["not_found"] == []


def test_eta_404_when_empty():
    resp = _client(FakeDuetClient([])).post("/v1/eta", json={"table_name": "x"})
    assert resp.status_code == 404


def test_eta_503_when_duet_down():
    resp = _client(FakeDuetClient(raise_unavailable=True)).post(
        "/v1/eta", json={"table_name": "x"}
    )
    assert resp.status_code == 503
