"""Deploy step: roll the champion out and undo the promotion if the canary fails."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml
from mlflow import MlflowClient

from mpp import MODEL_NAME, registry, rollout
from mpp.tracking import MlflowAliasStore

log = logging.getLogger(__name__)


def roll_out(
    api: rollout.RolloutApi,
    store: registry.AliasStore,
    manifest: rollout.Manifest,
    timeout_seconds: float,
    poll_seconds: float = 5.0,
) -> bool:
    """Deploy the champion; on a failed canary restore registry and Rollout.

    Returns ``True`` when the champion serves all traffic.
    """
    champion = store.get_alias(registry.CHAMPION)
    if champion is None:
        raise registry.RegistryStateError("no champion to deploy")
    name = manifest["metadata"]["name"]

    log.info("rolling out v%d", champion)
    rollout.set_version(api, manifest, champion)
    outcome = rollout.wait(
        api,
        name,
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
        on_progress=log.info,
    )
    if outcome is rollout.Outcome.HEALTHY:
        log.info("rollout complete: v%d serves 100%% of traffic", champion)
        return True

    log.error("rollout of v%d ended as %s", champion, outcome.value)
    if store.get_alias(registry.PREVIOUS) is None:
        log.error("no previous champion to roll back to")
        return False
    restored = registry.rollback(store, f"canary {outcome.value}").champion
    log.warning("registry rolled back: champion alias is v%d again", restored)
    rollout.set_version(api, manifest, restored)
    settled = rollout.wait(
        api,
        name,
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
        on_progress=log.info,
    )
    log.warning("rollout back on v%d: %s", restored, settled.value)
    return False


def run(namespace: str, manifest_path: Path, timeout_seconds: float) -> bool:
    """In-cluster entry point for :func:`roll_out`."""
    manifest: rollout.Manifest = yaml.safe_load(manifest_path.read_text())
    return roll_out(
        rollout.InClusterRolloutApi(namespace),
        MlflowAliasStore(MlflowClient(), MODEL_NAME),
        manifest,
        timeout_seconds,
    )
