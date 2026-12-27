"""Model card generated at registration time from recorded facts only."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from mpp.features import FEATURE_COLUMNS
from mpp.provenance import Provenance


@dataclass(frozen=True)
class ModelCard:
    """Everything the card states; nothing in it is typed by hand."""

    model_name: str
    version: int
    run_id: str
    regime: str
    train_rows: int
    test_rows: int
    seed: int
    metrics: Mapping[str, float]
    provenance: Provenance


def render(card: ModelCard) -> str:
    """Render the card as Markdown."""
    metric_rows = "\n".join(
        f"| {name} | {value:.4f} |" for name, value in sorted(card.metrics.items())
    )
    feature_rows = "\n".join(f"- `{name}`" for name in FEATURE_COLUMNS)
    return f"""# Model card: {card.model_name} v{card.version}

## Intended use
Demonstration model for a promotion pipeline. It predicts churn on synthetic
data and must not be used for decisions about real customers.

## Training data
- Source: seeded synthetic generator (`mpp.data.generate`)
- Regime: `{card.regime}`
- Rows: {card.train_rows} for training, {card.test_rows} held out for the test split
- Seed: {card.seed}
- Data hash: `{card.provenance.data_hash}`

## Model
Standard scaling followed by logistic regression (scikit-learn).

Input features, built by `mpp.features.build_features`:
{feature_rows}

## Evaluation on the held-out test split
| Metric | Value |
|---|---|
{metric_rows}

## Reproducibility
- MLflow run: `{card.run_id}`
- Code commit: `{card.provenance.git_commit}`
- Image digest: `{card.provenance.image_digest}`

## Limits
Synthetic data, one linear model, no fairness analysis, no real users.
"""
