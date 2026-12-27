"""Contracts between the manifests in ``deploy/`` and the code they run."""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mpp import cli, model, rollout
from mpp.data import generate
from mpp.drift import DriftResult, drift_metrics
from mpp.schema import RAW_COLUMNS
from mpp.serving.app import LoadedModel, create_app
from tests.manifests import analysis_limit, analysis_metric, document, documents, metric_names

ANALYSIS_METRICS = ("error-rate", "latency-p95", "prediction-distribution")


def rendered_args(template: dict[str, Any], workflow_defaults: dict[str, str]) -> list[str]:
    """A step's arguments with Argo's ``{{...}}`` placeholders filled in."""

    def fill(match: re.Match[str]) -> str:
        scope, _, name = match.group(1).rpartition(".")
        return workflow_defaults[name] if scope == "workflow.parameters" else "abc"

    return [
        re.sub(r"\{\{([^}]+)\}\}", fill, argument) for argument in template["container"]["args"]
    ]


def test_every_train_and_promote_step_is_a_valid_command_line() -> None:
    spec = document("pipeline/train-and-promote.yaml", "WorkflowTemplate")["spec"]
    defaults = {p["name"]: p["value"] for p in spec["arguments"]["parameters"]}
    steps = {t["name"]: t for t in spec["templates"] if "container" in t}
    parser = cli.build_parser()

    assert spec["templateDefaults"]["container"]["command"] == ["python", "-m", "mpp.cli"]
    assert sorted(steps) == ["deploy", "evaluate", "gate", "register", "train", "validate-data"]
    for step in steps.values():
        args = parser.parse_args(rendered_args(step, defaults))
        assert args.handler is not None
    # The defaults a drift alert submits with: honest training, gate enforced.
    assert parser.parse_args(rendered_args(steps["train"], defaults)).flip_labels is False
    assert parser.parse_args(rendered_args(steps["gate"], defaults)).force is False


def test_drift_check_and_loadgen_are_valid_command_lines() -> None:
    drift = document("pipeline/drift-check.yaml", "WorkflowTemplate")["spec"]["templates"][0]
    loadgen = document("serving/loadgen.yaml", "Deployment")["spec"]["template"]["spec"]
    (container,) = loadgen["containers"]
    parser = cli.build_parser()

    assert drift["container"]["command"] == ["python", "-m", "mpp.cli"]
    assert parser.parse_args(drift["container"]["args"]).command == "drift"
    assert container["command"][:3] == ["python", "-m", "mpp.cli"]
    assert parser.parse_args([*container["command"][3:], *container["args"]]).command == "loadgen"


def test_deploy_step_deadline_covers_the_canary_and_the_way_back() -> None:
    spec = document("pipeline/train-and-promote.yaml", "WorkflowTemplate")["spec"]
    (deploy,) = (t for t in spec["templates"] if t["name"] == "deploy")
    timeout = cli.build_parser().parse_args(rendered_args(deploy, {})).timeout

    # deploy.roll_out waits once for the canary and once more after restoring.
    assert deploy["activeDeadlineSeconds"] > 2 * timeout


def test_rollout_pins_the_model_version_through_the_annotation_the_deploy_step_sets() -> None:
    manifest = document("serving/rollout.yaml", "Rollout")
    template = manifest["spec"]["template"]
    (container,) = template["spec"]["containers"]
    env = {entry["name"]: entry for entry in container["env"]}

    assert rollout.VERSION_ANNOTATION in template["metadata"]["annotations"]
    assert env["MODEL_VERSION"]["valueFrom"]["fieldRef"]["fieldPath"] == (
        f"metadata.annotations['{rollout.VERSION_ANNOTATION}']"
    )
    # What `make platform` mounts is this same file; with_version must accept it.
    assert rollout.deployed_version(rollout.with_version(manifest, 4)) == 4


def test_rollout_is_one_canary_pod_out_of_two_then_the_analysis() -> None:
    spec = document("serving/rollout.yaml", "Rollout")["spec"]
    weight, analysis = spec["strategy"]["canary"]["steps"]

    assert spec["replicas"] == 2
    assert weight == {"setWeight": 50}
    assert [t["templateName"] for t in analysis["analysis"]["templates"]] == ["canary-slo"]
    assert {
        a["name"]: a["valueFrom"]["podTemplateHashValue"] for a in analysis["analysis"]["args"]
    } == {
        "canary-hash": "Latest",
        "stable-hash": "Stable",
    }


