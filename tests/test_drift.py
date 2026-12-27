from __future__ import annotations

import time

import pandas as pd
import pytest

from mpp.data import generate
from mpp.drift import InsufficientDataError, compute_drift, drift_metrics


def test_same_regime_shows_no_drift(baseline: pd.DataFrame) -> None:
    result = compute_drift(baseline, generate(600, seed=50, regime="baseline"))

    assert result.drifted_columns == 0
    assert result.drift_share == 0.0


def test_drifted_traffic_is_detected(baseline: pd.DataFrame) -> None:
    result = compute_drift(baseline, generate(600, seed=50, regime="drifted"))

    assert result.drift_share >= 0.5
    assert "<html" in result.report_html.lower()


def test_retraining_on_drifted_data_clears_the_signal(drifted: pd.DataFrame) -> None:
    result = compute_drift(drifted, generate(600, seed=50, regime="drifted"))

    assert result.drift_share == 0.0


def test_too_few_live_records_is_an_error(baseline: pd.DataFrame) -> None:
    with pytest.raises(InsufficientDataError, match="need at least 300"):
        compute_drift(baseline, baseline.head(10))


def test_metrics_carry_the_result_and_the_reference_version(baseline: pd.DataFrame) -> None:
    result = compute_drift(baseline, generate(600, seed=50, regime="drifted"))

    registry = drift_metrics(result, reference_version=4)

    assert registry.get_sample_value("mpp_drift_share") == result.drift_share
    assert registry.get_sample_value("mpp_drifted_columns") == result.drifted_columns
    assert registry.get_sample_value("mpp_drift_reference_model_version") == 4
    # The alert ignores a result whose timestamp is older than 25 minutes.
    assert registry.get_sample_value("mpp_drift_last_check_timestamp_seconds") == pytest.approx(
        time.time(), abs=60
    )
