#!/usr/bin/env bash
# Helpers shared by the demo scripts. Written for bash 3.2 (macOS default).

NS=mpp
MODEL=churn-classifier

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# GET a path on an in-cluster service through the API server proxy.
svc_get() { # service:port path
  kubectl get --raw "/api/v1/namespaces/$NS/services/$1/proxy$2"
}

# submit_workflow <template> [name=value ...]  -> prints the workflow name
submit_workflow() {
  local template="$1"; shift
  local arguments="{}" pair
  if [ "$#" -gt 0 ]; then
    arguments="{parameters: ["
    for pair in "$@"; do
      arguments="$arguments{name: ${pair%%=*}, value: \"${pair#*=}\"}, "
    done
    arguments="$arguments]}"
  fi
  kubectl -n "$NS" create -o name -f - <<EOF | cut -d/ -f2
apiVersion: argoproj.io/v1alpha1
kind: Workflow
metadata:
  generateName: ${template}-
spec:
  workflowTemplateRef:
    name: ${template}
  arguments: ${arguments}
EOF
}

# wait_workflow <name> [timeout-seconds]; prints step and rollout changes; echoes final phase
wait_workflow() {
  local name="$1" timeout="${2:-1200}" waited=0 last="" line phase
  while [ "$waited" -lt "$timeout" ]; do
    phase="$(kubectl -n "$NS" get workflow "$name" -o jsonpath='{.status.phase}' 2>/dev/null || true)"
    line="$(kubectl -n "$NS" get workflow "$name" \
      -o jsonpath='{range .status.nodes.*}{.displayName}={.phase} {end}' 2>/dev/null \
      | tr ' ' '\n' | grep -v "^$name=" | sort | tr '\n' ' ' || true)"
    line="$line| $(rollout_line)"
    if [ "$line" != "$last" ]; then
      printf '  [%s] %s\n' "$(date +%H:%M:%S)" "$line" >&2
      last="$line"
    fi
    case "$phase" in Succeeded|Failed|Error) echo "$phase"; return 0 ;; esac
    sleep 5; waited=$((waited + 5))
  done
  echo "Timeout"
}

rollout_line() {
  kubectl -n "$NS" get rollout churn-api -o jsonpath='rollout: phase={.status.phase} step={.status.currentStepIndex}/2 pods-on-new-version={.status.updatedReplicas}/{.spec.replicas}' 2>/dev/null \
    || echo "rollout: not created yet"
}

# step_logs <workflow> <step>: logs of one step's main container
step_logs() {
  local pods pod
  pods="$(kubectl -n "$NS" get pods -l "workflows.argoproj.io/workflow=$1" -o name)"
  pod="$(echo "$pods" | grep -- "-$2-" | head -1 || true)"
  # A single-step workflow has one pod, named after the workflow itself.
  [ -n "$pod" ] || pod="$(echo "$pods" | head -1)"
  # Lines tagged argo=true come from the Argo executor, not from the step.
  kubectl -n "$NS" logs "$pod" -c main | grep -v 'argo=true' | sed 's/^/    /'
}

# GET a path on the MLflow REST API, from inside its own pod. The API-server
# proxy is not used here: MLflow checks the Host header against an allow-list.
mlflow_get() { # path
  kubectl -n "$NS" exec deploy/mlflow -c mlflow -- python -c '
import sys, urllib.request
sys.stdout.write(urllib.request.urlopen("http://localhost:5000" + sys.argv[1]).read().decode())
' "$1"
}

registry_state() {
  mlflow_get "/api/2.0/mlflow/registered-models/get?name=$MODEL" | python3 -c '
import json, sys
model = json.load(sys.stdin)["registered_model"]
aliases = {a["alias"]: a["version"] for a in model.get("aliases", [])}
for alias in ("champion", "previous", "candidate"):
    print(f"    {alias:<10} -> " + (f"v{aliases[alias]}" if alias in aliases else "(unset)"))
'
}

champion_version() {
  mlflow_get "/api/2.0/mlflow/registered-models/alias?name=$MODEL&alias=champion" \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["model_version"]["version"])'
}

version_tags() { # version
  mlflow_get "/api/2.0/mlflow/model-versions/get?name=$MODEL&version=$1" | python3 -c '
import json, sys
tags = {t["key"]: t["value"] for t in json.load(sys.stdin)["model_version"].get("tags", [])}
for key in sorted(tags):
    if key.startswith("mpp."):
        print(f"    {key} = {tags[key]}")
'
}

prom_value() { # promql -> first sample value, or "none"
  local query
  query="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$1")"
  svc_get prometheus:9090 "/api/v1/query?query=$query" | python3 -c '
import json, sys
result = json.load(sys.stdin)["data"]["result"]
print(result[0]["value"][1] if result else "none")
'
}

serving_versions() {
  kubectl -n "$NS" get pods -l app=churn-api \
    -o jsonpath='{range .items[*]}    {.metadata.name}  model-version={.metadata.annotations.mpp\.dev/model-version}  {.status.phase}{"\n"}{end}'
}

# Runs the drift check now; retries while replicas have too few recent records.
run_drift_check() {
  local workflow phase logs attempt
  for attempt in 1 2 3; do
    workflow="$(submit_workflow drift-check)"
    phase="$(wait_workflow "$workflow" 300 2>/dev/null)"
    [ "$phase" = Succeeded ] || { echo "drift check $workflow ended as $phase" >&2; return 1; }
    logs="$(step_logs "$workflow" drift-check)"
    if echo "$logs" | grep -q 'drift check against'; then
      echo "$logs" | grep 'drift check against'
      return 0
    fi
    echo "    drift check skipped (attempt $attempt), retrying in 20 s"
    sleep 20
  done
  echo "drift check kept being skipped" >&2
  return 1
}
