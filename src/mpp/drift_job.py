"""Drift job: sample live inputs, compare with training data, export a metric."""

from __future__ import annotations

import logging

import httpx
import mlflow
import pandas as pd
from mlflow import MlflowClient
from prometheus_client import push_to_gateway

from mpp import MODEL_NAME, registry
from mpp.drift import MIN_CURRENT_ROWS, DriftResult, compute_drift, drift_metrics
from mpp.pipeline import TRAIN_FILE
from mpp.tracking import MlflowAliasStore, load_frame

log = logging.getLogger(__name__)
EXPERIMENT = "drift-monitoring"
REPORT_FILE = "drift_report.html"
SAMPLE_ATTEMPTS = 8


def sample_live_inputs(serving_url: str, attempts: int = SAMPLE_ATTEMPTS) -> pd.DataFrame:
    """Fetch recent inputs; retry so a freshly started replica is not the only source."""
    best = pd.DataFrame()
    with httpx.Client(timeout=10.0) as client:
        for _ in range(attempts):
            response = client.get(f"{serving_url}/recent")
            response.raise_for_status()
            frame = pd.DataFrame(response.json())
            if len(frame) > len(best):
                best = frame
            if len(best) >= MIN_CURRENT_ROWS:
                break
    return best


def run(serving_url: str, pushgateway: str) -> DriftResult:
    """Compare live inputs with the champion's training data and publish the result."""
    client = MlflowClient()
    champion = MlflowAliasStore(client, MODEL_NAME).get_alias(registry.CHAMPION)
    if champion is None:
        raise registry.RegistryStateError("no champion: nothing to compare against")
    run_id = client.get_model_version(MODEL_NAME, str(champion)).run_id
    if run_id is None:
        raise registry.RegistryStateError(f"v{champion} has no source run")

    result = compute_drift(load_frame(run_id, TRAIN_FILE), sample_live_inputs(serving_url))
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"reference-v{champion}"):
        mlflow.log_metrics(
            {"drift_share": result.drift_share, "drifted_columns": result.drifted_columns}
        )
        mlflow.log_param("reference_model_version", champion)
        mlflow.log_text(result.report_html, REPORT_FILE)
    push_to_gateway(pushgateway, job="drift-check", registry=drift_metrics(result, champion))
    log.info(
        "drift check against v%d training data: %d columns drifted, share %.2f",
        champion,
        result.drifted_columns,
        result.drift_share,
    )
    return result
