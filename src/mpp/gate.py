"""Promotion gate: the decision to replace the champion, as testable code.

:func:`decide` is a pure function over two :class:`ModelReport` values and a
:class:`GatePolicy`. :func:`measure` produces a report from a fitted model and
a held-out frame. The pipeline draws that frame with a different seed than the
candidate's training data; the champion's seed is not checked against it.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from mpp.features import FEATURE_COLUMNS, build_features
from mpp.model import ProbabilisticModel
from mpp.schema import LABEL_COLUMN

EXPECTED_INPUT_SCHEMA: tuple[tuple[str, str], ...] = tuple(
    (name, "double") for name in FEATURE_COLUMNS
)


@dataclass(frozen=True)
class GatePolicy:
    """Thresholds a challenger must meet to be promoted."""

    min_auc: float = 0.70
    min_improvement: float = 0.01
    max_p95_latency_ms: float = 50.0


@dataclass(frozen=True)
class ModelReport:
    """What the gate knows about one model version."""

    version: int
    auc: float
    p95_latency_ms: float
    input_schema: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Check:
    """One named gate check and its outcome."""

    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class GateDecision:
    """All checks for a challenger; it passes only if every check passes."""

    challenger: int
    champion: int | None
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        """True when no check failed."""
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> tuple[str, ...]:
        """Names of the failed checks."""
        return tuple(check.name for check in self.checks if not check.passed)

    def to_dict(self) -> dict[str, object]:
        """Serialisable form, logged next to the model version."""
        return {
            "challenger": self.challenger,
            "champion": self.champion,
            "passed": self.passed,
            "checks": [asdict(check) for check in self.checks],
        }


def decide(
    challenger: ModelReport,
    champion: ModelReport | None,
    policy: GatePolicy,
    expected_schema: tuple[tuple[str, str], ...] = EXPECTED_INPUT_SCHEMA,
) -> GateDecision:
    """Compare a challenger with the current champion (if any) under ``policy``."""
    checks = [
        Check(
            "input_schema",
            challenger.input_schema == expected_schema,
            "matches the serving feature schema"
            if challenger.input_schema == expected_schema
            else f"model declares {list(challenger.input_schema)}, "
            f"serving sends {list(expected_schema)}",
        ),
        Check(
            "min_auc",
            challenger.auc >= policy.min_auc,
            f"auc {challenger.auc:.4f} vs floor {policy.min_auc:.4f}",
        ),
        Check(
            "latency_p95",
            challenger.p95_latency_ms <= policy.max_p95_latency_ms,
            f"p95 {challenger.p95_latency_ms:.2f} ms vs budget {policy.max_p95_latency_ms:.2f} ms",
        ),
    ]
    if champion is None:
        checks.append(Check("beats_champion", True, "no champion yet: first promotion"))
    else:
        required = champion.auc + policy.min_improvement
        checks.append(
            Check(
                "beats_champion",
                challenger.auc >= required,
                f"auc {challenger.auc:.4f} vs champion v{champion.version} "
                f"{champion.auc:.4f} + margin {policy.min_improvement:.4f}",
            )
        )
    return GateDecision(
        challenger=challenger.version,
        champion=None if champion is None else champion.version,
        checks=tuple(checks),
    )


def measure(
    version: int,
    model: ProbabilisticModel,
    holdout: pd.DataFrame,
    input_schema: tuple[tuple[str, str], ...],
    latency_samples: int = 200,
) -> ModelReport:
    """Score ``model`` on ``holdout`` and time single-record inference.

    One untimed single-record call comes first, so one-off start-up costs do
    not land in the latency sample.
    """
    features = build_features(holdout)
    auc = float(roc_auc_score(holdout[LABEL_COLUMN], model.predict_proba(features)[:, 1]))
    model.predict_proba(build_features(holdout.iloc[[0]]))
    durations_ms: list[float] = []
    for position in range(min(latency_samples, len(holdout))):
        record = holdout.iloc[[position]]
        started = time.perf_counter()
        model.predict_proba(build_features(record))
        durations_ms.append((time.perf_counter() - started) * 1000.0)
    return ModelReport(
        version=version,
        auc=auc,
        p95_latency_ms=float(np.percentile(durations_ms, 95)),
        input_schema=input_schema,
    )
