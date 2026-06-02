from datetime import datetime, timezone

from duet_eta.models import EtaRequest, Prediction, TaskContext


def test_request_optional_endpoint():
    assert EtaRequest(table_name="schema.users").endpoint_id is None


def test_task_context_minimal():
    t = TaskContext(
        task_id=1,
        endpoint_id=42,
        status="running",
        created_dttm=datetime(2026, 5, 13, 14, tzinfo=timezone.utc),
    )
    assert t.queue_id is None
    assert t.super_task_id is None


def test_prediction_shape():
    p = Prediction(
        task_id=1,
        super_task_id=None,
        endpoint_id=42,
        status="running",
        eta_seconds=500,
        eta_breakdown={"wait": 0, "exec_remaining": 500},
        confidence={"p50": 500, "p90": 900},
        factors={"endpoint_health": "ok", "queue_depth": 7, "runtime_adjustment_applied": False},
    )
    assert p.confidence["p90"] == 900
