from __future__ import annotations

import pytest

from mpp import cli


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
