"""Drive an Argo Rollout to a model version and report how the canary ended.

The pod template carries the model version in an annotation; changing it is
what starts a canary. :func:`set_version` and :func:`wait` only need a :class:`RolloutApi`, so the
decision logic is tested against a fake API server.
"""

from __future__ import annotations

import enum
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import httpx

VERSION_ANNOTATION = "mpp.dev/model-version"
_GROUP_PATH = "/apis/argoproj.io/v1alpha1"
_SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")

Manifest = dict[str, Any]


class Outcome(enum.Enum):
    """Terminal states of a deployment attempt."""

    HEALTHY = "healthy"
    ABORTED = "aborted"
    TIMED_OUT = "timed_out"


class RolloutApi(Protocol):
    """The three Kubernetes calls the deployer makes."""

    def get(self, name: str) -> Manifest | None:
        """Return the Rollout or ``None`` if it does not exist."""
        ...

    def create(self, manifest: Manifest) -> None:
        """Create the Rollout."""
        ...

    def patch(self, name: str, patch: Manifest) -> None:
        """Apply a JSON merge patch to the Rollout."""
        ...


def with_version(manifest: Manifest, version: int) -> Manifest:
    """Return a copy of ``manifest`` whose pod template pins ``version``."""
    patched: Manifest = {**manifest, "spec": {**manifest["spec"]}}
    template = {**patched["spec"]["template"]}
    metadata = {**template.get("metadata", {})}
    metadata["annotations"] = {
        **metadata.get("annotations", {}),
        VERSION_ANNOTATION: str(version),
    }
    template["metadata"] = metadata
    patched["spec"]["template"] = template
    return patched


def deployed_version(rollout: Manifest) -> int | None:
    """Model version the Rollout's pod template currently asks for."""
    annotations = rollout["spec"]["template"].get("metadata", {}).get("annotations", {})
    value = annotations.get(VERSION_ANNOTATION)
    return None if value is None else int(value)


def classify(rollout: Manifest) -> Outcome | None:
    """Map a Rollout's status to an outcome, or ``None`` while it is in flight."""
    status = rollout.get("status", {})
    if str(status.get("observedGeneration", "")) != str(rollout["metadata"].get("generation")):
        return None
    if status.get("abort"):
        return Outcome.ABORTED
    settled = status.get("stableRS") and status.get("stableRS") == status.get("currentPodHash")
    if status.get("phase") == "Healthy" and settled:
        return Outcome.HEALTHY
    return None


def set_version(api: RolloutApi, manifest: Manifest, version: int) -> None:
    """Create the Rollout at ``version`` or move the existing one to it."""
    name = manifest["metadata"]["name"]
    if api.get(name) is None:
        api.create(with_version(manifest, version))
        return
    api.patch(
        name,
        {"spec": {"template": {"metadata": {"annotations": {VERSION_ANNOTATION: str(version)}}}}},
    )


def wait(
    api: RolloutApi,
    name: str,
    *,
    timeout_seconds: float,
    poll_seconds: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    on_progress: Callable[[str], None] = lambda _message: None,
) -> Outcome:
    """Poll the Rollout until it is healthy, aborted, or the timeout expires.

    A failed API call is reported and polling goes on: a canary lasts minutes
    and one unreachable API server must not decide its outcome.
    """
    deadline = clock() + timeout_seconds
    last_message = ""
    while clock() < deadline:
        rollout, message = _poll(api, name)
        if message != last_message:
            on_progress(message)
            last_message = message
        outcome = None if rollout is None else classify(rollout)
        if outcome is not None:
            return outcome
        sleep(poll_seconds)
    return Outcome.TIMED_OUT


def _poll(api: RolloutApi, name: str) -> tuple[Manifest | None, str]:
    """Read the Rollout once; return it, if it could be read, with a progress line."""
    try:
        rollout = api.get(name)
    except httpx.HTTPError as error:
        return None, f"API call failed, still polling: {error!r}"
    if rollout is None:
        return None, "rollout not found yet"
    return rollout, describe(rollout)


def describe(rollout: Manifest) -> str:
    """One-line progress summary for logs."""
    status = rollout.get("status", {})
    updated = f"{status.get('updatedReplicas', 0)}/{rollout['spec'].get('replicas', 1)}"
    return (
        f"phase={status.get('phase', 'Pending')} step={status.get('currentStepIndex')} "
        f"updated={updated} message={status.get('message', '')!r}"
    )


def service_account_client() -> httpx.Client:
    """HTTP client for the API server, authenticated with the mounted service account."""
    token = (_SERVICE_ACCOUNT / "token").read_text()
    return httpx.Client(
        base_url="https://kubernetes.default.svc",
        headers={"Authorization": f"Bearer {token}"},
        verify=str(_SERVICE_ACCOUNT / "ca.crt"),
        timeout=10.0,
    )


class InClusterRolloutApi:
    """:class:`RolloutApi` that talks to the API server with the pod's service account."""

    def __init__(self, namespace: str, client: httpx.Client | None = None) -> None:
        self._client = service_account_client() if client is None else client
        self._collection = f"{_GROUP_PATH}/namespaces/{namespace}/rollouts"

    def get(self, name: str) -> Manifest | None:
        """Return the Rollout or ``None`` on 404."""
        response = self._client.get(f"{self._collection}/{name}")
        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        response.raise_for_status()
        body: Manifest = response.json()
        return body

    def create(self, manifest: Manifest) -> None:
        """POST the Rollout."""
        self._client.post(self._collection, json=manifest).raise_for_status()

    def patch(self, name: str, patch: Manifest) -> None:
        """Merge-patch the Rollout."""
        self._client.patch(
            f"{self._collection}/{name}",
            json=patch,
            headers={"Content-Type": "application/merge-patch+json"},
        ).raise_for_status()
