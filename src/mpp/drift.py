"""Input drift between the champion's training data and live traffic."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from evidently import Report
from evidently.presets import DataDriftPreset
from prometheus_client import CollectorRegistry, Gauge

from mpp.schema import RAW_COLUMNS

MIN_CURRENT_ROWS = 300
_COUNT_METRIC_TYPE = "evidently:metric_v2:DriftedColumnsCount"


class InsufficientDataError(ValueError):
    """Too few live records to compare distributions."""


@dataclass(frozen=True)
class DriftResult:
    """Summary of one drift check and the full Evidently report."""

    drifted_columns: int
    drift_share: float
    report_html: str


def compute_drift(reference: pd.DataFrame, current: pd.DataFrame) -> DriftResult:
    """Run Evidently's data-drift preset on the raw input columns."""
    if len(current) < MIN_CURRENT_ROWS:
        raise InsufficientDataError(
            f"{len(current)} live records, need at least {MIN_CURRENT_ROWS}"
        )
    columns = list(RAW_COLUMNS)
    snapshot = Report([DataDriftPreset()]).run(current[columns], reference[columns])
    summary = next(
        metric["value"]
        for metric in snapshot.dict()["metrics"]
        if metric["config"]["type"] == _COUNT_METRIC_TYPE
    )
    return DriftResult(
        drifted_columns=int(summary["count"]),
        drift_share=float(summary["share"]),
        report_html=snapshot.get_html_str(as_iframe=False),
    )


def drift_metrics(result: DriftResult, reference_version: int) -> CollectorRegistry:
    """Prometheus metrics for one drift check, ready to push to the Pushgateway."""
    registry = CollectorRegistry()
    Gauge(
        "mpp_drift_share",
        "Share of input columns whose distribution drifted from the training data.",
        registry=registry,
    ).set(result.drift_share)
    Gauge(
        "mpp_drifted_columns",
        "Number of input columns flagged as drifted.",
        registry=registry,
    ).set(result.drifted_columns)
    Gauge(
        "mpp_drift_reference_model_version",
        "Model version whose training data was the reference.",
        registry=registry,
    ).set(reference_version)
    Gauge(
        "mpp_drift_last_check_timestamp_seconds",
        "Unix time of the last completed drift check.",
        registry=registry,
    ).set_to_current_time()
    return registry