@pytest.fixture(scope="module")
def exported_metrics() -> str:
    """The text a serving pod answers on /metrics after one prediction."""
    frame = generate(600, seed=1)
    loaded = LoadedModel(version=1, model=model.train(frame, seed=1))
    with TestClient(create_app(lambda: loaded)) as client:
        records = frame[list(RAW_COLUMNS)].head(5).to_dict(orient="records")
        assert client.post("/predict", json={"records": records}).status_code == 200
        return str(client.get("/metrics").text)


@pytest.mark.parametrize("name", ANALYSIS_METRICS)
def test_analysis_queries_only_use_series_the_api_exports(name: str, exported_metrics: str) -> None:
    query = analysis_metric(name)["provider"]["prometheus"]["query"]
    used = metric_names(query)

    assert used
    for series in used:
        assert re.search(rf"^{series}\{{", exported_metrics, re.MULTILINE), series
    # Every selector is scoped to one ReplicaSet: the canary's or the stable one's.
    assert query.count("rollouts_pod_template_hash=") == query.count("mpp_")


def test_analysis_takes_three_measurements_and_aborts_on_the_second_failure() -> None:
    template = document("serving/analysis-template.yaml", "AnalysisTemplate")

    assert tuple(metric["name"] for metric in template["spec"]["metrics"]) == ANALYSIS_METRICS
    for metric in template["spec"]["metrics"]:
        assert (metric["initialDelay"], metric["interval"], metric["count"]) == ("30s", "15s", 3)
        assert metric["failureLimit"] == 1
        # An empty result (canary without traffic) must not pass.
        assert metric["successCondition"].startswith("len(result) > 0 && ")


def test_latency_limit_is_a_bucket_boundary_of_the_exported_histogram(
    exported_metrics: str,
) -> None:
    # histogram_quantile interpolates inside a bucket; a limit between two
    # boundaries would be compared with an interpolated guess.
    assert f'le="{analysis_limit("latency-p95")}"' in exported_metrics


def test_prometheus_copies_the_replicaset_hash_the_analysis_filters_on() -> None:
    (config,) = documents("monitoring/config/prometheus.yml")
    (job,) = (job for job in config["scrape_configs"] if job["job_name"] == "churn-api")

    assert {
        "source_labels": ["__meta_kubernetes_pod_label_rollouts_pod_template_hash"],
        "target_label": "rollouts_pod_template_hash",
    } in job["relabel_configs"]


def test_drift_alert_only_uses_series_the_drift_job_pushes() -> None:
    (rules,) = documents("monitoring/config/rules.yml")
    (rule,) = rules["groups"][0]["rules"]
    pushed = drift_metrics(DriftResult(drifted_columns=4, drift_share=0.8, report_html=""), 1)

    assert rule["alert"] == "InputDriftDetected"
    assert metric_names(rule["expr"]) == {
        "mpp_drift_share",
        "mpp_drift_last_check_timestamp_seconds",
    }
    for series in metric_names(rule["expr"]):
        assert pushed.get_sample_value(series) is not None


def test_alertmanager_posts_to_the_event_the_retraining_binding_selects() -> None:
    (alertmanager,) = documents("monitoring/config/alertmanager.yml")
    (receiver,) = alertmanager["receivers"]
    (webhook,) = receiver["webhook_configs"]
    binding = document("pipeline/retrain-on-drift.yaml", "WorkflowEventBinding")["spec"]
    workflow = document("pipeline/train-and-promote.yaml", "WorkflowTemplate")

    endpoint, namespace, discriminator = webhook["url"].rsplit("/", 2)
    assert endpoint == "http://argo-server.argo:2746/api/v1/events"
    assert namespace == "mpp"
    assert f'discriminator == "{discriminator}"' in binding["event"]["selector"]
    assert 'payload.status == "firing"' in binding["event"]["selector"]
    assert binding["submit"]["workflowTemplateRef"]["name"] == workflow["metadata"]["name"]
    assert alertmanager["route"]["receiver"] == receiver["name"]
