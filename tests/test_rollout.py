from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mpp import rollout
from tests.fakes import FakeClock, FakeRolloutApi

MANIFEST: dict[str, Any] = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "Rollout",
    "metadata": {"name": "churn-api"},
    "spec": {"replicas": 3, "template": {"metadata": {"labels": {"app": "churn-api"}}}},
}
PROGRESSING: dict[str, object] = {
    "phase": "Progressing",
    "stableRS": "abc",
    "currentPodHash": "def",
    "updatedReplicas": 1,
}
PAUSED: dict[str, object] = {**PROGRESSING, "phase": "Paused"}
HEALTHY: dict[str, object] = {
    "phase": "Healthy",
    "stableRS": "abc",
    "currentPodHash": "abc",
    "updatedReplicas": 3,
}
ABORTED: dict[str, object] = {
    **PROGRESSING,
    "phase": "Degraded",
    "abort": True,
    "message": "RolloutAborted: metric failed",
}


def observed(generation: int, status: dict[str, object]) -> dict[str, object]:
    return {"observedGeneration": str(generation), **status}


def test_with_version_sets_the_annotation_without_mutating_the_input() -> None:
    pinned = rollout.with_version(MANIFEST, 3)

    assert rollout.deployed_version(pinned) == 3
    assert pinned["spec"]["template"]["metadata"]["labels"] == {"app": "churn-api"}
    assert rollout.deployed_version(MANIFEST) is None


def test_set_version_creates_a_missing_rollout() -> None:
    api = FakeRolloutApi()

    rollout.set_version(api, MANIFEST, 1)

    assert len(api.created) == 1
    assert rollout.deployed_version(api.created[0]) == 1


def test_set_version_patches_an_existing_rollout() -> None:
    api = FakeRolloutApi()
    rollout.set_version(api, MANIFEST, 1)

    rollout.set_version(api, MANIFEST, 2)

    assert len(api.created) == 1
    assert api.rollout is not None
    assert rollout.deployed_version(api.rollout) == 2


@pytest.mark.parametrize(
    ("rollout_status", "expected"),
    [
        (observed(4, HEALTHY), rollout.Outcome.HEALTHY),
        (observed(4, ABORTED), rollout.Outcome.ABORTED),
        (observed(4, PROGRESSING), None),
        (observed(4, PAUSED), None),
        (observed(3, HEALTHY), None),
        (observed(4, {**HEALTHY, "currentPodHash": "def"}), None),
        ({}, None),
    ],
)
def test_classify(rollout_status: dict[str, object], expected: rollout.Outcome | None) -> None:
    manifest = {"metadata": {"generation": 4}, "status": rollout_status}

    assert rollout.classify(manifest) is expected


def test_describe_reports_phase_step_and_updated_replicas() -> None:
    manifest = {**MANIFEST, "status": {**PAUSED, "currentStepIndex": 1, "message": "CanaryPause"}}

    assert rollout.describe(manifest) == "phase=Paused step=1 updated=1/3 message='CanaryPause'"


def test_wait_returns_healthy_after_the_canary_steps() -> None:
    api = FakeRolloutApi([PROGRESSING, PAUSED, HEALTHY])
    rollout.set_version(api, MANIFEST, 2)
    progress: list[str] = []

    outcome = rollout.wait(
        api, "churn-api", timeout_seconds=60, sleep=lambda _: None, on_progress=progress.append
    )

    assert outcome is rollout.Outcome.HEALTHY
    assert [line.split()[0] for line in progress] == [
        "phase=Progressing",
        "phase=Paused",
        "phase=Healthy",
    ]


def test_wait_reports_an_aborted_canary() -> None:
    api = FakeRolloutApi([PROGRESSING, ABORTED])
    rollout.set_version(api, MANIFEST, 2)

    outcome = rollout.wait(api, "churn-api", timeout_seconds=60, sleep=lambda _: None)

    assert outcome is rollout.Outcome.ABORTED


