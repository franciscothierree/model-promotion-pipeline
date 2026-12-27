"""MLflow adapters: the registry alias store and artifact helpers."""

from __future__ import annotations

import io

import mlflow
import pandas as pd
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

_NOT_FOUND_CODES = frozenset({"RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE"})


class MlflowAliasStore:
    """:class:`mpp.registry.AliasStore` backed by the MLflow model registry."""

    def __init__(self, client: MlflowClient, model_name: str) -> None:
        self._client = client
        self._name = model_name

    def get_alias(self, alias: str) -> int | None:
        """Return the version behind ``alias`` or ``None`` when it is unset."""
        try:
            version = self._client.get_model_version_by_alias(self._name, alias)
        except MlflowException as error:
            if error.error_code in _NOT_FOUND_CODES:
                return None
            raise
        return int(version.version)

    def set_alias(self, alias: str, version: int) -> None:
        """Point ``alias`` at ``version``."""
        self._client.set_registered_model_alias(self._name, alias, str(version))

    def delete_alias(self, alias: str) -> None:
        """Remove ``alias``."""
        self._client.delete_registered_model_alias(self._name, alias)

    def set_tag(self, version: int, key: str, value: str) -> None:
        """Tag a model version."""
        self._client.set_model_version_tag(self._name, str(version), key, value)


def log_frame(frame: pd.DataFrame, artifact_file: str) -> None:
    """Store a frame as CSV in the active run."""
    mlflow.log_text(frame.to_csv(index=False), artifact_file)


def load_frame(run_id: str, artifact_file: str) -> pd.DataFrame:
    """Read back a frame stored with :func:`log_frame`."""
    text: str = mlflow.artifacts.load_text(f"runs:/{run_id}/{artifact_file}")
    return pd.read_csv(io.StringIO(text))


def model_input_schema(model_uri: str) -> tuple[tuple[str, str], ...]:
    """Column names and types from the signature logged with the model."""
    signature = mlflow.models.get_model_info(model_uri).signature
    if signature is None:
        return ()
    columns = signature.inputs.to_dict()
    return tuple((str(column["name"]), str(column["type"])) for column in columns)
