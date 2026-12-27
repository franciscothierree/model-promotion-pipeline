"""Test doubles for the registry, the Kubernetes API and the clock."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

Reply = dict[str, object] | Exception


class InMemoryAliasStore:
    """Registry fake: aliases and tags in dictionaries."""

    def __init__(self) -> None:
        self.aliases: dict[str, int] = {}
        self.tags: dict[int, dict[str, str]] = {}

    def get_alias(self, alias: str) -> int | None:
        return self.aliases.get(alias)

    def set_alias(self, alias: str, version: int) -> None:
        self.aliases[alias] = version

    def delete_alias(self, alias: str) -> None:
        self.aliases.pop(alias, None)

    def set_tag(self, version: int, key: str, value: str) -> None:
        self.tags.setdefault(version, {})[key] = value


class FakeRolloutApi:
    """Kubernetes fake: stores one Rollout and replays a script on ``get``.

    The script holds one list of replies per write (create or patch), in order.
    After a write, each ``get`` replays the next reply of that write's list and
    keeps repeating the last one. A status reply is stamped with the current
    generation, as the controller would, unless it sets ``observedGeneration``
    itself; an exception reply is raised.
    """

    def __init__(self, *script: Sequence[Reply]) -> None:
        self.rollout: dict[str, Any] | None = None
        self.created: list[dict[str, Any]] = []
        self.patches: list[dict[str, Any]] = []
        self.script = list(script)
        self._replies: list[Reply] = []

    def get(self, name: str) -> dict[str, Any] | None:
        if self.rollout is None:
            return None
        if self._replies:
            reply = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
            if isinstance(reply, Exception):
                raise reply
            generation = str(self.rollout["metadata"]["generation"])
            self.rollout["status"] = {"observedGeneration": generation, **reply}
        return self.rollout

    def create(self, manifest: dict[str, Any]) -> None:
        self.created.append(manifest)
        self.rollout = {**manifest, "metadata": {**manifest["metadata"], "generation": 1}}
        self._start_next_replies()

    def patch(self, name: str, patch: dict[str, Any]) -> None:
        assert self.rollout is not None
        self.patches.append(patch)
        annotations = patch["spec"]["template"]["metadata"]["annotations"]
        self.rollout["spec"]["template"]["metadata"]["annotations"].update(annotations)
        self.rollout["metadata"]["generation"] += 1
        self._start_next_replies()

    def _start_next_replies(self) -> None:
        self._replies = list(self.script.pop(0)) if self.script else []


class FakeClock:
    """Monotonic clock that only moves when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds
