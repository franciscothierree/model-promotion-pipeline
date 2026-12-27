#!/usr/bin/env bash
# Create or delete the single-node cluster with k3d (default) or kind.
# The kubeconfig is written to ./.kubeconfig; ~/.kube/config is not touched.
set -euo pipefail

action="${1:-}"
cluster="${CLUSTER:-mpp}"
provider="${CLUSTER_PROVIDER:-k3d}"
kubeconfig="${KUBECONFIG:?KUBECONFIG must point to the project kubeconfig}"
K3S_IMAGE="rancher/k3s:v1.37.4-k3s1"

case "$provider" in
  k3d|kind) ;;
  *) echo "unknown CLUSTER_PROVIDER: $provider (use k3d or kind)" >&2; exit 2 ;;
esac

exists() {
  local clusters
  if [ "$provider" = k3d ]; then
    k3d cluster get "$cluster" > /dev/null 2>&1
  else
    clusters="$(kind get clusters 2>/dev/null)"
    echo "$clusters" | grep -qx "$cluster"
  fi
}

create() {
  if exists; then
    echo "cluster $cluster already exists ($provider)"
  elif [ "$provider" = k3d ]; then
    # Everything the demo does not use is switched off to save memory (ADR 0002).
    k3d cluster create "$cluster" --image "$K3S_IMAGE" --servers 1 --agents 0 --no-lb \
      --k3s-arg "--disable=traefik,servicelb,local-storage,metrics-server@server:0" \
      --k3s-arg "--disable-helm-controller@server:0" \
      --k3s-arg "--disable-network-policy@server:0" \
      --k3s-arg "--disable-cloud-controller@server:0" \
      --kubeconfig-update-default=false --wait --timeout 180s
  else
    kind create cluster --name "$cluster" --kubeconfig "$kubeconfig" --wait 180s
  fi
  if [ "$provider" = k3d ]; then
    k3d kubeconfig get "$cluster" > "$kubeconfig"
  else
    kind get kubeconfig --name "$cluster" > "$kubeconfig"
  fi
  chmod 600 "$kubeconfig"
  kubectl wait --for=condition=Ready node --all --timeout=180s
}

delete() {
  if [ "$provider" = k3d ]; then
    k3d cluster delete "$cluster"
  else
    kind delete cluster --name "$cluster"
  fi
}

case "$action" in
  create|delete) "$action" ;;
  *) echo "usage: cluster.sh create|delete" >&2; exit 2 ;;
esac
