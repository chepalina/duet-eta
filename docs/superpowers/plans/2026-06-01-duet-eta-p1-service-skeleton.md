# DUET ETA — P1: Service Skeleton Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a working, E2E-testable `POST /v1/eta` FastAPI service that resolves active tasks via Duet API and returns ETAs from a stub predictor — no ML, no Postgres yet.

**Architecture:** FastAPI request → Resolver (Duet API client) → per-task FeatureBuilder (payload-only in P1) → StubPredictor (`ETAPredictor` protocol) → elapsed-correction + heuristic breakdown → `predictions[]`/`not_found[]` response. Empty result → `404`; Duet API down → `503`. The `ETAPredictor` protocol is the seam where P2 swaps the stub for the real LightGBM predictor (spec §3.2a).

**Tech Stack:** Python 3.12, Poetry, FastAPI, Pydantic v2, httpx, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-06-01-duet-eta-design.md` (§2.3 scenarios, §3.4 elapsed, §5 API, §6.5 flow). P1 covers build-order steps 1–3 (§10.5), payload-only.

---

## File Structure

- `pyproject.toml` — Poetry project, deps, ruff/pytest config
- `duet_eta/__init__.py` — package marker
- `duet_eta/config.py` — env-driven settings (`DUET_API_URL`, `MIN_FLOOR_SECONDS`, stub ETA)
- `duet_eta/models.py` — Pydantic models: `EtaRequest`, `TaskContext`, `FeatureVector`, `PredictorOutput`, `Prediction`, `EtaResponse`, `NotFoundItem`
- `duet_eta/predictor.py` — `ETAPredictor` Protocol + `StubPredictor`
- `duet_eta/features.py` — `build_features(task, now)` → `FeatureVector` (payload-only)
- `duet_eta/duet_client.py` — `DuetClient` Protocol, `HttpDuetClient`, `DuetUnavailable` exception
- `duet_eta/service.py` — `EtaService.predict(request)` orchestration; `TableNotFound` exception
- `duet_eta/app.py` — FastAPI app, `POST /v1/eta`, `/health`, `/ready`
- `tests/conftest.py` — shared fixtures (`FakeDuetClient`, fixed clock)
- `tests/test_*.py` — one test module per unit

---

## Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `duet_eta/__init__.py`
- Create: `tests/__init__.py`
- Create: `tests/test_smoke.py`

- [ ] **Step 1: Write the failing test**

`tests/test_smoke.py`:
```python
import duet_eta


def test_package_imports():
    assert duet_eta.__version__ == "0.1.0"
```

- [ ] **Step 2: Create `pyproject.toml`**

```toml
[tool.poetry]
name = "duet-eta"
version = "0.1.0"
description = "ETA prediction service for the Доставка данных platform"
authors = ["Data Platform"]
packages = [{ include = "duet_eta" }]

[tool.poetry.dependencies]
python = "^3.12"
fastapi = "^0.115"
pydantic = "^2.9"
pydantic-settings = "^2.5"
httpx = "^0.27"

[tool.poetry.group.dev.dependencies]
pytest = "^8.3"
ruff = "^0.6"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.pytest.ini_options]
testpaths = ["tests"]

[build-system]
requires = ["poetry-core"]
build-backend = "poetry.core.masonry.api"
```

- [ ] **Step 3: Create package files**

`duet_eta/__init__.py`:
```python
__version__ = "0.1.0"
```

`tests/__init__.py`: empty file.

- [ ] **Step 4: Install and run the test**

Run: `poetry install && poetry run pytest tests/test_smoke.py -v`
Expected: PASS (`test_package_imports`)

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml poetry.lock duet_eta/__init__.py tests/__init__.py tests/test_smoke.py
git commit -m "chore(p1): scaffold poetry project + smoke test"
```

---

## Task 2: Config

**Files:**
- Create: `duet_eta/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

`tests/test_config.py`:
```python
from duet_eta.config import Settings


def test_defaults():
    s = Settings(duet_api_url="http://duet.local")
    assert s.duet_api_url == "http://duet.local"
    assert s.min_floor_seconds == 30
    assert s.stub_eta_seconds == 600


def test_env_override(monkeypatch):
    monkeypatch.setenv("DUET_API_URL", "http://x")
    monkeypatch.setenv("MIN_FLOOR_SECONDS", "10")
    s = Settings()
    assert s.duet_api_url == "http://x"
    assert s.min_floor_seconds == 10
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.config`

- [ ] **Step 3: Write minimal implementation**

`duet_eta/config.py`:
```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    duet_api_url: str = "http://localhost:8080"
    min_floor_seconds: int = 30
    stub_eta_seconds: int = 600
    duet_timeout_seconds: float = 5.0
