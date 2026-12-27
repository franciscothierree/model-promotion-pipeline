"""The deliberately trivial model: scaled logistic regression."""

from __future__ import annotations

import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from mpp.features import build_features
from mpp.schema import LABEL_COLUMN


def train(frame: pd.DataFrame, seed: int, flip_labels: bool = False) -> Pipeline:
    """Fit the classifier on a labelled raw frame.

    ``flip_labels`` trains on inverted labels. It exists only to produce a
    worse model for the rollback demonstration.
    """
    labels = frame[LABEL_COLUMN]
    if flip_labels:
        labels = 1 - labels
    classifier = Pipeline(
        [
            ("scale", StandardScaler()),
            ("classify", LogisticRegression(max_iter=500, random_state=seed)),
        ]
    )
    classifier.fit(build_features(frame), labels)
    return classifier
