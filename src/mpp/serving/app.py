"""FastAPI inference service.

The model is loaded once at start-up, from a pinned registry version when
``MODEL_VERSION`` is set (the Rollout does this) and from the ``champion``
alias otherwise. Requests go through the same ``build_features`` as training.
"""

from __future__ import annotations

import os
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram
from prometheus_client import generate_latest as render_metrics
from pydantic import BaseModel, Field

from mpp import MODEL_NAME
from mpp.features import build_features
from mpp.model import ProbabilisticModel
from mpp.registry import CHAMPION
from mpp.schema import validate_inputs

RECENT_BUFFER_SIZE = 500
MAX_BATCH = 100
DECISION_THRESHOLD = 0.5


@dataclass(frozen=True)
class LoadedModel:
    """A fitted model and the registry version it came from."""

    version: int
    model: ProbabilisticModel


ModelLoader = Callable[[], LoadedModel]


class Record(BaseModel):
    """One raw customer record, before feature engineering."""

    tenure_months: int
    monthly_charges: float
    support_calls: int
    usage_gb: float
    contract: Literal["monthly", "annual", "two_year"]


class PredictRequest(BaseModel):
    """A batch of records to score."""

    records: list[Record] = Field(min_length=1, max_length=MAX_BATCH)


class PredictResponse(BaseModel):
    """Predictions in request order, with the version that produced them."""

    model_version: int
    predictions: list[int]
    probabilities: list[float]


def load_from_registry() -> LoadedModel:
    """Load the model named by ``MODEL_VERSION`` or, when unset, the champion alias."""
    import mlflow.sklearn  # noqa: PLC0415 - keeps MLflow out of unit-test imports
    from mlflow import MlflowClient  # noqa: PLC0415

    pinned = os.environ.get("MODEL_VERSION")
    if pinned:
        version = int(pinned)
    else:
        version = int(MlflowClient().get_model_version_by_alias(MODEL_NAME, CHAMPION).version)
    model = mlflow.sklearn.load_model(f"models:/{MODEL_NAME}/{version}")
    return LoadedModel(version=version, model=model)


def create_app(loader: ModelLoader = load_from_registry) -> FastAPI:
    """Build the application; ``loader`` is injected so tests need no registry."""
    metrics = CollectorRegistry()
    requests_total = Counter(
        "mpp_http_requests_total",
        "Prediction requests by HTTP status code.",
        ["model_version", "code"],
        registry=metrics,
    )
    duration = Histogram(
        "mpp_http_request_duration_seconds",
        "Prediction request latency.",
        ["model_version"],
        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
        registry=metrics,
    )
    predictions_total = Counter(
        "mpp_predictions_total",
        "Predicted classes, to watch the prediction distribution.",
        ["model_version", "prediction"],
        registry=metrics,
    )
    recent: deque[dict[str, object]] = deque(maxlen=RECENT_BUFFER_SIZE)
    state: dict[str, LoadedModel] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        loaded = loader()
        # Create both series at zero so the canary analysis never sees a missing one.
        for prediction in ("0", "1"):
            predictions_total.labels(str(loaded.version), prediction)
        state["loaded"] = loaded
        yield

    app = FastAPI(title="churn-classifier", lifespan=lifespan)

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path != "/predict":
            return await call_next(request)
        version = str(state["loaded"].version)
        started = time.perf_counter()
        code = 500
        try:
            response = await call_next(request)
            code = response.status_code
            return response
        finally:
            duration.labels(version).observe(time.perf_counter() - started)
            requests_total.labels(version, str(code)).inc()

    @app.get("/healthz")
    def healthz() -> dict[str, object]:
        return {"status": "ok", "model_version": state["loaded"].version}

    @app.post("/predict")
    def predict(body: PredictRequest) -> PredictResponse:
        loaded = state["loaded"]
        rows = [record.model_dump() for record in body.records]
        raw = pd.DataFrame(rows)
        problems = validate_inputs(raw)
        if problems:
            raise HTTPException(status_code=422, detail=problems)
        probabilities = loaded.model.predict_proba(build_features(raw))[:, 1]
        predictions = [int(p >= DECISION_THRESHOLD) for p in probabilities]
        for prediction in predictions:
            predictions_total.labels(str(loaded.version), str(prediction)).inc()
        recent.extend(rows)
        return PredictResponse(
            model_version=loaded.version,
            predictions=predictions,
            probabilities=[float(p) for p in probabilities],
        )

    @app.get("/recent")
    def recent_inputs(
        limit: Annotated[int, Query(ge=1, le=RECENT_BUFFER_SIZE)] = RECENT_BUFFER_SIZE,
    ) -> list[dict[str, object]]:
        """Most recent raw inputs seen by this replica; the drift job samples them."""
        return list(recent)[-limit:]

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(render_metrics(metrics), media_type=CONTENT_TYPE_LATEST)

    return app