```

- [ ] **Step 4: Run test to verify it passes**

Run: `poetry run pytest tests/test_config.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add duet_eta/config.py tests/test_config.py
git commit -m "feat(p1): env-driven settings"
```

---

## Task 3: Domain models

**Files:**
- Create: `duet_eta/models.py`
- Test: `tests/test_models.py`

- [ ] **Step 1: Write the failing test**

`tests/test_models.py`:
```python
from datetime import datetime, timezone

from duet_eta.models import EtaRequest, Prediction, TaskContext


def test_request_optional_endpoint():
    assert EtaRequest(table_name="schema.users").endpoint_id is None


def test_task_context_minimal():
    t = TaskContext(
        task_id=1,
        endpoint_id=42,
        status="running",
        created_dttm=datetime(2026, 5, 13, 14, tzinfo=timezone.utc),
    )
    assert t.queue_id is None
    assert t.super_task_id is None


def test_prediction_shape():
    p = Prediction(
        task_id=1,
        super_task_id=None,
        endpoint_id=42,
        status="running",
        eta_seconds=500,
        eta_breakdown={"wait": 0, "exec_remaining": 500},
        confidence={"p50": 500, "p90": 900},
        factors={"endpoint_health": "ok", "queue_depth": 7, "runtime_adjustment_applied": False},
    )
    assert p.confidence["p90"] == 900
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_models.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.models`

- [ ] **Step 3: Write minimal implementation**

`duet_eta/models.py`:
```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `poetry run pytest tests/test_models.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add duet_eta/models.py tests/test_models.py
git commit -m "feat(p1): pydantic domain models"
```

---

## Task 4: Predictor protocol + stub

**Files:**
- Create: `duet_eta/predictor.py`
- Test: `tests/test_predictor.py`

- [ ] **Step 1: Write the failing test**

`tests/test_predictor.py`:
```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_predictor.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.predictor`

- [ ] **Step 3: Write minimal implementation**

`duet_eta/predictor.py`:
```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `poetry run pytest tests/test_predictor.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add duet_eta/predictor.py tests/test_predictor.py
git commit -m "feat(p1): ETAPredictor protocol + StubPredictor"
```

---

## Task 5: FeatureBuilder (payload-only)

**Files:**
- Create: `duet_eta/features.py`
- Test: `tests/test_features.py`

- [ ] **Step 1: Write the failing test**

`tests/test_features.py`:
```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_features.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.features`

- [ ] **Step 3: Write minimal implementation**

`duet_eta/features.py`:
```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `poetry run pytest tests/test_features.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add duet_eta/features.py tests/test_features.py
git commit -m "feat(p1): payload-only FeatureBuilder with time features"
```

---

## Task 6: Duet API client (Resolver)

**Files:**
- Create: `duet_eta/duet_client.py`
- Test: `tests/test_duet_client.py`

- [ ] **Step 1: Write the failing test**

`tests/test_duet_client.py`:
```python
import httpx
import pytest

from duet_eta.duet_client import DuetUnavailable, HttpDuetClient


def _handler_factory(payload):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["table"] == "schema.users"
        return httpx.Response(200, json=payload)
    return handler


def test_parses_active_tasks():
    payload = [{
        "task_id": 12345, "endpoint_id": 42, "status": "running",
        "created_dttm": "2026-05-13T14:00:00Z", "queue_id": 7,
        "task_type": "backup", "task_sub_type": "full", "queue_depth": 7,
    }]
    transport = httpx.MockTransport(_handler_factory(payload))
    client = HttpDuetClient("http://duet.local", transport=transport)
    tasks = client.get_active_tasks("schema.users", None)
    assert len(tasks) == 1
    assert tasks[0].task_id == 12345
    assert tasks[0].status == "running"


def test_raises_duet_unavailable_on_transport_error():
    def boom(request):
        raise httpx.ConnectError("down")
    transport = httpx.MockTransport(boom)
    client = HttpDuetClient("http://duet.local", transport=transport)
    with pytest.raises(DuetUnavailable):
        client.get_active_tasks("schema.users", None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_duet_client.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.duet_client`

- [ ] **Step 3: Write minimal implementation**

