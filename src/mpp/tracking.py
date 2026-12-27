"""MLflow adapters: the registry alias store, artifact paths and artifact helpers."""

from __future__ import annotations

import io

import mlflow
import pandas as pd
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

TRAIN_FILE = "data/train.csv"
TEST_FILE = "data/test.csv"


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
            if _is_unset_alias(error):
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


def _is_unset_alias(error: MlflowException) -> bool:
    """True for the two ways MLflow says "nothing there": no model, or no such alias.

    A missing alias is reported as ``INVALID_PARAMETER_VALUE`` ("... alias x not
    found"), the same code as a malformed alias name, hence the message check.
    """
    if error.error_code == "RESOURCE_DOES_NOT_EXIST":
        return True
    return error.error_code == "INVALID_PARAMETER_VALUE" and "not found" in str(error)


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
