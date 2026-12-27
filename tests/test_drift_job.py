from __future__ import annotations

import httpx
import pytest

from mpp import cli, drift_job
from mpp.drift import MIN_CURRENT_ROWS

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