`duet_eta/duet_client.py`:
```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `poetry run pytest tests/test_duet_client.py -v`
Expected: PASS (both tests)

- [ ] **Step 5: Commit**

```bash
git add duet_eta/duet_client.py tests/test_duet_client.py
git commit -m "feat(p1): Duet API client with DuetUnavailable on transport error"
```

---

## Task 7: ETA service orchestration

**Files:**
- Create: `duet_eta/service.py`
- Test: `tests/conftest.py`, `tests/test_service.py`

- [ ] **Step 1: Write shared fixtures**

`tests/conftest.py`:
```python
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
```

- [ ] **Step 2: Write the failing test**

`tests/test_service.py`:
```python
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
```

- [ ] **Step 3: Run test to verify it fails**

Run: `poetry run pytest tests/test_service.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.service`

- [ ] **Step 4: Write minimal implementation**

`duet_eta/service.py`:
```python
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
```

- [ ] **Step 5: Run test to verify it passes & commit**

Run: `poetry run pytest tests/test_service.py -v`
Expected: PASS (3 tests)

```bash
git add duet_eta/service.py tests/conftest.py tests/test_service.py
git commit -m "feat(p1): EtaService orchestration (elapsed correction, min_floor, 404)"
```

---

## Task 8: FastAPI app

**Files:**
- Create: `duet_eta/app.py`
- Test: `tests/test_app.py`

- [ ] **Step 1: Write the failing test**

`tests/test_app.py`:
```python
from fastapi.testclient import TestClient

from duet_eta.app import build_app
from tests.conftest import FakeDuetClient


def _client(duet):
    app = build_app(duet=duet)
    return TestClient(app, raise_server_exceptions=False)


def test_health_ok():
    assert _client(FakeDuetClient([])).get("/health").status_code == 200


def test_eta_200(running_task):
    resp = _client(FakeDuetClient([running_task])).post(
        "/v1/eta", json={"table_name": "schema.users", "endpoint_id": 42}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["predictions"][0]["task_id"] == 12345
    assert body["not_found"] == []


def test_eta_404_when_empty():
    resp = _client(FakeDuetClient([])).post("/v1/eta", json={"table_name": "x"})
    assert resp.status_code == 404


def test_eta_503_when_duet_down():
    resp = _client(FakeDuetClient(raise_unavailable=True)).post(
        "/v1/eta", json={"table_name": "x"}
    )
    assert resp.status_code == 503
```

- [ ] **Step 2: Run test to verify it fails**

Run: `poetry run pytest tests/test_app.py -v`
Expected: FAIL with `ModuleNotFoundError: duet_eta.app`

- [ ] **Step 3: Write minimal implementation**

`duet_eta/app.py`:
```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `poetry run pytest tests/test_app.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add duet_eta/app.py tests/test_app.py
git commit -m "feat(p1): FastAPI app — /v1/eta (200/404/503), health/ready"
```

---

## Task 9: Lint + full suite + run gate

**Files:**
- Modify: none (verification task)

- [ ] **Step 1: Run ruff**

Run: `poetry run ruff check duet_eta tests`
Expected: no errors. Fix any reported issues, then re-run until clean.

- [ ] **Step 2: Run the full test suite**

Run: `poetry run pytest -v`
Expected: ALL pass (smoke, config, models, predictor, features, duet_client, service, app)

- [ ] **Step 3: Manual smoke run**

Run (terminal 1): `DUET_API_URL=http://localhost:9999 poetry run uvicorn duet_eta.app:app --port 8000`
Run (terminal 2): `curl -s localhost:8000/health`
Expected: `{"status":"ok"}`. Stop the server (Ctrl-C).

- [ ] **Step 4: Commit (if ruff applied fixes)**

```bash
git add -A
git commit -m "chore(p1): ruff clean + green suite" || echo "nothing to commit"
```

---

## P1 Definition of Done

- `poetry run pytest` green; `poetry run ruff check` clean.
- `POST /v1/eta` returns `200` with `predictions[]` (stub ETA, elapsed-corrected, `min_floor`), `404` on empty, `503` on Duet down.
- `/health`, `/ready` respond.
- `ETAPredictor` protocol in place — P2 swaps `StubPredictor` → `SingleModelPredictor` with no route/service changes.

## Deferred to P2 (do NOT build here)

Postgres schema + repositories · Feature Builder enrichment (`fs_*_agg`, `endpoint_status` healthy-imputation, cold-start fallback, `low_history`) · `fail`/`pause` skip via `endpoint_status` · real LightGBM predictor + `strata_k` · offline DAGs + as-of dataset + leakage test · audit_log · metrics_daily.
