import httpx
import pytest

from duet_eta.duet_client import DuetUnavailable, HttpDuetClient


def _handler_factory(payload):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["table"] == "schema.users"
        return httpx.Response(200, json=payload)
    return handler


def test_parses_active_tasks():
    payload = [{
        "task_id": 12345, "endpoint_id": 42, "status": "running",
        "created_dttm": "2026-05-13T14:00:00Z", "queue_id": 7,
        "task_type": "backup", "task_sub_type": "full", "queue_depth": 7,
    }]
    transport = httpx.MockTransport(_handler_factory(payload))
    client = HttpDuetClient("http://duet.local", transport=transport)
    tasks = client.get_active_tasks("schema.users", None)
    assert len(tasks) == 1
    assert tasks[0].task_id == 12345
    assert tasks[0].status == "running"


def test_raises_duet_unavailable_on_transport_error():
    def boom(request):
        raise httpx.ConnectError("down")
    transport = httpx.MockTransport(boom)
    client = HttpDuetClient("http://duet.local", transport=transport)
    with pytest.raises(DuetUnavailable):
        client.get_active_tasks("schema.users", None)
