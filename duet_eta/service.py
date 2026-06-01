from collections.abc import Callable
from datetime import datetime, timezone

from duet_eta.duet_client import DuetClient
from duet_eta.features import build_features
from duet_eta.models import EtaRequest, EtaResponse, Prediction, TaskContext
from duet_eta.predictor import ETAPredictor


class TableNotFound(Exception):
    """No predictable result → service answers HTTP 404 (spec §5.5)."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EtaService:
    def __init__(
        self,
        duet: DuetClient,
        predictor: ETAPredictor,
        min_floor_seconds: int,
        now: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._duet = duet
        self._predictor = predictor
        self._min_floor = min_floor_seconds
        self._now = now

    def predict(self, request: EtaRequest) -> EtaResponse:
        now = self._now()
        tasks = self._duet.get_active_tasks(request.table_name, request.endpoint_id)
        if not tasks:
            raise TableNotFound(request.table_name)
        predictions = [self._predict_task(t, now) for t in tasks]
        return EtaResponse(
            table_name=request.table_name,
            as_of=now,
            predictions=predictions,
            not_found=[],
        )

    def _predict_task(self, task: TaskContext, now: datetime) -> Prediction:
        out = self._predictor.predict(build_features(task))
        elapsed = (now - task.created_dttm).total_seconds()
        rem_p50 = max(out.p50 - elapsed, self._min_floor)
        rem_p90 = max(out.p90 - elapsed, self._min_floor)
        eta = int(round(rem_p50))
        if task.status == "running":
            breakdown = {"wait": 0, "exec_remaining": eta}
        else:  # new/ready: heuristic split refined with historic_wait_share in P2
            breakdown = {"wait": eta, "exec_remaining": 0}
        return Prediction(
            task_id=task.task_id,
            super_task_id=task.super_task_id,
            endpoint_id=task.endpoint_id,
            status=task.status,
            eta_seconds=eta,
            eta_breakdown=breakdown,
            confidence={"p50": eta, "p90": int(round(rem_p90))},
            factors={
                "endpoint_health": "ok",
                "queue_depth": task.queue_depth,
                "runtime_adjustment_applied": False,
            },
        )
