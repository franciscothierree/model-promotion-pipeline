#!/usr/bin/env bash
# Force a worse model past the gate and show the canary analysis catching it.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

kubectl -n "$NS" get rollout churn-api > /dev/null 2>&1 \
  || { echo "no model is deployed yet: run 'make demo' first" >&2; exit 1; }

before="$(champion_version)"
analysis_before="$(kubectl -n "$NS" get analysisruns -o name)"
say "1/3 Current state: v$before is the champion"
registry_state
echo "  serving pods:"; serving_versions

say "2/3 Train on inverted labels and force the promotion past the gate"
workflow="$(submit_workflow train-and-promote seed=3 flip-labels=true force-promote=true)"
echo "  workflow: $workflow"
phase="$(wait_workflow "$workflow")"
echo "  gate:"; step_logs "$workflow" gate
echo "  canary:"; step_logs "$workflow" deploy
echo "  analysis runs:"
kubectl -n "$NS" get analysisruns --sort-by=.metadata.creationTimestamp | sed 's/^/    /'
failed_run="$(kubectl -n "$NS" get analysisruns --sort-by=.metadata.creationTimestamp -o name | tail -1)"
echo "  failed measurements in ${failed_run#*/}:"
kubectl -n "$NS" get "$failed_run" \
  -o jsonpath='{range .status.metricResults[*]}    {.name}: {.phase} (failed {.failed}, successful {.successful}) last value {.measurements[-1:].value}{"\n"}{end}'

say "3/3 Result"
after="$(champion_version)"
echo "  workflow phase: $phase (expected: Failed)"
echo "  registry:"; registry_state
echo "  $(rollout_line)"
echo "  serving pods:"; serving_versions
ok=true
[ "$phase" = Failed ] || ok=false
[ "$after" = "$before" ] || ok=false
[ "$(kubectl -n "$NS" get rollout churn-api -o jsonpath='{.status.phase}')" = Healthy ] || ok=false
# The failure has to be this run's canary analysis, and the Rollout has to ask for the champion again.
if echo "$analysis_before" | grep -qx "$failed_run"; then ok=false; fi
[ "$(kubectl -n "$NS" get "$failed_run" -o jsonpath='{.status.phase}')" = Failed ] || ok=false
[ "$(kubectl -n "$NS" get rollout churn-api -o jsonpath='{.spec.template.metadata.annotations.mpp\.dev/model-version}')" = "$before" ] || ok=false
if [ "$ok" = true ]; then
  say "Rollback verified: analysis failed, v$before still serves 100% of traffic."
else
  echo "rollback did not end in the expected state" >&2
  exit 1
fi
