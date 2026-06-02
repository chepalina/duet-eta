from typing import Protocol

from duet_eta.models import FeatureVector, PredictorOutput


class ETAPredictor(Protocol):
    def predict(self, features: FeatureVector) -> PredictorOutput: ...


class StubPredictor:
    """P1 placeholder. Replaced by SingleModelPredictor (LightGBM) in P2."""

    def __init__(self, stub_eta_seconds: int) -> None:
        self._eta = float(stub_eta_seconds)

    def predict(self, features: FeatureVector) -> PredictorOutput:
        return PredictorOutput(raw=self._eta, p50=self._eta, p90=self._eta * 2.0)
