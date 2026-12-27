#!/usr/bin/env bash
# Create or delete the single-node cluster with k3d (default) or kind.
# The kubeconfig is written to ./.kubeconfig; ~/.kube/config is not touched.
set -euo pipefail

action="${1:?usage: cluster.sh create|delete}"
cluster="${CLUSTER:-mpp}"
provider="${CLUSTER_PROVIDER:-k3d}"
kubeconfig="${KUBECONFIG:?KUBECONFIG must point to the project kubeconfig}"

exists() {
  case "$provider" in
    k3d) k3d cluster list -o json | grep -q "\"name\": *\"$cluster\"" ;;
    kind) kind get clusters 2>/dev/null | grep -qx "$cluster" ;;
  esac
}

create() {
  if exists; then
    echo "cluster $cluster already exists ($provider)"
  else
    case "$provider" in
      k3d)
        # No load balancer, ingress or service LB: nothing in the demo uses them.
        k3d cluster create "$cluster" --servers 1 --agents 0 --no-lb \
          --k3s-arg "--disable=traefik@server:0" \
          --k3s-arg "--disable=servicelb@server:0" \
          --kubeconfig-update-default=false --wait --timeout 180s
        ;;
      kind)
        kind create cluster --name "$cluster" --kubeconfig "$kubeconfig" --wait 180s
        ;;
      *) echo "unknown CLUSTER_PROVIDER: $provider" >&2; exit 2 ;;
    esac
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
  case "$provider" in
    k3d) k3d cluster delete "$cluster" ;;
    kind) kind delete cluster --name "$cluster" ;;
  esac
}

"$action"
