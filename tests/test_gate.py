from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from mpp import gate, model
from mpp.data import generate

POLICY = gate.GatePolicy(min_auc=0.70, min_improvement=0.01, max_p95_latency_ms=50.0)
# For tests that measure real models: the verdict must come from the AUC, not
# from how busy the machine running the tests is.
NO_LATENCY_BUDGET = gate.GatePolicy(min_auc=0.70, min_improvement=0.01, max_p95_latency_ms=60_000.0)


def report(version: int = 2, **overrides: object) -> gate.ModelReport:
    values: dict[str, object] = {
        "auc": 0.80,
        "p95_latency_ms": 5.0,
        "input_schema": gate.EXPECTED_INPUT_SCHEMA,
        **overrides,
    }
    return gate.ModelReport(version=version, **values)  # type: ignore[arg-type]


def test_first_model_passes_without_a_champion() -> None:
    decision = gate.decide(report(version=1), None, POLICY)

    assert decision.passed
    assert decision.champion is None


def test_challenger_that_beats_the_champion_passes() -> None:
    decision = gate.decide(report(auc=0.80), report(version=1, auc=0.65), POLICY)

    assert decision.passed
    assert decision.failures == ()


def test_worse_challenger_is_rejected() -> None:
    decision = gate.decide(report(auc=0.75), report(version=1, auc=0.80), POLICY)

    assert not decision.passed
    assert decision.failures == ("beats_champion",)


def test_improvement_below_the_margin_is_rejected() -> None:
    decision = gate.decide(report(auc=0.805), report(version=1, auc=0.80), POLICY)

    assert decision.failures == ("beats_champion",)


def test_absolute_floor_applies_even_without_a_champion() -> None:
    decision = gate.decide(report(version=1, auc=0.55), None, POLICY)

    assert decision.failures == ("min_auc",)


def test_schema_mismatch_is_rejected() -> None:
    renamed = (("tenure", "double"), *gate.EXPECTED_INPUT_SCHEMA[1:])

    decision = gate.decide(report(input_schema=renamed), None, POLICY)

    assert decision.failures == ("input_schema",)


def test_wrong_column_type_is_rejected() -> None:
    retyped = ((gate.EXPECTED_INPUT_SCHEMA[0][0], "long"), *gate.EXPECTED_INPUT_SCHEMA[1:])

    assert gate.decide(report(input_schema=retyped), None, POLICY).failures == ("input_schema",)


def test_slow_model_is_rejected() -> None:
    decision = gate.decide(report(p95_latency_ms=80.0), report(version=1, auc=0.5), POLICY)

    assert decision.failures == ("latency_p95",)


def test_decision_serialises_every_check() -> None:
    payload = gate.decide(report(auc=0.75), report(version=1, auc=0.80), POLICY).to_dict()

    assert payload["passed"] is False
    assert [check["name"] for check in payload["checks"]] == [  # type: ignore[attr-defined]
        "input_schema",
        "min_auc",
        "latency_p95",
        "beats_champion",
    ]


def test_measure_separates_a_stale_model_from_a_retrained_one(
    baseline: pd.DataFrame, drifted: pd.DataFrame
) -> None:
    holdout = generate(2000, seed=99, regime="drifted")
    stale = gate.measure(1, model.train(baseline, seed=1), holdout, gate.EXPECTED_INPUT_SCHEMA)
    fresh = gate.measure(2, model.train(drifted, seed=2), holdout, gate.EXPECTED_INPUT_SCHEMA)

    assert stale.auc < 0.70 < fresh.auc
    assert gate.decide(fresh, stale, NO_LATENCY_BUDGET).passed
    assert gate.decide(stale, fresh, NO_LATENCY_BUDGET).failures == ("min_auc", "beats_champion")


def test_flipped_labels_produce_a_model_the_gate_rejects(drifted: pd.DataFrame) -> None:
    holdout = generate(2000, seed=99, regime="drifted")
    bad = gate.measure(
        3, model.train(drifted, seed=3, flip_labels=True), holdout, gate.EXPECTED_INPUT_SCHEMA
    )

    assert bad.auc < 0.5
    assert gate.decide(bad, None, NO_LATENCY_BUDGET).failures == ("min_auc",)


class SlowModel:
    """Sleeps on every call so the latency measurement has something to see."""

    def __init__(self) -> None:
        self.batch_sizes: list[int] = []

    def predict_proba(self, features: pd.DataFrame) -> NDArray[np.float64]:
        self.batch_sizes.append(len(features))
        time.sleep(0.02)
        return np.tile([0.5, 0.5], (len(features), 1))


def test_measure_times_single_record_inference() -> None:
    holdout = generate(600, seed=5)
    holdout.loc[::2, "churned"] = 1

    slow = SlowModel()

    measured = gate.measure(1, slow, holdout, gate.EXPECTED_INPUT_SCHEMA, latency_samples=10)

    assert measured.p95_latency_ms >= 20.0
    assert measured.auc == pytest.approx(0.5)
    assert (
        "latency_p95"
        in gate.decide(measured, None, gate.GatePolicy(max_p95_latency_ms=10.0)).failures
    )
    # One scoring call, one untimed warm-up, then the timed single-record calls.
    assert slow.batch_sizes == [600, 1, *[1] * 10]
