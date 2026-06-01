from duet_eta.models import FeatureVector, TaskContext


def build_features(task: TaskContext) -> FeatureVector:
    """Payload-only FeatureVector (P1). Postgres aggregates + endpoint_status
    enrichment is added in P2; the StubPredictor ignores features regardless."""
    created = task.created_dttm
    return FeatureVector(
        endpoint_id=task.endpoint_id,
        queue_id=task.queue_id,
        task_type=task.task_type,
        task_sub_type=task.task_sub_type,
        priority=task.priority,
        dump_size=task.dump_size,
        dump_rows=task.dump_rows,
        queue_depth=task.queue_depth,
        hour_of_day=created.hour,
        day_of_week=created.weekday(),
        is_weekend=created.weekday() >= 5,
        is_business_hours=(created.weekday() < 5 and 9 <= created.hour < 19),
        low_history=False,
    )
