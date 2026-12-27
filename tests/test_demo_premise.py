"""The demo relies on the canary's prediction-distribution check telling models apart.

``deploy/serving/analysis-template.yaml`` aborts a canary whose share of
positive predictions differs from the stable version's by more than 0.25 on the
same traffic. The demo needs a label-flipped model to cross that threshold and
an honest retrain after drift to stay under it.
"""

from __future__ import annotations

import pandas as pd

from mpp import model
from mpp.data import generate
from mpp.features import build_features
from mpp.model import ProbabilisticModel
from mpp.serving.app import DECISION_THRESHOLD
from tests.manifests import analysis_limit


def positive_share(classifier: ProbabilisticModel, traffic: pd.DataFrame) -> float:
    probabilities = classifier.predict_proba(build_features(traffic))[:, 1]
    return float((probabilities >= DECISION_THRESHOLD).mean())


def test_canary_analysis_separates_a_bad_model_from_an_honest_retrain(
    baseline: pd.DataFrame, drifted: pd.DataFrame
) -> None:
    traffic = generate(2000, seed=50, regime="drifted")
    stale = positive_share(model.train(baseline, seed=1), traffic)
    retrained = positive_share(model.train(drifted, seed=2), traffic)
    flipped = positive_share(model.train(drifted, seed=3, flip_labels=True), traffic)

    limit = analysis_limit("prediction-distribution")
    assert abs(retrained - stale) < limit
    assert abs(flipped - retrained) > limit
