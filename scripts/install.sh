#!/usr/bin/env bash
# Load the images into the cluster and install every component.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

say "Loading images into the cluster"
case "${CLUSTER_PROVIDER:-k3d}" in
  k3d) k3d image import mpp-pipeline:dev mpp-serving:dev -c "${CLUSTER:-mpp}" ;;
  kind) kind load docker-image mpp-pipeline:dev mpp-serving:dev --name "${CLUSTER:-mpp}" ;;
esac

say "Installing Argo Workflows and Argo Rollouts"
# Server-side apply: the Argo CRDs are too large for client-side annotations.
kubectl apply --server-side --force-conflicts -k deploy/argo > /dev/null
kubectl wait --for=condition=Established crd/workflows.argoproj.io crd/rollouts.argoproj.io \
  crd/analysistemplates.argoproj.io crd/workfloweventbindings.argoproj.io --timeout=180s

say "Creating namespace, credentials and build metadata"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f - > /dev/null
if ! kubectl -n "$NS" get secret mpp-credentials > /dev/null 2>&1; then
  # Generated per cluster; nothing is stored in the repository.
  kubectl -n "$NS" create secret generic mpp-credentials \
    --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 16)" \
    --from-literal=AWS_ACCESS_KEY_ID="mpp$(openssl rand -hex 8)" \
    --from-literal=AWS_SECRET_ACCESS_KEY="$(openssl rand -hex 24)" > /dev/null
fi
commit=unknown
if git rev-parse HEAD > /dev/null 2>&1; then
  commit="$(git rev-parse HEAD)"
  [ -z "$(git status --porcelain)" ] || commit="$commit-dirty"
fi
# Images are loaded without a registry, so the digest recorded is the local image ID.
kubectl -n "$NS" create configmap build-info \
  --from-literal=MPP_GIT_COMMIT="$commit" \
  --from-literal=MPP_IMAGE_DIGEST="$(docker image inspect mpp-pipeline:dev --format '{{.Id}}')" \
  --dry-run=client -o yaml | kubectl apply -f - > /dev/null
# The data source starts in the baseline regime; an existing value is kept.
kubectl -n "$NS" get configmap data-source > /dev/null 2>&1 \
  || kubectl -n "$NS" create configmap data-source --from-literal=MPP_DATA_REGIME=baseline > /dev/null

say "Installing MLflow, monitoring, pipeline and serving"
for component in platform monitoring pipeline serving; do
  kubectl apply -k "deploy/$component" > /dev/null
done

say "Waiting for the platform to be ready"
kubectl -n argo rollout status deploy/workflow-controller deploy/argo-server --timeout=300s
kubectl -n argo-rollouts rollout status deploy/argo-rollouts --timeout=300s
for deployment in postgres seaweedfs mlflow prometheus alertmanager pushgateway grafana; do
  kubectl -n "$NS" rollout status "deploy/$deployment" --timeout=420s
done
