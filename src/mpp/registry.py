"""Registry state machine built on model-version aliases.

A model version moves through three aliases::

    candidate --promote--> champion --(next promote)--> previous
                              ^                            |
                              +--------- rollback ---------+

``candidate`` is what the pipeline just registered, ``champion`` is what serving
loads, and ``previous`` is the last champion, kept so a failed rollout can be
undone without retraining. The functions only need an :class:`AliasStore`, so
the transitions are tested without a tracking server.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

CANDIDATE = "candidate"
CHAMPION = "champion"
PREVIOUS = "previous"
STATUS_TAG = "mpp.status"


class RegistryStateError(RuntimeError):
    """A transition was requested from a state that does not allow it."""


class AliasStore(Protocol):
    """The subset of a model registry the state machine needs."""

    def get_alias(self, alias: str) -> int | None:
        """Return the version ``alias`` points to, or ``None`` if it is unset."""
        ...

    def set_alias(self, alias: str, version: int) -> None:
        """Point ``alias`` at ``version``."""
        ...

    def delete_alias(self, alias: str) -> None:
        """Remove ``alias``; removing an unset alias is not an error."""
        ...

    def set_tag(self, version: int, key: str, value: str) -> None:
        """Attach a tag to a model version."""
        ...


@dataclass(frozen=True)
class Promotion:
    """Result of a promotion: the new champion and the one it replaced."""

    champion: int
    previous: int | None


def mark_candidate(store: AliasStore, version: int) -> None:
    """Enter the state machine: a freshly registered version becomes the candidate."""
    store.set_alias(CANDIDATE, version)
    store.set_tag(version, STATUS_TAG, CANDIDATE)


def promote(store: AliasStore) -> Promotion:
    """Make the candidate the champion and keep the old champion as ``previous``."""
    candidate = store.get_alias(CANDIDATE)
    if candidate is None:
        raise RegistryStateError("no candidate to promote")
    old_champion = store.get_alias(CHAMPION)
    if old_champion is not None and old_champion != candidate:
        store.set_alias(PREVIOUS, old_champion)
        store.set_tag(old_champion, STATUS_TAG, PREVIOUS)
    store.set_alias(CHAMPION, candidate)
    store.set_tag(candidate, STATUS_TAG, CHAMPION)
    store.delete_alias(CANDIDATE)
    return Promotion(champion=candidate, previous=old_champion)


def reject(store: AliasStore, reason: str) -> int:
    """Drop the candidate without touching the champion; return the rejected version."""
    candidate = store.get_alias(CANDIDATE)
    if candidate is None:
        raise RegistryStateError("no candidate to reject")
    store.set_tag(candidate, STATUS_TAG, "rejected")
    store.set_tag(candidate, "mpp.rejection_reason", reason)
    store.delete_alias(CANDIDATE)
    return candidate


def rollback(store: AliasStore, reason: str) -> Promotion:
    """Restore the previous champion after a failed rollout."""
    failed = store.get_alias(CHAMPION)
    restored = store.get_alias(PREVIOUS)
    if failed is None or restored is None:
        raise RegistryStateError("rollback needs both a champion and a previous champion")
    store.set_alias(CHAMPION, restored)
    store.set_tag(restored, STATUS_TAG, CHAMPION)
    store.set_tag(failed, STATUS_TAG, "rolled_back")
    store.set_tag(failed, "mpp.rollback_reason", reason)
    store.delete_alias(PREVIOUS)
    return Promotion(champion=restored, previous=None)
