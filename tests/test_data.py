from __future__ import annotations

import pandas as pd

from mpp.data import data_hash, generate
from mpp.schema import validate_training_frame


def test_same_seed_gives_identical_frame_and_hash() -> None:
    first = generate(1000, seed=7)
    second = generate(1000, seed=7)

    pd.testing.assert_frame_equal(first, second)
    assert data_hash(first) == data_hash(second)


def test_different_seed_changes_the_hash() -> None:
    assert data_hash(generate(1000, seed=7)) != data_hash(generate(1000, seed=8))


def test_hash_sees_a_single_changed_cell() -> None:
    frame = generate(1000, seed=7)
    tampered = frame.copy()
    tampered.loc[500, "monthly_charges"] = 0.0

    assert data_hash(frame) != data_hash(tampered)


def test_both_regimes_pass_validation(baseline: pd.DataFrame, drifted: pd.DataFrame) -> None:
    assert validate_training_frame(baseline) == []
    assert validate_training_frame(drifted) == []


def test_drift_switch_moves_the_input_distributions(
    baseline: pd.DataFrame, drifted: pd.DataFrame
) -> None:
    assert drifted["monthly_charges"].mean() > baseline["monthly_charges"].mean() + 15
    assert drifted["usage_gb"].median() > 2 * baseline["usage_gb"].median()
    assert drifted["support_calls"].mean() > baseline["support_calls"].mean() + 0.5
