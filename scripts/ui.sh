#!/usr/bin/env bash
# Port-forward the four UIs until interrupted.
set -euo pipefail
trap 'trap - INT TERM EXIT; kill $(jobs -p) 2>/dev/null' INT TERM EXIT
kubectl -n mpp port-forward svc/mlflow 5001:5000 > /dev/null &
kubectl -n argo port-forward svc/argo-server 2746:2746 > /dev/null &
kubectl -n mpp port-forward svc/grafana 3000:3000 > /dev/null &
kubectl -n mpp port-forward svc/prometheus 9090:9090 > /dev/null &
cat <<'EOF'
MLflow      http://localhost:5001   (runs, registry aliases, model card, Evidently report)
Argo        http://localhost:2746   (workflows in namespace mpp)
Grafana     http://localhost:3000   (dashboard "Model promotion")
Prometheus  http://localhost:9090   (alerts)
Ctrl-C to stop.
EOF
wait
