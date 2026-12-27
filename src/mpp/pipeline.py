"""Pipeline steps. Each function is one node of the Argo workflow.

Steps share state only through MLflow (run id, registry aliases), so every
step can run in its own pod.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import mlflow
import mlflow.sklearn
import pandas as pd
from mlflow import MlflowClient
from mlflow.models import infer_signature
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.model_selection import train_test_split

from mpp import MODEL_NAME, gate, model, registry
from mpp.data import Regime, data_hash, generate
from mpp.features import build_features
from mpp.model_card import ModelCard, render
from mpp.provenance import Provenance, from_environment
from mpp.schema import LABEL_COLUMN, validate_training_frame
from mpp.tracking import (
    TEST_FILE,
    TRAIN_FILE,
    MlflowAliasStore,
    load_frame,
    log_frame,
    model_input_schema,
)

EXPERIMENT = "churn-training"
# The run's model is addressed by its logged-model URI (models:/<id>). A
# runs:/<id>/model URI makes the client probe the run's own artifact folder
# first, which an S3-backed artifact proxy answers with retried 500s.
MODEL_URI_TAG = "mpp.model_uri"
TEST_FRACTION = 0.25
GATE_HOLDOUT_ROWS = 2000
GATE_SEED_OFFSET = 7919


class DataValidationError(ValueError):
    """The dataset broke the schema; the pipeline must stop before training."""


@dataclass(frozen=True)
class GateOutcome:
    """Gate decision plus what was done with it in the registry."""

    decision: gate.GateDecision
    forced: bool

    @property
    def promoted(self) -> bool:
        """True when the champion alias moved to the challenger."""
        return self.decision.passed or self.forced


def validate_data(rows: int, seed: int, regime: Regime) -> str:
    """Generate and validate the dataset, record its provenance, return the run id."""
    frame = generate(rows, seed, regime)
    problems = validate_training_frame(frame)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{regime}-seed{seed}") as run:
        mlflow.log_params({"rows": rows, "seed": seed, "regime": regime})
        mlflow.set_tags(from_environment(data_hash(frame)).as_tags())
        if problems:
            mlflow.log_text("\n".join(problems), "data/validation_errors.txt")
            raise DataValidationError("; ".join(problems))
        train_frame, test_frame = train_test_split(
            frame, test_size=TEST_FRACTION, random_state=seed, stratify=frame[LABEL_COLUMN]
        )
        mlflow.log_params({"train_rows": len(train_frame), "test_rows": len(test_frame)})
        log_frame(train_frame, TRAIN_FILE)
        log_frame(test_frame, TEST_FILE)
    return str(run.info.run_id)


def model_uri(run_id: str) -> str:
    """URI of the model logged by a training run."""
    uri: str = MlflowClient().get_run(run_id).data.tags[MODEL_URI_TAG]
    return uri


def train_model(run_id: str, flip_labels: bool = False) -> None:
    """Fit the model on the run's training split and log it with its signature."""
    train_frame = load_frame(run_id, TRAIN_FILE)
    with mlflow.start_run(run_id=run_id) as run:
        seed = int(run.data.params["seed"])
        classifier = model.train(train_frame, seed, flip_labels=flip_labels)
        features = build_features(train_frame)
        mlflow.log_param("flip_labels", flip_labels)
        logged = mlflow.sklearn.log_model(
            classifier,
            name="model",
            signature=infer_signature(features, classifier.predict(features)),
        )
        mlflow.set_tag(MODEL_URI_TAG, logged.model_uri)


def evaluate_model(run_id: str) -> dict[str, float]:
    """Score the run's model on its test split and log the metrics."""
    test_frame = load_frame(run_id, TEST_FILE)
    classifier = mlflow.sklearn.load_model(model_uri(run_id))
    features = build_features(test_frame)
    predictions = classifier.predict(features)
    metrics = {
        "test_auc": float(
            roc_auc_score(test_frame[LABEL_COLUMN], classifier.predict_proba(features)[:, 1])
        ),
        "test_accuracy": float(accuracy_score(test_frame[LABEL_COLUMN], predictions)),
        "test_positive_rate": float(predictions.mean()),
    }
    with mlflow.start_run(run_id=run_id):
        mlflow.log_metrics(metrics)
    return metrics


def register_model(run_id: str) -> int:
    """Register the run's model as the candidate and attach its model card."""
    client = MlflowClient()
    run = client.get_run(run_id)
    provenance = Provenance(
        data_hash=run.data.tags["mpp.data_hash"],
        git_commit=run.data.tags["mpp.git_commit"],
        image_digest=run.data.tags["mpp.image_digest"],
    )
    version = int(mlflow.register_model(run.data.tags[MODEL_URI_TAG], MODEL_NAME).version)
    for key, value in provenance.as_tags().items():
        client.set_model_version_tag(MODEL_NAME, str(version), key, value)
    card = render(
        ModelCard(
            model_name=MODEL_NAME,
            version=version,
            run_id=run_id,
            regime=run.data.params["regime"],
            train_rows=int(run.data.params["train_rows"]),
            test_rows=int(run.data.params["test_rows"]),
            seed=int(run.data.params["seed"]),
            metrics=dict(run.data.metrics),
            provenance=provenance,
        )
    )
    client.log_text(run_id, card, "model_card.md")
    client.update_model_version(MODEL_NAME, str(version), description=card)
    registry.mark_candidate(MlflowAliasStore(client, MODEL_NAME), version)
    return version


def run_gate(regime: Regime, policy: gate.GatePolicy, force: bool = False) -> GateOutcome:
    """Compare candidate and champion on fresh data; move the alias only on pass.

    The held-out set comes from the current ``regime``, drawn with a different
    seed than the candidate's training data (the candidate's seed plus a fixed
    offset). Nothing checks that seed against the champion's.

    ``force`` promotes a failing candidate anyway. It exists so the rollback
    path can be demonstrated; the decision is still recorded as failed.
    """
    client = MlflowClient()
    store = MlflowAliasStore(client, MODEL_NAME)
    candidate = store.get_alias(registry.CANDIDATE)
    if candidate is None:
        raise registry.RegistryStateError("no candidate to evaluate")
    champion = store.get_alias(registry.CHAMPION)
    run_id = client.get_model_version(MODEL_NAME, str(candidate)).run_id
    if run_id is None:
        raise registry.RegistryStateError(f"v{candidate} has no source run")
    seed = int(client.get_run(run_id).data.params["seed"])
    holdout = generate(GATE_HOLDOUT_ROWS, seed + GATE_SEED_OFFSET, regime)

    challenger_report = _report(candidate, holdout)
    champion_report = None if champion is None else _report(champion, holdout)
    decision = gate.decide(challenger_report, champion_report, policy)

    client.log_text(run_id, json.dumps(decision.to_dict(), indent=2), "gate_decision.json")
    store.set_tag(candidate, "mpp.gate", "passed" if decision.passed else "failed")

    forced = force and not decision.passed
    if decision.passed or forced:
        if forced:
            store.set_tag(candidate, "mpp.forced", "true")
        registry.promote(store)
    else:
        registry.reject(store, ", ".join(decision.failures))
    return GateOutcome(decision=decision, forced=forced)


def _report(version: int, holdout: pd.DataFrame) -> gate.ModelReport:
    uri = f"models:/{MODEL_NAME}/{version}"
    return gate.measure(version, mlflow.sklearn.load_model(uri), holdout, model_input_schema(uri))
