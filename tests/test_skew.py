"""Training/serving skew: one feature function, equal output on both paths."""

from __future__ import annotations

import io

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from numpy.typing import NDArray

from mpp import model
from mpp.features import FEATURE_COLUMNS, build_features
from mpp.schema import RAW_COLUMNS
from mpp.serving.app import LoadedModel, create_app


class RecordingModel:
    """Captures the exact matrix the serving path hands to the model."""

    def __init__(self) -> None:
        self.seen: list[pd.DataFrame] = []

    def predict_proba(self, features: pd.DataFrame) -> NDArray[np.float64]:
        self.seen.append(features)
        return np.tile([0.5, 0.5], (len(features), 1))


def test_serving_builds_the_same_features_as_training(baseline: pd.DataFrame) -> None:
    sample = baseline.head(100)
    recorder = RecordingModel()
    # Training path: CSV artifact -> frame -> build_features.
    csv = io.StringIO(sample.to_csv(index=False))
    training_features = build_features(pd.read_csv(csv))

    # Serving path: JSON request -> pydantic -> frame -> build_features.
    with TestClient(create_app(lambda: LoadedModel(version=1, model=recorder))) as client:
        records = sample[list(RAW_COLUMNS)].to_dict(orient="records")
        assert client.post("/predict", json={"records": records}).status_code == 200

    pd.testing.assert_frame_equal(recorder.seen[0], training_features, check_exact=True)


def test_feature_matrix_has_the_contracted_columns_and_types(baseline: pd.DataFrame) -> None:
    features = build_features(baseline)

    assert tuple(features.columns) == FEATURE_COLUMNS
    assert set(features.dtypes.astype(str)) == {"float64"}
    assert not features.isna().any().any()


def test_single_record_matches_its_row_in_a_batch(baseline: pd.DataFrame) -> None:
    batch = build_features(baseline.head(50))
    single = build_features(baseline.iloc[[17]])

    pd.testing.assert_frame_equal(single, batch.iloc[[17]], check_exact=True)


def test_online_and_offline_predictions_agree(baseline: pd.DataFrame) -> None:
    classifier = model.train(baseline, seed=1)
    sample = baseline.tail(50)
    offline = classifier.predict_proba(build_features(sample))[:, 1]

    with TestClient(create_app(lambda: LoadedModel(version=1, model=classifier))) as client:
        records = sample[list(RAW_COLUMNS)].to_dict(orient="records")
        online = client.post("/predict", json={"records": records}).json()["probabilities"]

    np.testing.assert_array_equal(np.array(online), offline)
