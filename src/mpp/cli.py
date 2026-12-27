"""Command-line entry points; one sub-command per workflow step or job."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from mpp.data import REGIMES

log = logging.getLogger("mpp")
REGIME_ENV = "MPP_DATA_REGIME"
SEED_SPACE = 1_000_000


def _flag(value: str) -> bool:
    """Parse the explicit true/false values Argo passes for workflow parameters."""
    if value not in {"true", "false"}:
        raise argparse.ArgumentTypeError(f"expected true or false, got {value!r}")
    return value == "true"


def _optional_seed(value: str) -> int | None:
    """An empty value means: pick a seed and record it on the run."""
    return int(value) if value else None


def _write_output(path: Path | None, value: object) -> None:
    """Write a step result where Argo reads output parameters from."""
    if path is not None:
        path.write_text(str(value))


def _validate(args: argparse.Namespace) -> int:
    from mpp import pipeline  # noqa: PLC0415

    seed = int(time.time()) % SEED_SPACE if args.seed is None else args.seed
    run_id = pipeline.validate_data(args.rows, seed, args.regime)
    log.info("data valid (regime=%s seed=%d); run %s", args.regime, seed, run_id)
    _write_output(args.output, run_id)
    return 0


def _train(args: argparse.Namespace) -> int:
    from mpp import pipeline  # noqa: PLC0415

    pipeline.train_model(args.run_id, flip_labels=args.flip_labels)
    log.info("model trained in run %s (flip_labels=%s)", args.run_id, args.flip_labels)
    return 0


def _evaluate(args: argparse.Namespace) -> int:
    from mpp import pipeline  # noqa: PLC0415

    for name, value in pipeline.evaluate_model(args.run_id).items():
        log.info("%s=%.4f", name, value)
    return 0


def _register(args: argparse.Namespace) -> int:
    from mpp import pipeline  # noqa: PLC0415

    version = pipeline.register_model(args.run_id)
    log.info("registered version %d as candidate", version)
    return 0


def gate_overrides(args: argparse.Namespace) -> dict[str, float]:
    """Gate thresholds given on the command line; the rest keep the policy defaults."""
    return {
        name: value
        for name in ("min_auc", "min_improvement", "max_p95_latency_ms")
        if (value := getattr(args, name)) is not None
    }


def _gate(args: argparse.Namespace) -> int:
    from mpp import pipeline  # noqa: PLC0415
    from mpp.gate import GatePolicy  # noqa: PLC0415

    policy = GatePolicy(**gate_overrides(args))
    outcome = pipeline.run_gate(args.regime, policy, force=args.force)
    for check in outcome.decision.checks:
        log.info("%-15s %s  %s", check.name, "PASS" if check.passed else "FAIL", check.detail)
    if outcome.decision.passed:
        log.info("gate PASSED: v%d is the champion", outcome.decision.challenger)
    elif outcome.forced:
        log.warning("gate FAILED but --force is set: v%d promoted", outcome.decision.challenger)
    else:
        log.error("gate FAILED: v%d rejected, champion unchanged", outcome.decision.challenger)
    return 0 if outcome.promoted else 1


def _deploy(args: argparse.Namespace) -> int:
    from mpp import deploy  # noqa: PLC0415

    return 0 if deploy.run(args.namespace, args.manifest, args.timeout) else 1


def _drift(args: argparse.Namespace) -> int:
    from mpp import drift_job  # noqa: PLC0415
    from mpp.drift import InsufficientDataError  # noqa: PLC0415

    try:
        drift_job.run(args.serving_url, args.pushgateway)
    except (InsufficientDataError, drift_job.NoChampionError) as error:
        log.warning("drift check skipped: %s", error)
    return 0


def _loadgen(args: argparse.Namespace) -> int:
    from mpp.serving import loadgen  # noqa: PLC0415

    loadgen.run(args.url, args.regime, args.rps)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for every sub-command."""
    parser = argparse.ArgumentParser(prog="mpp")
    default_regime = os.environ.get(REGIME_ENV, "baseline")
    if default_regime not in REGIMES:
        parser.error(f"{REGIME_ENV} must be one of {', '.join(REGIMES)}, got {default_regime!r}")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="generate and validate the dataset")
    validate.add_argument("--rows", type=int, default=4000)
    validate.add_argument("--seed", type=_optional_seed, default=None)
    validate.add_argument("--regime", choices=REGIMES, default=default_regime)
    validate.add_argument("--output", type=Path)
    validate.set_defaults(handler=_validate)

    train = commands.add_parser("train", help="fit and log the model")
    train.add_argument("--run-id", required=True)
    train.add_argument("--flip-labels", type=_flag, default=False)
    train.set_defaults(handler=_train)

    evaluate = commands.add_parser("evaluate", help="score the model on the test split")
    evaluate.add_argument("--run-id", required=True)
    evaluate.set_defaults(handler=_evaluate)

    register = commands.add_parser("register", help="register the model as candidate")
    register.add_argument("--run-id", required=True)
    register.set_defaults(handler=_register)

    gate = commands.add_parser("gate", help="promote the candidate if it passes the gate")
    gate.add_argument("--regime", choices=REGIMES, default=default_regime)
    gate.add_argument("--min-auc", type=float, default=None)
    gate.add_argument("--min-improvement", type=float, default=None)
    gate.add_argument("--max-p95-latency-ms", type=float, default=None)
    gate.add_argument("--force", type=_flag, default=False)
    gate.set_defaults(handler=_gate)

    deploy = commands.add_parser("deploy", help="roll the champion out and watch the canary")
    deploy.add_argument("--namespace", required=True)
    deploy.add_argument("--manifest", type=Path, required=True)
    deploy.add_argument("--timeout", type=float, default=900.0)
    deploy.set_defaults(handler=_deploy)

    drift = commands.add_parser("drift", help="compare live inputs with training data")
    drift.add_argument("--serving-url", required=True)
    drift.add_argument("--pushgateway", required=True)
    drift.set_defaults(handler=_drift)

    loadgen = commands.add_parser("loadgen", help="send synthetic traffic")
    loadgen.add_argument("--url", required=True)
    loadgen.add_argument("--regime", choices=REGIMES, default=default_regime)
    loadgen.add_argument("--rps", type=float, default=4.0)
    loadgen.set_defaults(handler=_loadgen)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one sub-command and return its exit code."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request otherwise
    args = build_parser().parse_args(argv)
    handler = args.handler
    return int(handler(args))


if __name__ == "__main__":
    sys.exit(main())