def test_wait_ignores_a_status_the_controller_has_not_refreshed() -> None:
    api = FakeRolloutApi([observed(0, HEALTHY), HEALTHY])
    rollout.set_version(api, MANIFEST, 2)
    clock = FakeClock()

    outcome = rollout.wait(api, "churn-api", timeout_seconds=60, sleep=clock.sleep, clock=clock)

    assert outcome is rollout.Outcome.HEALTHY
    assert clock.slept == [5.0]


def test_wait_times_out_when_the_rollout_never_settles() -> None:
    api = FakeRolloutApi([PROGRESSING])
    rollout.set_version(api, MANIFEST, 2)
    clock = FakeClock()

    outcome = rollout.wait(
        api, "churn-api", timeout_seconds=20, poll_seconds=5, sleep=clock.sleep, clock=clock
    )

    assert outcome is rollout.Outcome.TIMED_OUT
    assert clock.slept == [5, 5, 5, 5]


def test_wait_keeps_polling_when_the_api_server_fails_mid_canary() -> None:
    api = FakeRolloutApi([PROGRESSING, httpx.ConnectError("connection refused"), HEALTHY])
    rollout.set_version(api, MANIFEST, 2)
    progress: list[str] = []

    outcome = rollout.wait(
        api, "churn-api", timeout_seconds=60, sleep=lambda _: None, on_progress=progress.append
    )

    assert outcome is rollout.Outcome.HEALTHY
    assert "ConnectError('connection refused')" in progress[1]


def test_wait_times_out_when_the_api_server_never_comes_back() -> None:
    api = FakeRolloutApi([httpx.ReadTimeout("timed out")])
    rollout.set_version(api, MANIFEST, 2)
    clock = FakeClock()
    progress: list[str] = []

    outcome = rollout.wait(
        api,
        "churn-api",
        timeout_seconds=20,
        sleep=clock.sleep,
        clock=clock,
        on_progress=progress.append,
    )

    assert outcome is rollout.Outcome.TIMED_OUT
    assert len(progress) == 1


def in_cluster_api(handler: httpx.MockTransport) -> rollout.InClusterRolloutApi:
    client = httpx.Client(transport=handler, base_url="https://kubernetes.test")
    return rollout.InClusterRolloutApi("mpp", client)


def test_in_cluster_api_returns_none_for_a_missing_rollout() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(f"{request.method} {request.url.path}")
        return httpx.Response(404, json={"kind": "Status", "reason": "NotFound"})

    assert in_cluster_api(httpx.MockTransport(handler)).get("churn-api") is None
    assert requested == ["GET /apis/argoproj.io/v1alpha1/namespaces/mpp/rollouts/churn-api"]


def test_in_cluster_api_returns_the_rollout() -> None:
    api = in_cluster_api(httpx.MockTransport(lambda _: httpx.Response(200, json=MANIFEST)))

    assert api.get("churn-api") == MANIFEST


def test_in_cluster_api_creates_in_the_namespace_collection() -> None:
    received: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(201, json=MANIFEST)

    in_cluster_api(httpx.MockTransport(handler)).create(MANIFEST)

    assert received[0].method == "POST"
    assert received[0].url.path == "/apis/argoproj.io/v1alpha1/namespaces/mpp/rollouts"
    assert json.loads(received[0].content) == MANIFEST


def test_in_cluster_api_sends_a_json_merge_patch() -> None:
    received: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200, json=MANIFEST)

    in_cluster_api(httpx.MockTransport(handler)).patch("churn-api", {"spec": {"replicas": 2}})

    assert received[0].method == "PATCH"
    assert received[0].headers["Content-Type"] == "application/merge-patch+json"
    assert json.loads(received[0].content) == {"spec": {"replicas": 2}}


def test_in_cluster_api_raises_on_server_errors() -> None:
    api = in_cluster_api(httpx.MockTransport(lambda _: httpx.Response(503)))

    with pytest.raises(httpx.HTTPStatusError):
        api.get("churn-api")
    with pytest.raises(httpx.HTTPStatusError):
        api.create(MANIFEST)
    with pytest.raises(httpx.HTTPStatusError):
        api.patch("churn-api", {})
