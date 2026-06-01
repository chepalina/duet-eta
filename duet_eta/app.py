from fastapi import FastAPI, HTTPException

from duet_eta.config import Settings
from duet_eta.duet_client import DuetClient, DuetUnavailable, HttpDuetClient
from duet_eta.models import EtaRequest, EtaResponse
from duet_eta.predictor import StubPredictor
from duet_eta.service import EtaService, TableNotFound


def build_app(duet: DuetClient | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    duet = duet or HttpDuetClient(settings.duet_api_url, timeout=settings.duet_timeout_seconds)
    service = EtaService(
        duet=duet,
        predictor=StubPredictor(settings.stub_eta_seconds),
        min_floor_seconds=settings.min_floor_seconds,
    )

    app = FastAPI(title="DUET ETA", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> dict:
        return {"status": "ready"}

    @app.post("/v1/eta", response_model=EtaResponse)
    def eta(request: EtaRequest) -> EtaResponse:
        try:
            return service.predict(request)
        except TableNotFound:
            raise HTTPException(status_code=404, detail="not_found")
        except DuetUnavailable:
            raise HTTPException(status_code=503, detail="duet_api_unavailable")

    return app


app = build_app()
