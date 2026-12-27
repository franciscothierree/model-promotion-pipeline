"""Reproducibility metadata recorded on every run and model version."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

UNKNOWN = "unknown"


@dataclass(frozen=True)
class Provenance:
    """The three facts needed to rebuild a run: data, code and image."""

    data_hash: str
    git_commit: str
    image_digest: str

    def as_tags(self) -> dict[str, str]:
        """MLflow tag form."""
        return {
            "mpp.data_hash": self.data_hash,
            "mpp.git_commit": self.git_commit,
            "mpp.image_digest": self.image_digest,
        }


def from_environment(data_hash: str, environ: Mapping[str, str] | None = None) -> Provenance:
    """Read code commit and image digest injected into the pod by the build."""
    env = os.environ if environ is None else environ
    return Provenance(
        data_hash=data_hash,
        git_commit=env.get("MPP_GIT_COMMIT", UNKNOWN),
        image_digest=env.get("MPP_IMAGE_DIGEST", UNKNOWN),
    )
