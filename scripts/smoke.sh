#!/usr/bin/env bash
# CI smoke test: train and deploy v1 on the cluster, then call the API.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

say "Train and deploy v1"
workflow="$(submit_workflow train-and-promote seed=1)"
phase="$(wait_workflow "$workflow")"
if [ "$phase" != Succeeded ]; then
  kubectl -n "$NS" get pods
  kubectl -n "$NS" logs -l "workflows.argoproj.io/workflow=$workflow" -c main --tail=50 || true
  echo "pipeline ended as $phase" >&2
  exit 1
fi
registry_state

say "Call the inference API"
kubectl -n "$NS" exec deploy/loadgen -- python -c '
import httpx
record = {"tenure_months": 3, "monthly_charges": 95.0, "support_calls": 4, "usage_gb": 12.0, "contract": "monthly"}
response = httpx.post("http://churn-api/predict", json={"records": [record]})
response.raise_for_status()
body = response.json()
print(body)
assert body["model_version"] == 1 and body["predictions"][0] in (0, 1)
'
