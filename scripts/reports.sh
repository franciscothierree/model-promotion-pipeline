#!/usr/bin/env bash
# Download the newest Evidently report and the champion's model card from MLflow.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh
mkdir -p reports

kubectl -n "$NS" port-forward svc/mlflow 15000:5000 > /dev/null &
forward=$!
trap 'kill $forward' EXIT
for _ in $(seq 1 15); do
  curl -fs http://localhost:15000/health > /dev/null 2>&1 && break
  sleep 1
done
MLFLOW_TRACKING_URI=http://localhost:15000 MLFLOW_DISABLE_AGENT_HINT=1 \
  MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR=false uv run --frozen --all-extras python - <<'PY'
from pathlib import Path

import mlflow
from mlflow import MlflowClient

client = MlflowClient()
champion = client.get_model_version_by_alias("churn-classifier", "champion")
card = mlflow.artifacts.load_text(f"runs:/{champion.run_id}/model_card.md")
Path("reports/model_card.md").write_text(card)
print(f"reports/model_card.md (v{champion.version})")

experiment = client.get_experiment_by_name("drift-monitoring")
if experiment is not None:
    latest = client.search_runs([experiment.experiment_id], order_by=["start_time DESC"], max_results=1)
    if latest:
        html = mlflow.artifacts.load_text(f"runs:/{latest[0].info.run_id}/drift_report.html")
        Path("reports/drift_report.html").write_text(html)
        print(f"reports/drift_report.html ({latest[0].info.run_name})")
PY
