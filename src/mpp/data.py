"""Seeded synthetic churn data with a switch that injects drift.

The ``drifted`` regime moves the input distributions (covariate drift) and
changes how usage relates to churn (concept drift), so a model trained on the
``baseline`` regime loses accuracy on it and a retrained model recovers.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Literal, get_args

import numpy as np
import pandas as pd

from mpp.schema import CONTRACT_TYPES, LABEL_COLUMN

Regime = Literal["baseline", "drifted"]
REGIMES: tuple[Regime, ...] = get_args(Regime)


@dataclass(frozen=True)
class RegimeParams:
    """Distribution and label-model parameters of one data regime."""

    charges_mean: float
    usage_log_mean: float
    calls_rate: float
    contract_probs: tuple[float, float, float]
    intercept: float
    w_tenure: float
    w_charges: float
    w_calls: float
    w_usage: float


_PARAMS: dict[Regime, RegimeParams] = {
    "baseline": RegimeParams(
        charges_mean=65.0,
        usage_log_mean=3.0,
        calls_rate=1.5,
        contract_probs=(0.5, 0.3, 0.2),
        intercept=-1.0,
        w_tenure=-1.0,
        w_charges=0.5,
        w_calls=0.8,
        w_usage=-0.9,
    ),
    "drifted": RegimeParams(
        charges_mean=85.0,
        usage_log_mean=4.0,
        calls_rate=2.5,
        contract_probs=(0.65, 0.25, 0.10),
        intercept=-3.4,
        w_tenure=-0.5,
        w_charges=0.5,
        w_calls=0.3,
        w_usage=1.4,
    ),
}
_CONTRACT_EFFECT = {"monthly": 0.5, "annual": -0.2, "two_year": -0.9}


def generate(rows: int, seed: int, regime: Regime = "baseline") -> pd.DataFrame:
    """Generate ``rows`` labelled records; the same arguments give the same frame."""
    params = _PARAMS[regime]
    rng = np.random.default_rng(seed)
    tenure = rng.integers(1, 73, size=rows)
    charges = np.clip(rng.normal(params.charges_mean, 18.0, size=rows), 20.0, 200.0).round(2)
    calls = rng.poisson(params.calls_rate, size=rows)
    usage = np.clip(rng.lognormal(params.usage_log_mean, 0.6, size=rows), 0.1, 5000.0).round(2)
    contract = rng.choice(CONTRACT_TYPES, size=rows, p=params.contract_probs)

    logit = (
        params.intercept
        + params.w_tenure * (np.log1p(tenure) - 3.3)
        + params.w_charges * (charges - 65.0) / 18.0
        + params.w_calls * (calls - 1.5)
        + params.w_usage * (np.log1p(usage) - 3.0)
        + np.vectorize(_CONTRACT_EFFECT.__getitem__)(contract)
    )
    churned = rng.random(rows) < 1.0 / (1.0 + np.exp(-logit))
    return pd.DataFrame(
        {
            "tenure_months": tenure.astype("int64"),
            "monthly_charges": charges,
            "support_calls": calls.astype("int64"),
            "usage_gb": usage,
            "contract": contract.astype(str),
            LABEL_COLUMN: churned.astype("int64"),
        }
    )


def data_hash(frame: pd.DataFrame) -> str:
    """Content hash of a frame: identical rows, columns and dtypes give the same digest."""
    digest = hashlib.sha256()
    digest.update(",".join(f"{name}:{dtype}" for name, dtype in frame.dtypes.items()).encode())
    digest.update(pd.util.hash_pandas_object(frame, index=False).to_numpy().tobytes())
    return digest.hexdigest()
