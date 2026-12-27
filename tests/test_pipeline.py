"""Pipeline steps against a real MLflow tracking store and registry on disk."""

from __future__ import annotations

import json

import mlflow
import numpy as np
import pytest
from mlflow import MlflowClient

from mpp import MODEL_NAME, gate, pipeline, registry
from mpp.data import Regime
from mpp.tracking import MlflowAliasStore

pytestmark = pytest.mark.usefixtures("tracking")
# Generous latency budget: these tests are about AUC and aliases, and must not
# fail because the machine running them is slow.
POLICY = gate.GatePolicy(max_p95_latency_ms=60_000.0)


def train_and_register(seed: int, regime: Regime, flip_labels: bool = False) -> tuple[str, int]:
    run_id = pipeline.validate_data(2000, seed, regime)
    pipeline.train_model(run_id, flip_labels=flip_labels)
    pipeline.evaluate_model(run_id)
    return run_id, pipeline.register_model(run_id)


def aliases() -> dict[str, int | None]:
    store = MlflowAliasStore(MlflowClient(), MODEL_NAME)
    return {
        name: store.get_alias(name)
        for name in (registry.CANDIDATE, registry.CHAMPION, registry.PREVIOUS)
    }


def test_promotion_lifecycle_across_three_versions() -> None:
    client = MlflowClient()

    # v1: nothing to beat, becomes champion.
    _, v1 = train_and_register(1, "baseline")
    assert aliases() == {"candidate": v1, "champion": None, "previous": None}
    assert pipeline.run_gate("baseline", POLICY).promoted
    assert aliases() == {"candidate": None, "champion": v1, "previous": None}

    # v2: retrained after drift, beats v1 on drifted data.
    run_v2, v2 = train_and_register(2, "drifted")
    outcome = pipeline.run_gate("drifted", POLICY)
    assert outcome.decision.passed
    assert aliases() == {"candidate": None, "champion": v2, "previous": v1}
    logged = json.loads(mlflow.artifacts.load_text(f"runs:/{run_v2}/gate_decision.json"))
    assert logged["passed"] is True
    assert logged["champion"] == v1

    # v3: deliberately bad, rejected; aliases do not move.
    _, v3 = train_and_register(3, "drifted", flip_labels=True)
    rejected = pipeline.run_gate("drifted", POLICY)
    assert not rejected.promoted
    assert set(rejected.decision.failures) == {"min_auc", "beats_champion"}
    assert aliases() == {"candidate": None, "champion": v2, "previous": v1}
    tags = client.get_model_version(MODEL_NAME, str(v3)).tags
    assert tags["mpp.status"] == "rejected"
    assert tags["mpp.gate"] == "failed"


def test_force_promotes_a_failing_model_and_records_that_it_was_forced() -> None:
    _, v1 = train_and_register(1, "drifted")
    pipeline.run_gate("drifted", POLICY)
    _, v2 = train_and_register(2, "drifted", flip_labels=True)

    outcome = pipeline.run_gate("drifted", POLICY, force=True)

    assert not outcome.decision.passed
    assert outcome.forced
    assert outcome.promoted
    assert aliases() == {"candidate": None, "champion": v2, "previous": v1}
    tags = MlflowClient().get_model_version(MODEL_NAME, str(v2)).tags
    assert tags["mpp.gate"] == "failed"
    assert tags["mpp.forced"] == "true"


def test_run_records_data_hash_commit_and_image_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MPP_GIT_COMMIT", "0123abc")
    monkeypatch.setenv("MPP_IMAGE_DIGEST", "sha256:feed")

    run_id, version = train_and_register(1, "baseline")

    client = MlflowClient()
    run_tags = client.get_run(run_id).data.tags
    version_tags = client.get_model_version(MODEL_NAME, str(version)).tags
    for tags in (run_tags, version_tags):
        assert len(tags["mpp.data_hash"]) == 64
        assert tags["mpp.git_commit"] == "0123abc"
        assert tags["mpp.image_digest"] == "sha256:feed"
    card = mlflow.artifacts.load_text(f"runs:/{run_id}/model_card.md")
    assert run_tags["mpp.data_hash"] in card
    assert "0123abc" in card
    assert "sha256:feed" in card
    assert "test_auc" in card
    assert "Rows: 1500 for training, 500 held out for the test split" in card


def test_a_run_can_be_rebuilt_from_its_recorded_parameters() -> None:
    first, _ = train_and_register(5, "baseline")
    second, _ = train_and_register(5, "baseline")

    client = MlflowClient()
    assert (
        client.get_run(first).data.tags["mpp.data_hash"]
        == client.get_run(second).data.tags["mpp.data_hash"]
    )
    coefficients = [
        mlflow.sklearn.load_model(pipeline.model_uri(run_id)).named_steps["classify"].coef_
        for run_id in (first, second)
    ]
    np.testing.assert_array_equal(coefficients[0], coefficients[1])
    assert client.get_run(first).data.metrics == client.get_run(second).data.metrics


def test_invalid_data_stops_the_pipeline_before_training() -> None:
    with pytest.raises(pipeline.DataValidationError, match="too few rows"):
        pipeline.validate_data(100, 1, "baseline")

    runs = mlflow.search_runs(experiment_names=[pipeline.EXPERIMENT], output_format="list")
    assert [run.info.status for run in runs] == ["FAILED"]
    assert MlflowClient().search_registered_models() == []


def test_gate_without_candidate_is_an_error() -> None:
    with pytest.raises(registry.RegistryStateError, match="no candidate"):
        pipeline.run_gate("baseline", POLICY)
