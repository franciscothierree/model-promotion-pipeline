"""Read the deployed manifests, so tests check the files the cluster gets."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def documents(relative_path: str) -> list[dict[str, Any]]:
    """Every YAML document of one file under ``deploy/``."""
    return [doc for doc in yaml.safe_load_all((DEPLOY / relative_path).read_text()) if doc]


def document(relative_path: str, kind: str) -> dict[str, Any]:
    """The only document of ``kind`` in the file."""
    (match,) = (doc for doc in documents(relative_path) if doc.get("kind") == kind)
    return match


def analysis_metric(name: str) -> dict[str, Any]:
    """One metric of the canary AnalysisTemplate."""
    template = document("serving/analysis-template.yaml", "AnalysisTemplate")
    metrics: list[dict[str, Any]] = template["spec"]["metrics"]
    (metric,) = (metric for metric in metrics if metric["name"] == name)
    return metric


def analysis_limit(name: str) -> float:
    """The upper bound a metric's ``successCondition`` puts on the query result."""
    condition = analysis_metric(name)["successCondition"]
    match = re.fullmatch(r"len\(result\) > 0 && result\[0\] <= ([0-9.]+)", condition)
    assert match is not None, condition
    return float(match.group(1))


def metric_names(promql: str) -> set[str]:
    """Names of the project's own metrics used in a PromQL expression."""
    return set(re.findall(r"\bmpp_[a-z0-9_]+", promql))
