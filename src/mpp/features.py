"""Feature engineering shared by training and serving.

This module is the only place where raw records become model inputs. Both images
install the same wheel, so the pipeline and the API cannot drift apart; the skew
tests in ``tests/test_skew.py`` hold that property.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mpp.schema import CATEGORICAL_COLUMN, CONTRACT_TYPES

FEATURE_COLUMNS: tuple[str, ...] = (
    "tenure_log",
    "monthly_charges",
    "support_calls",
    "usage_log",
    "charges_per_gb",
    *(f"contract_{name}" for name in CONTRACT_TYPES),
)


def build_features(raw: pd.DataFrame) -> pd.DataFrame:
    """Turn validated raw records into the float64 matrix the model consumes."""
    usage = raw["usage_gb"].astype("float64")
    charges = raw["monthly_charges"].astype("float64")
    features = pd.DataFrame(
        {
            "tenure_log": np.log1p(raw["tenure_months"].astype("float64")),
            "monthly_charges": charges,
            "support_calls": raw["support_calls"].astype("float64"),
            "usage_log": np.log1p(usage),
            "charges_per_gb": charges / (usage + 1.0),
        },
        index=raw.index,
    )
    for name in CONTRACT_TYPES:
        features[f"contract_{name}"] = (raw[CATEGORICAL_COLUMN] == name).astype("float64")
    return features[list(FEATURE_COLUMNS)]
