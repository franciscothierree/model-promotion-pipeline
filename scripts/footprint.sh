#!/usr/bin/env bash
# Measured memory: per pod (kubelet cAdvisor via Prometheus) and for the node container.
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/lib.sh

echo "Working-set memory per pod (MiB):"
query="$(python3 -c 'import urllib.parse; print(urllib.parse.quote("sum by (namespace, pod) (container_memory_working_set_bytes{container!=\"\",container!=\"POD\"})"))')"
svc_get prometheus:9090 "/api/v1/query?query=$query" | python3 -c '
import json, sys
rows = sorted(
    ((float(s["value"][1]) / 2**20, s["metric"]["namespace"], s["metric"]["pod"])
     for s in json.load(sys.stdin)["data"]["result"]),
    reverse=True,
)
for mib, namespace, pod in rows:
    print(f"  {mib:7.0f}  {namespace}/{pod}")
print(f"  {sum(r[0] for r in rows):7.0f}  total in pods")
'
echo
echo "Node container (everything in the cluster, including Kubernetes itself):"
docker stats --no-stream --format '  {{.Name}}  {{.MemUsage}}' | grep -E "(k3d-|kind-|^  )${CLUSTER:-mpp}" || true
