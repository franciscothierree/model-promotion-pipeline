from __future__ import annotations

from mpp.features import FEATURE_COLUMNS
from mpp.model_card import ModelCard, render
from mpp.provenance import UNKNOWN, Provenance, from_environment


def test_card_states_data_metrics_and_provenance() -> None:
    card = render(
        ModelCard(
            model_name="churn-classifier",
            version=2,
            run_id="run123",
            regime="drifted",
            train_rows=3000,
            test_rows=1000,
            seed=2,
            metrics={"test_auc": 0.78123, "test_accuracy": 0.7},
            provenance=Provenance("hash", "commit", "sha256:digest"),
        )
    )

    assert card.startswith("# Model card: churn-classifier v2")
    assert "| test_auc | 0.7812 |" in card
    assert "Rows: 3000 for training, 1000 held out for the test split" in card
    assert "Seed: 2" in card
    for fact in ("`drifted`", "`hash`", "`commit`", "`sha256:digest`", "`run123`"):
        assert fact in card
    for feature in FEATURE_COLUMNS:
        assert f"`{feature}`" in card


def test_provenance_reads_build_metadata_from_the_environment() -> None:
    provenance = from_environment("hash", {"MPP_GIT_COMMIT": "abc", "MPP_IMAGE_DIGEST": "sha256:1"})

    assert provenance.as_tags() == {
        "mpp.data_hash": "hash",
        "mpp.git_commit": "abc",
        "mpp.image_digest": "sha256:1",
    }


def test_missing_build_metadata_is_recorded_as_unknown() -> None:
    assert from_environment("hash", {}) == Provenance("hash", UNKNOWN, UNKNOWN)
