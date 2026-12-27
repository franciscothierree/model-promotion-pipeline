"""Deploy step: roll the champion out and undo the promotion if the canary fails.

The gate moves the ``champion`` alias before this step runs, so the registry
describes what should serve, not what does. The version to return to is
therefore read from the Rollout itself, before it is patched.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Callable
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
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Deploy the champion; if that fails, restore the Rollout and the registry.

    Returns ``True`` when the champion serves all traffic. An error raised
    while deploying triggers the same restore and is then re-raised; if the
    Rollout cannot even be read, only the registry is rolled back.
    """
    champion = store.get_alias(registry.CHAMPION)
    if champion is None:
        raise registry.RegistryStateError("no champion to deploy")
    name = manifest["metadata"]["name"]
    try:
        live = api.get(name)
    except Exception:
        # Nothing was patched, so only the promotion has to be undone.
        log.exception("could not read the Rollout before deploying v%d", champion)
        if store.get_alias(registry.PREVIOUS) is not None:
            restored = registry.rollback(store, "deploy step error").champion
            log.warning("registry rolled back: champion alias is v%d again", restored)
        raise
    serving = None if live is None else rollout.deployed_version(live)
    wait = functools.partial(
        rollout.wait,
        api,
        name,
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
        sleep=sleep,
        clock=clock,
        on_progress=log.info,
    )
    restore = functools.partial(
        _restore, api, store, manifest, failed=champion, serving=serving, wait=wait
    )

    log.info("rolling out v%d (currently deployed: %s)", champion, _label(serving))
    try:
        rollout.set_version(api, manifest, champion)
        outcome = wait()
    except Exception:
        log.exception("rollout of v%d raised", champion)
        restore(reason="deploy step error")
        raise
    if outcome is rollout.Outcome.HEALTHY:
        log.info("rollout complete: v%d serves 100%% of traffic", champion)
        return True

    log.error("rollout of v%d ended as %s", champion, outcome.value)
    restore(reason=f"canary {outcome.value}")
    return False


def _restore(
    api: rollout.RolloutApi,
    store: registry.AliasStore,
    manifest: rollout.Manifest,
    *,
    failed: int,
    serving: int | None,
    reason: str,
    wait: Callable[[], rollout.Outcome],
) -> None:
    """Put the Rollout back on the version it served and roll the registry back.

    ``serving`` is what the Rollout asked for before this deployment. It is
    unusable when there was no Rollout, or when a re-run of this step found
    the failed version already in place; the registry's ``previous`` is then
    the only candidate left.
    """
    restored = None
    if store.get_alias(registry.PREVIOUS) is not None:
        restored = registry.rollback(store, reason).champion
        log.warning("registry rolled back: champion alias is v%d again", restored)
    target = restored if serving in (None, failed) else serving
    if target is None:
        log.error("no previous version to roll back to")
        return
    if restored != target:
        log.warning(
            "registry and Rollout disagree: champion alias is %s, Rollout returns to v%d",
            _label(failed if restored is None else restored),
            target,
        )
    rollout.set_version(api, manifest, target)
    log.warning("rollout back on v%d: %s", target, wait().value)


def _label(version: int | None) -> str:
    return "nothing" if version is None else f"v{version}"


def run(namespace: str, manifest_path: Path, timeout_seconds: float) -> bool:
    """In-cluster entry point for :func:`roll_out`."""
    manifest: rollout.Manifest = yaml.safe_load(manifest_path.read_text())
    return roll_out(
        rollout.InClusterRolloutApi(namespace),
        MlflowAliasStore(MlflowClient(), MODEL_NAME),
        manifest,
        timeout_seconds,
    )
