from __future__ import annotations

from pathlib import Path

import pytest

from mpp import cli
from mpp.gate import GatePolicy


def test_regime_defaults_to_the_data_source_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(cli.REGIME_ENV, "drifted")

    assert cli.build_parser().parse_args(["gate"]).regime == "drifted"
    assert cli.build_parser().parse_args(["validate"]).regime == "drifted"


def test_empty_seed_from_the_workflow_means_pick_one() -> None:
    parser = cli.build_parser()

    assert parser.parse_args(["validate", "--seed="]).seed is None
    assert parser.parse_args(["validate", "--seed=7"]).seed == 7


def test_workflow_booleans_are_explicit() -> None:
    parser = cli.build_parser()

    assert parser.parse_args(["train", "--run-id=r", "--flip-labels=true"]).flip_labels is True
    assert parser.parse_args(["gate", "--force=false"]).force is False
    with pytest.raises(SystemExit):
        parser.parse_args(["gate", "--force=yes"])


def test_invalid_regime_in_the_environment_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(cli.REGIME_ENV, "drfited")

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["gate"])

    assert exit_info.value.code == 2
    assert (
        "MPP_DATA_REGIME must be one of baseline, drifted, got 'drfited'" in capsys.readouterr().err
    )


def test_gate_thresholds_default_to_the_policy_defaults() -> None:
    parser = cli.build_parser()

    assert GatePolicy(**cli.gate_overrides(parser.parse_args(["gate"]))) == GatePolicy()
    assert GatePolicy(
        **cli.gate_overrides(parser.parse_args(["gate", "--min-auc=0.9"]))
    ) == GatePolicy(min_auc=0.9)


def test_workflow_command_lines_parse() -> None:
    parser = cli.build_parser()

    for command in (
        "validate --rows=4000 --seed= --output=/tmp/run-id",
        "train --run-id=abc --flip-labels=false",
        "evaluate --run-id=abc",
        "register --run-id=abc",
        "gate --force=false",
        "deploy --namespace=mpp --manifest=/etc/mpp/rollout.yaml --timeout=900",
        "drift --serving-url=http://churn-api --pushgateway=pushgateway:9091",
        "loadgen --url=http://churn-api/predict --rps=8",
    ):
        assert parser.parse_args(command.split()).handler is not None


def register_candidate(tmp_path: Path, seed: int, flip_labels: bool) -> None:
    """Run the workflow's steps up to registration through the CLI."""
    output = tmp_path / "run-id"
    assert cli.main(["validate", "--rows=2000", f"--seed={seed}", f"--output={output}"]) == 0
    run_id = output.read_text()
    flip = "true" if flip_labels else "false"
    assert cli.main(["train", f"--run-id={run_id}", f"--flip-labels={flip}"]) == 0
    assert cli.main(["evaluate", f"--run-id={run_id}"]) == 0
    assert cli.main(["register", f"--run-id={run_id}"]) == 0


@pytest.mark.usefixtures("tracking")
def test_gate_exit_code_follows_the_promotion(tmp_path: Path) -> None:
    gate = ["gate", "--max-p95-latency-ms=60000"]

    register_candidate(tmp_path, seed=1, flip_labels=False)
    assert cli.main(gate) == 0

    register_candidate(tmp_path, seed=2, flip_labels=True)
    assert cli.main([*gate, "--force=false"]) == 1

    register_candidate(tmp_path, seed=3, flip_labels=True)
    assert cli.main([*gate, "--force=true"]) == 0
