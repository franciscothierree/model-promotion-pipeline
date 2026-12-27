from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
import pytest

from mpp import deploy, registry, rollout
from tests.fakes import FakeClock, FakeRolloutApi, InMemoryAliasStore, Reply
from tests.test_rollout import ABORTED, HEALTHY, MANIFEST, PAUSED, PROGRESSING


def promoted(store: InMemoryAliasStore, *versions: int) -> InMemoryAliasStore:
    for version in versions:
        registry.mark_candidate(store, version)
        registry.promote(store)
    return store


def serving(version: int, *script: Sequence[Reply]) -> FakeRolloutApi:
    """A Rollout already on ``version``; ``script`` plays from the next patch on."""
    api = FakeRolloutApi()
    rollout.set_version(api, MANIFEST, version)
    api.script = list(script)
    return api


def roll_out(api: FakeRolloutApi, store: InMemoryAliasStore) -> bool:
    clock = FakeClock()
    return deploy.roll_out(api, store, MANIFEST, timeout_seconds=30, sleep=clock.sleep, clock=clock)


def deployed(api: FakeRolloutApi) -> int | None:
    assert api.rollout is not None
    return rollout.deployed_version(api.rollout)


def test_first_deployment_creates_the_rollout(store: InMemoryAliasStore) -> None:
    api = FakeRolloutApi([HEALTHY])

    assert roll_out(api, promoted(store, 1))
    assert rollout.deployed_version(api.created[0]) == 1
    assert store.aliases == {"champion": 1}


def test_successful_canary_keeps_the_promotion(store: InMemoryAliasStore) -> None:
    api = serving(1, [PAUSED, HEALTHY])

    assert roll_out(api, promoted(store, 1, 2))
    assert deployed(api) == 2
    assert store.aliases == {"champion": 2, "previous": 1}


def test_aborted_canary_rolls_back_registry_and_rollout(store: InMemoryAliasStore) -> None:
    api = serving(1, [PROGRESSING, ABORTED], [HEALTHY])

    assert not roll_out(api, promoted(store, 1, 2))
    assert store.aliases == {"champion": 1}
    assert store.tags[2][registry.STATUS_TAG] == "rolled_back"
    assert store.tags[2]["mpp.rollback_reason"] == "canary aborted"
    assert [rollout.deployed_version(patch) for patch in api.patches] == [2, 1]


def test_rollback_returns_to_the_deployed_version_not_to_a_previous_that_never_served(
    store: InMemoryAliasStore, caplog: pytest.LogCaptureFixture
) -> None:
    # v2 was promoted but its deploy step died before the Rollout moved, so the
    # Rollout still serves v1 while the registry calls v2 the previous champion.
    api = serving(1, [PROGRESSING, ABORTED], [HEALTHY])

    assert not roll_out(api, promoted(store, 1, 2, 3))
    assert [rollout.deployed_version(patch) for patch in api.patches] == [3, 1]
    assert deployed(api) == 1
    assert store.aliases == {"champion": 2}
    assert store.tags[3][registry.STATUS_TAG] == "rolled_back"
    assert "champion alias is v2, Rollout returns to v1" in caplog.text


def test_timed_out_canary_rolls_back_registry_and_rollout(store: InMemoryAliasStore) -> None:
    api = serving(1, [PROGRESSING], [HEALTHY])

    assert not roll_out(api, promoted(store, 1, 2))
    assert store.aliases == {"champion": 1}
    assert store.tags[2]["mpp.rollback_reason"] == "canary timed_out"
    assert deployed(api) == 1


def test_rerun_on_a_failed_version_falls_back_to_the_registry(store: InMemoryAliasStore) -> None:
    # The step is re-run after it already moved the Rollout to v2: what the
    # Rollout asks for is the failed version itself, so it cannot be the target.
    api = serving(2, [ABORTED], [HEALTHY])

    assert not roll_out(api, promoted(store, 1, 2))
    assert store.aliases == {"champion": 1}
    assert deployed(api) == 1


def test_failed_first_deployment_has_nothing_to_roll_back_to(
    store: InMemoryAliasStore,
) -> None:
    api = FakeRolloutApi([ABORTED])

    assert not roll_out(api, promoted(store, 1))
    assert store.aliases == {"champion": 1}
    assert api.patches == []


def test_api_failure_mid_canary_does_not_decide_the_rollout(store: InMemoryAliasStore) -> None:
    api = serving(1, [PROGRESSING, httpx.ConnectError("connection refused"), HEALTHY])

    assert roll_out(api, promoted(store, 1, 2))
    assert store.aliases == {"champion": 2, "previous": 1}
    assert deployed(api) == 2


def test_error_while_waiting_still_rolls_back(store: InMemoryAliasStore) -> None:
    api = serving(1, [PROGRESSING, RuntimeError("unexpected"), PROGRESSING], [HEALTHY])

    with pytest.raises(RuntimeError, match="unexpected"):
        roll_out(api, promoted(store, 1, 2))

    assert store.aliases == {"champion": 1}
    assert store.tags[2]["mpp.rollback_reason"] == "deploy step error"
    assert deployed(api) == 1


class UnreachableApi(FakeRolloutApi):
    """An API server that answers nothing, from the first call on."""

    def get(self, name: str) -> dict[str, Any] | None:
        raise httpx.ConnectError("connection refused")


def test_error_before_the_rollout_is_read_undoes_the_promotion(store: InMemoryAliasStore) -> None:
    api = UnreachableApi()

    with pytest.raises(httpx.ConnectError):
        roll_out(api, promoted(store, 1, 2))

    assert store.aliases == {"champion": 1}
    assert store.tags[2][registry.STATUS_TAG] == "rolled_back"
    assert api.created == []
    assert api.patches == []


def test_deploy_without_champion_is_an_error(store: InMemoryAliasStore) -> None:
    with pytest.raises(registry.RegistryStateError, match="no champion"):
        roll_out(FakeRolloutApi(), store)
