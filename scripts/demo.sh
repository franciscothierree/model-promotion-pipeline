#!/usr/bin/env bash
# The whole story: v1 -> drift -> alert -> retraining -> gate -> canary -> v2.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

if champion_version > /dev/null 2>&1; then
  echo "a champion already exists: run 'make demo-clean' before 'make demo'" >&2
  exit 1
fi

# The scheduled drift check is paused for the length of the demo, which runs
# the same check by hand at the moments the story needs it.
schedule() { # true|false
  kubectl -n "$NS" patch cronworkflow drift-check --type merge \
    -p "{\"spec\":{\"suspend\":$1}}" > /dev/null
}
schedule true
trap 'schedule false' EXIT

say "1/6 Train v1 on baseline data and deploy it"
workflow="$(submit_workflow train-and-promote seed=1)"
echo "  workflow: $workflow"
phase="$(wait_workflow "$workflow")"
[ "$phase" = Succeeded ] || { echo "v1 pipeline ended as $phase" >&2; exit 1; }
step_logs "$workflow" gate
echo "  registry:"; registry_state
v1="$(champion_version)"
echo "  provenance recorded on v$v1:"; version_tags "$v1"
echo "  serving pods:"; serving_versions

say "2/6 Inject drift: the data source switches to the drifted regime"
kubectl -n "$NS" patch configmap data-source --type merge \
  -p '{"data":{"MPP_DATA_REGIME":"drifted"}}' > /dev/null
kubectl -n "$NS" rollout restart deploy/loadgen > /dev/null
kubectl -n "$NS" rollout status deploy/loadgen --timeout=120s > /dev/null
echo "  live traffic now comes from the drifted regime; waiting 75 s for it to reach every replica"
sleep 75

say "3/6 Drift check (Evidently) against v$v1's training data"
echo "  (the CronWorkflow runs this check every 10 minutes; the demo runs it now)"
run_drift_check
echo "  mpp_drift_share in Prometheus: $(prom_value mpp_drift_share)"

say "4/6 Alert fires and starts the retraining workflow"
retrain=""
for _ in $(seq 1 72); do
  retrain="$(kubectl -n "$NS" get workflows -o name | grep retrain-on-drift- | head -1 | cut -d/ -f2 || true)"
  [ -n "$retrain" ] && break
  sleep 5
done
[ -n "$retrain" ] || { echo "no retraining workflow appeared within 6 minutes" >&2; exit 1; }
echo "  alert state: $(prom_value 'ALERTS{alertname="InputDriftDetected",alertstate="firing"}' | sed 's/^1$/firing/')"
echo "  workflow started by Alertmanager: $retrain"

say "5/6 Retraining, promotion gate, canary rollout"
phase="$(wait_workflow "$retrain")"
[ "$phase" = Succeeded ] || { echo "retraining ended as $phase" >&2; exit 1; }
echo "  gate:"; step_logs "$retrain" gate
echo "  canary:"; step_logs "$retrain" deploy
echo "  analysis runs:"
kubectl -n "$NS" get analysisruns --sort-by=.metadata.creationTimestamp | sed 's/^/    /'

say "6/6 Result"
v2="$(champion_version)"
[ "$v2" != "$v1" ] || { echo "champion did not change" >&2; exit 1; }
echo "  registry:"; registry_state
echo "  serving pods:"; serving_versions
echo "  waiting 45 s, then checking drift against v$v2's training data"
sleep 45
run_drift_check
echo "  mpp_drift_share in Prometheus: $(prom_value mpp_drift_share)"

say "Done: v$v1 -> v$v2. Run 'make ui' for MLflow, Argo, Grafana; 'make demo-bad-model' for the rollback."
