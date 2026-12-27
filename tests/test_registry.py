from __future__ import annotations

import pytest

from mpp import registry
from tests.fakes import InMemoryAliasStore


def test_first_promotion_has_no_previous(store: InMemoryAliasStore) -> None:
    registry.mark_candidate(store, 1)

    promotion = registry.promote(store)

    assert promotion == registry.Promotion(champion=1, previous=None)
    assert store.aliases == {"champion": 1}
    assert store.tags[1][registry.STATUS_TAG] == "champion"


def test_promotion_keeps_the_old_champion_as_previous(store: InMemoryAliasStore) -> None:
    registry.mark_candidate(store, 1)
    registry.promote(store)
    registry.mark_candidate(store, 2)

    promotion = registry.promote(store)

    assert promotion == registry.Promotion(champion=2, previous=1)
    assert store.aliases == {"champion": 2, "previous": 1}
    assert store.tags[1][registry.STATUS_TAG] == "previous"


def test_only_the_last_replaced_champion_is_tagged_previous(store: InMemoryAliasStore) -> None:
    for version in (1, 2, 3):
        registry.mark_candidate(store, version)
        registry.promote(store)

    statuses = {version: tags[registry.STATUS_TAG] for version, tags in store.tags.items()}
    assert statuses == {1: "retired", 2: "previous", 3: "champion"}
    assert store.aliases == {"champion": 3, "previous": 2}


def test_promoting_the_current_champion_again_replaces_nothing(store: InMemoryAliasStore) -> None:
    for version in (1, 2):
        registry.mark_candidate(store, version)
        registry.promote(store)
    registry.mark_candidate(store, 2)

    promotion = registry.promote(store)

    assert promotion == registry.Promotion(champion=2, previous=None)
    assert store.aliases == {"champion": 2, "previous": 1}
    assert store.tags[1][registry.STATUS_TAG] == "previous"


def test_promote_without_candidate_is_an_error(store: InMemoryAliasStore) -> None:
    with pytest.raises(registry.RegistryStateError, match="no candidate"):
        registry.promote(store)


def test_reject_leaves_the_champion_alone(store: InMemoryAliasStore) -> None:
    registry.mark_candidate(store, 1)
    registry.promote(store)
    registry.mark_candidate(store, 2)

    rejected = registry.reject(store, "beats_champion")

    assert rejected == 2
    assert store.aliases == {"champion": 1}
    assert store.tags[2] == {
        registry.STATUS_TAG: "rejected",
        "mpp.rejection_reason": "beats_champion",
    }


def test_rollback_restores_the_previous_champion(store: InMemoryAliasStore) -> None:
    for version in (1, 2):
        registry.mark_candidate(store, version)
        registry.promote(store)

    promotion = registry.rollback(store, "canary aborted")

    assert promotion.champion == 1
    assert store.aliases == {"champion": 1}
    assert store.tags[2][registry.STATUS_TAG] == "rolled_back"
    assert store.tags[2]["mpp.rollback_reason"] == "canary aborted"
    assert store.tags[1][registry.STATUS_TAG] == "champion"


def test_rollback_cannot_be_applied_twice(store: InMemoryAliasStore) -> None:
    for version in (1, 2):
        registry.mark_candidate(store, version)
        registry.promote(store)
    registry.rollback(store, "canary aborted")

    with pytest.raises(registry.RegistryStateError):
        registry.rollback(store, "again")


def test_rollback_without_history_is_an_error(store: InMemoryAliasStore) -> None:
    registry.mark_candidate(store, 1)
    registry.promote(store)

    with pytest.raises(registry.RegistryStateError):
        registry.rollback(store, "canary aborted")
