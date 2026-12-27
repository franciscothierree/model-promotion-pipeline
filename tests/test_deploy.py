from __future__ import annotations

from typing import Any

import pytest

from mpp import deploy, registry, rollout
from tests.fakes import FakeRolloutApi, InMemoryAliasStore
from tests.test_rollout import MANIFEST, healthy, status


def promoted(store: InMemoryAliasStore, *versions: int) -> InMemoryAliasStore:
    for version in versions:
        registry.mark_candidate(store, version)
        registry.promote(store)
    return store


def roll_out(api: FakeRolloutApi, store: InMemoryAliasStore) -> bool:
    return deploy.roll_out(api, store, MANIFEST, timeout_seconds=30, poll_seconds=0)


def test_first_deployment_creates_the_rollout(store: InMemoryAliasStore) -> None:
    api = FakeRolloutApi([healthy(1)])

    assert roll_out(api, promoted(store, 1))
    assert rollout.deployed_version(api.created[0]) == 1
    assert store.aliases == {"champion": 1}


def test_successful_canary_keeps_the_promotion(store: InMemoryAliasStore) -> None:
    api = FakeRolloutApi()
    rollout.set_version(api, MANIFEST, 1)
    api.statuses = [status(2, phase="Paused", stableRS="a", currentPodHash="b"), healthy(2)]

    assert roll_out(api, promoted(store, 1, 2))
    assert store.aliases == {"champion": 2, "previous": 1}


def test_aborted_canary_rolls_back_registry_and_rollout(store: InMemoryAliasStore) -> None:
    api = FakeRolloutApi()
    rollout.set_version(api, MANIFEST, 1)
    api.statuses = [
        status(2, phase="Progressing", stableRS="a", currentPodHash="b"),
        status(2, phase="Degraded", abort=True, stableRS="a", currentPodHash="b"),
        healthy(3),
    ]

    assert not roll_out(api, promoted(store, 1, 2))
    assert store.aliases == {"champion": 1}
    assert store.tags[2][registry.STATUS_TAG] == "rolled_back"
    assert store.tags[2]["mpp.rollback_reason"] == "canary aborted"
    rollback_patch: dict[str, Any] = api.patches[-1]
    assert rollout.deployed_version(rollback_patch) == 1


def test_failed_first_deployment_has_nothing_to_roll_back_to(
    store: InMemoryAliasStore,
) -> None:
    api = FakeRolloutApi([status(1, phase="Degraded", abort=True)])

    assert not roll_out(api, promoted(store, 1))
    assert store.aliases == {"champion": 1}
    assert api.patches == []


def test_deploy_without_champion_is_an_error(store: InMemoryAliasStore) -> None:
    with pytest.raises(registry.RegistryStateError, match="no champion"):
        roll_out(FakeRolloutApi(), store)
