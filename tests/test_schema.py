from __future__ import annotations

import pandas as pd
import pytest

from mpp.schema import validate_inputs, validate_training_frame


def test_missing_column_is_reported(baseline: pd.DataFrame) -> None:
    problems = validate_training_frame(baseline.drop(columns=["usage_gb"]))

    assert "missing column: usage_gb" in problems


def test_out_of_range_values_are_counted(baseline: pd.DataFrame) -> None:
    frame = baseline.copy()
    frame.loc[:2, "tenure_months"] = -1

    assert validate_inputs(frame) == ["tenure_months: 3 values outside [0, 120]"]


def test_nulls_are_reported(baseline: pd.DataFrame) -> None:
    frame = baseline.copy()
    frame["monthly_charges"] = frame["monthly_charges"].astype("float64")
    frame.loc[0, "monthly_charges"] = None

    assert validate_inputs(frame) == ["monthly_charges: 1 null values"]


def test_wrong_type_is_reported(baseline: pd.DataFrame) -> None:
    frame = baseline.assign(support_calls="many")

    assert validate_inputs(frame) == ["support_calls: expected numeric, got object"]


def test_unknown_category_is_reported(baseline: pd.DataFrame) -> None:
    frame = baseline.copy()
    frame.loc[0, "contract"] = "lifetime"

    assert validate_inputs(frame) == ["contract: unknown categories ['lifetime']"]


def test_too_few_rows_is_reported(baseline: pd.DataFrame) -> None:
    assert validate_training_frame(baseline.head(100)) == ["too few rows: 100 < 500"]


@pytest.mark.parametrize("label", [0, 1])
def test_single_class_labels_are_rejected(baseline: pd.DataFrame, label: int) -> None:
    problems = validate_training_frame(baseline.assign(churned=label))

    assert len(problems) == 1
    assert problems[0].startswith("churned: positive rate")


def test_non_binary_labels_are_rejected(baseline: pd.DataFrame) -> None:
    assert validate_training_frame(baseline.assign(churned=2)) == ["churned: values other than 0/1"]
