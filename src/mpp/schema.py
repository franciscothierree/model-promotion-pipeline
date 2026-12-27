"""Raw input schema and the data-validation step that guards the pipeline entry."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

CONTRACT_TYPES: tuple[str, ...] = ("monthly", "annual", "two_year")
LABEL_COLUMN = "churned"


@dataclass(frozen=True)
class NumericColumn:
    """A numeric raw column and the closed interval its values must fall in."""

    name: str
    minimum: float
    maximum: float


NUMERIC_COLUMNS: tuple[NumericColumn, ...] = (
    NumericColumn("tenure_months", 0, 120),
    NumericColumn("monthly_charges", 0, 500),
    NumericColumn("support_calls", 0, 100),
    NumericColumn("usage_gb", 0, 10_000),
)
CATEGORICAL_COLUMN = "contract"
RAW_COLUMNS: tuple[str, ...] = (*(c.name for c in NUMERIC_COLUMNS), CATEGORICAL_COLUMN)

MIN_ROWS = 500
MIN_LABEL_RATE = 0.05
MAX_LABEL_RATE = 0.95


def validate_inputs(frame: pd.DataFrame) -> list[str]:
    """Return every schema violation found in the raw feature columns of ``frame``."""
    missing = [name for name in RAW_COLUMNS if name not in frame.columns]
    if missing:
        return [f"missing column: {name}" for name in missing]

    problems: list[str] = []
    for column in NUMERIC_COLUMNS:
        series = frame[column.name]
        if not pd.api.types.is_numeric_dtype(series):
            problems.append(f"{column.name}: expected numeric, got {series.dtype}")
            continue
        if series.isna().any():
            problems.append(f"{column.name}: {int(series.isna().sum())} null values")
        out_of_range = int(((series < column.minimum) | (series > column.maximum)).sum())
        if out_of_range:
            problems.append(
                f"{column.name}: {out_of_range} values outside [{column.minimum}, {column.maximum}]"
            )
    unknown = sorted(set(frame[CATEGORICAL_COLUMN].dropna().unique()) - set(CONTRACT_TYPES))
    if unknown:
        problems.append(f"{CATEGORICAL_COLUMN}: unknown categories {unknown}")
    if frame[CATEGORICAL_COLUMN].isna().any():
        problems.append(f"{CATEGORICAL_COLUMN}: null values")
    return problems


def validate_training_frame(frame: pd.DataFrame) -> list[str]:
    """Validate a labelled dataset: input schema, size and label balance."""
    problems = validate_inputs(frame)
    if len(frame) < MIN_ROWS:
        problems.append(f"too few rows: {len(frame)} < {MIN_ROWS}")
    if LABEL_COLUMN not in frame.columns:
        problems.append(f"missing column: {LABEL_COLUMN}")
        return problems
    labels = frame[LABEL_COLUMN]
    if not labels.isin([0, 1]).all():
        problems.append(f"{LABEL_COLUMN}: values other than 0/1")
        return problems
    rate = float(labels.mean())
    if not MIN_LABEL_RATE <= rate <= MAX_LABEL_RATE:
        problems.append(
            f"{LABEL_COLUMN}: positive rate {rate:.3f} outside [{MIN_LABEL_RATE}, {MAX_LABEL_RATE}]"
        )
    return problems
