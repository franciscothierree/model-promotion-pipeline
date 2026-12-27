from __future__ import annotations

from typing import Any

import pytest

from mpp import rollout
from tests.fakes import FakeRolloutApi

MANIFEST: dict[str, Any] = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "Rollout",
    "metadata": {"name": "churn-api"},
    "spec": {"template": {"metadata": {"labels": {"app": "churn-api"}}}},
}


def status(generation: int, **fields: object) -> dict[str, object]:
    return {"observedGeneration": str(generation), **fields}


def healthy(generation: int) -> dict[str, object]:
    return status(generation, phase="Healthy", stableRS="abc", currentPodHash="abc")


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
        (healthy(4), rollout.Outcome.HEALTHY),
        (status(4, phase="Degraded", abort=True, stableRS="abc"), rollout.Outcome.ABORTED),
        (status(4, phase="Progressing", stableRS="abc", currentPodHash="def"), None),
        (status(4, phase="Paused", stableRS="abc", currentPodHash="def"), None),
        # Healthy but not yet reconciled: the controller has not seen the new spec.
        (healthy(3), None),
        # Healthy phase while the canary ReplicaSet is not yet the stable one.
        (status(4, phase="Healthy", stableRS="abc", currentPodHash="def"), None),
        ({}, None),
    ],
)
def test_classify(rollout_status: dict[str, object], expected: rollout.Outcome | None) -> None:
    manifest = {"metadata": {"generation": 4}, "status": rollout_status}

    assert rollout.classify(manifest) is expected


def test_wait_returns_healthy_after_the_canary_steps() -> None:
    api = FakeRolloutApi(
        [
            status(1, phase="Progressing", stableRS="abc", currentPodHash="def"),
            status(1, phase="Paused", stableRS="abc", currentPodHash="def"),
            healthy(1),
        ]
    )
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
    api = FakeRolloutApi(
        [
            status(1, phase="Progressing", stableRS="abc", currentPodHash="def"),
            status(1, phase="Degraded", abort=True, message="RolloutAborted: metric failed"),
        ]
    )
    rollout.set_version(api, MANIFEST, 2)

    outcome = rollout.wait(api, "churn-api", timeout_seconds=60, sleep=lambda _: None)

    assert outcome is rollout.Outcome.ABORTED


def test_wait_times_out_when_the_rollout_never_settles() -> None:
    api = FakeRolloutApi()
    rollout.set_version(api, MANIFEST, 2)
    api.rollout["status"] = status(1, phase="Progressing")  # type: ignore[index]
    slept: list[float] = []

    outcome = rollout.wait(api, "churn-api", timeout_seconds=20, poll_seconds=5, sleep=slept.append)

    assert outcome is rollout.Outcome.TIMED_OUT
    assert sum(slept) == 25
