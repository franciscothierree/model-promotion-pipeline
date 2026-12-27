"""Shared fixtures and fakes."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest

from mpp.data import generate
from tests.fakes import InMemoryAliasStore


@pytest.fixture
def store() -> InMemoryAliasStore:
    return InMemoryAliasStore()


@pytest.fixture(scope="session")
def baseline() -> pd.DataFrame:
    return generate(4000, seed=1, regime="baseline")


@pytest.fixture(scope="session")
def drifted() -> pd.DataFrame:
    return generate(4000, seed=2, regime="drifted")


@pytest.fixture
def tracking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A real MLflow tracking store and registry on local disk."""
    import mlflow  # noqa: PLC0415

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR", "false")
    previous = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{tmp_path}/mlflow.db")
    yield
    mlflow.set_tracking_uri(previous)
