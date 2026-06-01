from datetime import datetime, timezone

import pytest

from duet_eta.duet_client import DuetUnavailable
from duet_eta.models import TaskContext


class FakeDuetClient:
    def __init__(self, tasks=None, raise_unavailable=False):
        self._tasks = tasks or []
        self._raise = raise_unavailable

    def get_active_tasks(self, table_name, endpoint_id):
        if self._raise:
            raise DuetUnavailable("down")
        return list(self._tasks)


@pytest.fixture
def fixed_now():
    return datetime(2026, 5, 13, 14, 5, 0, tzinfo=timezone.utc)  # 300s after 14:00


@pytest.fixture
def running_task():
    return TaskContext(
        task_id=12345, endpoint_id=42, status="running", queue_id=7,
        created_dttm=datetime(2026, 5, 13, 14, 0, 0, tzinfo=timezone.utc),
        task_type="backup", task_sub_type="full", queue_depth=7, super_task_id=12300,
    )
