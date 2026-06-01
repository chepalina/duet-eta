from datetime import datetime

from pydantic import BaseModel


class EtaRequest(BaseModel):
    table_name: str
    endpoint_id: int | None = None


class TaskContext(BaseModel):
    task_id: int
    endpoint_id: int
    status: str
    created_dttm: datetime
    super_task_id: int | None = None
    queue_id: int | None = None
    task_type: str | None = None
    task_sub_type: str | None = None
    priority: int | None = None
    dump_size: int | None = None
    dump_rows: int | None = None
    queue_depth: int | None = None


class FeatureVector(BaseModel):
    endpoint_id: int
    queue_id: int | None
    task_type: str | None
    task_sub_type: str | None
    priority: int | None
    dump_size: int | None
    dump_rows: int | None
    queue_depth: int | None
    hour_of_day: int
    day_of_week: int
    is_weekend: bool
    is_business_hours: bool
    low_history: bool = False


class PredictorOutput(BaseModel):
    raw: float
    p50: float
    p90: float


class Prediction(BaseModel):
    task_id: int
    super_task_id: int | None
    endpoint_id: int
    status: str
    eta_seconds: int
    eta_breakdown: dict
    confidence: dict
    factors: dict


class NotFoundItem(BaseModel):
    task_id: int
    endpoint_id: int
    reason: str


class EtaResponse(BaseModel):
    table_name: str
    as_of: datetime
    predictions: list[Prediction]
    not_found: list[NotFoundItem]
