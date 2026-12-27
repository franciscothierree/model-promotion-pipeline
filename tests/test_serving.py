from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from mlflow.exceptions import MlflowException
from numpy.typing import NDArray

from mpp import gate, model, pipeline
from mpp.features import build_features
from mpp.schema import RAW_COLUMNS
from mpp.serving.app import LoadedModel, create_app, load_from_registry

RECORD = {
    "tenure_months": 12,
    "monthly_charges": 70.5,
    "support_calls": 2,
    "usage_gb": 30.0,
    "contract": "monthly",
}


@pytest.fixture
def client(baseline: pd.DataFrame) -> Iterator[TestClient]:
    loaded = LoadedModel(version=7, model=model.train(baseline, seed=1))
    with TestClient(create_app(lambda: loaded)) as test_client:
        yield test_client


def predicted_total(client: TestClient) -> float:
    """Sum of ``mpp_predictions_total`` over both classes."""
    return sum(
        float(line.rsplit(" ", 1)[1])
        for line in client.get("/metrics").text.splitlines()
        if line.startswith("mpp_predictions_total{")
    )


def test_predict_returns_one_prediction_per_record(
    client: TestClient, baseline: pd.DataFrame
) -> None:
    records = baseline[list(RAW_COLUMNS)].head(20).to_dict(orient="records")

    body = client.post("/predict", json={"records": records}).json()

    expected = model.train(baseline, seed=1).predict_proba(build_features(baseline.head(20)))
    assert body["model_version"] == 7
    assert body["probabilities"] == pytest.approx(expected[:, 1])
    assert body["predictions"] == [int(p >= 0.5) for p in expected[:, 1]]


def test_health_reports_the_loaded_version(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok", "model_version": 7}


@pytest.mark.parametrize(
    "override",
    [{"contract": "lifetime"}, {"tenure_months": -3}, {"usage_gb": "a lot"}],
)
def test_invalid_records_are_refused(client: TestClient, override: dict[str, object]) -> None:
    response = client.post("/predict", json={"records": [RECORD, {**RECORD, **override}]})

    assert response.status_code == 422
    # The whole batch is refused: nothing predicted, nothing kept for the drift job.
    assert predicted_total(client) == 0.0
    assert client.get("/recent").json() == []


def test_empty_batch_is_refused(client: TestClient) -> None:
    assert client.post("/predict", json={"records": []}).status_code == 422


def test_metrics_expose_requests_latency_and_prediction_mix(client: TestClient) -> None:
    client.post("/predict", json={"records": [RECORD, RECORD]})
    client.post("/predict", json={"records": [{**RECORD, "contract": "lifetime"}]})

    text = client.get("/metrics").text

    assert 'mpp_http_requests_total{code="200",model_version="7"} 1.0' in text
    assert 'mpp_http_requests_total{code="422",model_version="7"} 1.0' in text
    assert 'mpp_http_request_duration_seconds_count{model_version="7"} 2.0' in text
    assert predicted_total(client) == 2.0


def test_both_prediction_series_exist_before_the_first_request(client: TestClient) -> None:
    # The canary analysis divides by these series; a missing one is an empty result.
    text = client.get("/metrics").text

    assert 'mpp_predictions_total{model_version="7",prediction="0"} 0.0' in text
    assert 'mpp_predictions_total{model_version="7",prediction="1"} 0.0' in text


def test_recent_inputs_are_kept_for_the_drift_job(client: TestClient) -> None:
    client.post("/predict", json={"records": [RECORD, {**RECORD, "tenure_months": 30}]})

    assert client.get("/recent").json() == [RECORD, {**RECORD, "tenure_months": 30}]
    assert client.get("/recent", params={"limit": 1}).json() == [{**RECORD, "tenure_months": 30}]


class BrokenModel:
    def predict_proba(self, features: pd.DataFrame) -> NDArray[np.float64]:
        raise RuntimeError("model exploded")


def test_model_failures_are_counted_as_server_errors() -> None:
    app = create_app(lambda: LoadedModel(version=9, model=BrokenModel()))
    with TestClient(app, raise_server_exceptions=False) as failing:
        assert failing.post("/predict", json={"records": [RECORD]}).status_code == 500
        assert 'mpp_http_requests_total{code="500",model_version="9"} 1.0' in (
            failing.get("/metrics").text
        )


def test_service_does_not_start_without_a_model() -> None:
    def missing() -> LoadedModel:
        raise LookupError("alias champion not found")

    with pytest.raises(LookupError), TestClient(create_app(missing)):
        pass


@pytest.mark.usefixtures("tracking")
def test_a_pod_loads_the_pinned_version_not_the_champion(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two promotions: v1 is `previous`, v2 is `champion`.
    policy = gate.GatePolicy(min_improvement=-1.0, max_p95_latency_ms=60_000.0)
    for seed in (1, 2):
        run_id = pipeline.validate_data(2000, seed, "baseline")
        pipeline.train_model(run_id)
        pipeline.register_model(run_id)
        assert pipeline.run_gate("baseline", policy).promoted

    # A stable pod restarted during the canary of v2 must come back on v1.
    monkeypatch.setenv("MODEL_VERSION", "1")
    assert load_from_registry().version == 1

    monkeypatch.delenv("MODEL_VERSION")
    assert load_from_registry().version == 2

    # "0" is the manifest's placeholder: it must fail, not fall back to the alias.
    monkeypatch.setenv("MODEL_VERSION", "0")
    with pytest.raises(MlflowException):
        load_from_registry()
