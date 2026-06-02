import pytest

from duet_eta.config import Settings
from duet_eta.models import EtaRequest
from duet_eta.predictor import StubPredictor
from duet_eta.service import EtaService, TableNotFound
from tests.conftest import FakeDuetClient


def _service(duet, now):
    settings = Settings(duet_api_url="http://x", stub_eta_seconds=600, min_floor_seconds=30)
    return EtaService(
        duet=duet,
        predictor=StubPredictor(settings.stub_eta_seconds),
        min_floor_seconds=settings.min_floor_seconds,
        now=lambda: now,
    )


def test_elapsed_correction_running(running_task, fixed_now):
    svc = _service(FakeDuetClient([running_task]), fixed_now)
    resp = svc.predict(EtaRequest(table_name="schema.users"))
    pred = resp.predictions[0]
    # total p50=600, elapsed=300 → remaining=300
    assert pred.eta_seconds == 300
    assert pred.confidence["p50"] == 300
    assert pred.confidence["p90"] == 900  # 1200 total - 300 elapsed
    assert pred.eta_breakdown == {"wait": 0, "exec_remaining": 300}


def test_min_floor_applied(running_task, fixed_now):
    # created far in the past → elapsed > total → floored
    running_task.created_dttm = running_task.created_dttm.replace(year=2025)
    svc = _service(FakeDuetClient([running_task]), fixed_now)
    pred = svc.predict(EtaRequest(table_name="schema.users")).predictions[0]
    assert pred.eta_seconds == 30  # min_floor


def test_empty_raises_table_not_found(fixed_now):
    svc = _service(FakeDuetClient([]), fixed_now)
    with pytest.raises(TableNotFound):
        svc.predict(EtaRequest(table_name="schema.users"))
