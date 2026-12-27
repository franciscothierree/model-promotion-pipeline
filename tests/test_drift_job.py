from __future__ import annotations

from typing import Any

import httpx
import mlflow
import pandas as pd
import pytest

from mpp import cli, drift_job, gate, pipeline
from mpp.drift import MIN_CURRENT_ROWS
from mpp.schema import RAW_COLUMNS

RECORD = {"tenure_months": 12, "monthly_charges": 70.5}


def replicas(*buffer_sizes: int) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """A Service whose successive answers come from replicas with these buffer sizes."""
    received: list[httpx.Request] = []
    sizes = iter(buffer_sizes)

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200, json=[RECORD] * next(sizes))

    return httpx.MockTransport(handler), received


def test_sampling_keeps_the_largest_buffer_and_pauses_between_attempts() -> None:
    transport, received = replicas(3, 40, 7, 40)
    pauses: list[float] = []

    sample = drift_job.sample_live_inputs(
        "http://churn-api", attempts=4, sleep=pauses.append, transport=transport
    )

    assert len(sample) == 40
    assert [str(request.url) for request in received] == ["http://churn-api/recent"] * 4
    assert pauses == [drift_job.SAMPLE_PAUSE_SECONDS] * 3


def test_sampling_stops_once_a_replica_has_enough_records() -> None:
    transport, received = replicas(10, MIN_CURRENT_ROWS, 500)
    pauses: list[float] = []

    sample = drift_job.sample_live_inputs(
        "http://churn-api", sleep=pauses.append, transport=transport
    )

    assert len(sample) == MIN_CURRENT_ROWS
    assert len(received) == 2
    assert len(pauses) == 1


def test_sampling_fails_on_a_serving_error() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))

    with pytest.raises(httpx.HTTPStatusError):
        drift_job.sample_live_inputs("http://churn-api", transport=transport)


@pytest.mark.usefixtures("tracking")
def test_drift_job_without_a_champion_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(drift_job.NoChampionError):
        drift_job.run("http://churn-api", "pushgateway:9091")

    exit_code = cli.main(["drift", "--serving-url=http://churn-api", "--pushgateway=pgw:9091"])

    assert exit_code == 0
    assert "drift check skipped: no champion yet" in caplog.text


def champion_trained_on_baseline() -> int:
    """Register and promote one model; return its version."""
    run_id = pipeline.validate_data(2000, 1, "baseline")
    pipeline.train_model(run_id)
    version = pipeline.register_model(run_id)
    assert pipeline.run_gate("baseline", gate.GatePolicy(max_p95_latency_ms=60_000.0)).promoted
    return version


def stub_cluster(monkeypatch: pytest.MonkeyPatch, live: pd.DataFrame) -> list[dict[str, Any]]:
    """Replace the two network calls of the job; return the list of pushes."""
    pushes: list[dict[str, Any]] = []
    monkeypatch.setattr(drift_job, "sample_live_inputs", lambda _url: live)
    monkeypatch.setattr(
        drift_job,
        "push_to_gateway",
        lambda gateway, job, registry: pushes.append(
            {"gateway": gateway, "job": job, "registry": registry}
        ),
    )
    return pushes


@pytest.mark.usefixtures("tracking")
def test_drift_job_publishes_the_share_against_the_champions_training_data(
    monkeypatch: pytest.MonkeyPatch, drifted: pd.DataFrame
) -> None:
    version = champion_trained_on_baseline()
    pushes = stub_cluster(monkeypatch, drifted[list(RAW_COLUMNS)].head(600))

    result = drift_job.run("http://churn-api", "pushgateway:9091")

    assert result.drift_share >= 0.5
    (push,) = pushes
    # The alert rule and its promtool test join on job="drift-check".
    assert (push["gateway"], push["job"]) == ("pushgateway:9091", "drift-check")
    assert push["registry"].get_sample_value("mpp_drift_share") == result.drift_share
    assert push["registry"].get_sample_value("mpp_drift_reference_model_version") == version
    (run,) = mlflow.search_runs(experiment_names=[drift_job.EXPERIMENT], output_format="list")
    assert run.info.run_name == f"reference-v{version}"
    assert run.data.metrics["drift_share"] == result.drift_share
    report = mlflow.artifacts.load_text(f"runs:/{run.info.run_id}/{drift_job.REPORT_FILE}")
    assert "<html" in report.lower()


@pytest.mark.usefixtures("tracking")
def test_drift_job_with_too_few_live_records_is_skipped_and_pushes_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, drifted: pd.DataFrame
) -> None:
    champion_trained_on_baseline()
    pushes = stub_cluster(monkeypatch, drifted[list(RAW_COLUMNS)].head(10))

    exit_code = cli.main(["drift", "--serving-url=http://churn-api", "--pushgateway=pgw:9091"])

    assert exit_code == 0
    assert "drift check skipped: 10 live records, need at least 300" in caplog.text
    # Nothing pushed: the last result ages and the alert's staleness guard takes over.
    assert pushes == []
