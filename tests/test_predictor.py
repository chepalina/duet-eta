from duet_eta.models import FeatureVector
from duet_eta.predictor import StubPredictor


def _fv() -> FeatureVector:
    return FeatureVector(
        endpoint_id=42, queue_id=7, task_type="backup", task_sub_type="full",
        priority=3, dump_size=1, dump_rows=1, queue_depth=7,
        hour_of_day=14, day_of_week=2, is_weekend=False, is_business_hours=True,
    )


def test_stub_returns_fixed_total():
    out = StubPredictor(stub_eta_seconds=600).predict(_fv())
    assert out.raw == 600.0
    assert out.p50 == 600.0
    assert out.p90 == 1200.0  # 2x for a conservative stub upper bound
