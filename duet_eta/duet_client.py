from typing import Protocol

import httpx

from duet_eta.models import TaskContext


class DuetUnavailable(Exception):
    """Duet API unreachable → service answers HTTP 503 (spec §5.5)."""


class DuetClient(Protocol):
    def get_active_tasks(self, table_name: str, endpoint_id: int | None) -> list[TaskContext]: ...


class HttpDuetClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def get_active_tasks(self, table_name: str, endpoint_id: int | None) -> list[TaskContext]:
        params = {"table": table_name, "active": "true"}
        if endpoint_id is not None:
            params["endpoint_id"] = endpoint_id
        try:
            resp = self._client.get("/tasks", params=params)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise DuetUnavailable(str(exc)) from exc
        return [TaskContext.model_validate(row) for row in resp.json()]
