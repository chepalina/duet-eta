from datetime import datetime, timezone

from duet_eta.features import build_features
from duet_eta.models import TaskContext


def _task(**kw) -> TaskContext:
    base = dict(
        task_id=1, endpoint_id=42, status="running",
        created_dttm=datetime(2026, 5, 13, 14, tzinfo=timezone.utc),
        queue_id=7, task_type="backup", task_sub_type="full",
        priority=3, dump_size=100, dump_rows=10, queue_depth=7,
    )
    base.update(kw)
    return TaskContext(**base)


def test_time_features_business_hours_weekday():
    # 2026-05-13 is a Wednesday, 14:00 UTC
    fv = build_features(_task())
    assert fv.hour_of_day == 14
    assert fv.day_of_week == 2  # Monday=0 → Wednesday=2
    assert fv.is_weekend is False
    assert fv.is_business_hours is True


def test_time_features_weekend():
    # 2026-05-16 is a Saturday
    fv = build_features(_task(created_dttm=datetime(2026, 5, 16, 22, tzinfo=timezone.utc)))
    assert fv.is_weekend is True
    assert fv.is_business_hours is False


def test_payload_passthrough():
    fv = build_features(_task(dump_size=999))
    assert fv.dump_size == 999
    assert fv.endpoint_id == 42
    assert fv.low_history is False
