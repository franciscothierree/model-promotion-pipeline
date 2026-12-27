"""Test doubles for the registry and the Kubernetes API."""

from __future__ import annotations

from typing import Any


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
    """Kubernetes fake: stores one Rollout and replays scripted statuses on ``get``."""

    def __init__(self, statuses: list[dict[str, object]] | None = None) -> None:
        self.rollout: dict[str, Any] | None = None
        self.created: list[dict[str, Any]] = []
        self.patches: list[dict[str, Any]] = []
        self.statuses = list(statuses or [])

    def get(self, name: str) -> dict[str, Any] | None:
        if self.rollout is None:
            return None
        if self.statuses:
            self.rollout["status"] = self.statuses.pop(0)
        return self.rollout

    def create(self, manifest: dict[str, Any]) -> None:
        self.created.append(manifest)
        self.rollout = {**manifest, "metadata": {**manifest["metadata"], "generation": 1}}

    def patch(self, name: str, patch: dict[str, Any]) -> None:
        assert self.rollout is not None
        self.patches.append(patch)
        annotations = patch["spec"]["template"]["metadata"]["annotations"]
        self.rollout["spec"]["template"]["metadata"]["annotations"].update(annotations)
        self.rollout["metadata"]["generation"] += 1
