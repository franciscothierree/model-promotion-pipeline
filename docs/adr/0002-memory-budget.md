# ADR 0002: Memory budget of the single node

Status: accepted

## Context

The demo has to run on a laptop: an Apple M1 with 8 GB of RAM, Docker in a
Colima VM with 2 vCPUs and 3.8 GiB of memory, no swap inside the VM. About
450 MiB of that VM was already used by two containers of another project, and
the Docker daemon needs its share. What is left for a whole MLOps platform is
a little under 3 GiB.

The first complete install did not fit. During the first deployment the VM
reported memory pressure (PSI `some` 28 %, about 100 major page faults per
second), the API server stopped answering within the TLS handshake timeout,
and the Argo controllers lost their leader leases. Every number below was
measured on that machine with `docker stats`, `/proc/<pid>/status` or
cAdvisor (`make footprint`).

## Decision

Treat memory as the design constraint and pay for it in features, in this
order.

| Choice | Measured effect |
|---|---|
| k3d (k3s) instead of kind as the local cluster | Bare node 691 MiB (k3s v1.37.4) against 866 MiB (kind v0.33.0, node v1.37.0) |
| k3s without traefik, servicelb, local-storage, metrics-server, Helm controller, network policy controller and cloud controller | Not measured separately; the demo uses none of them |
| Upstream "minimal" CRDs for Argo Workflows instead of the "full" ones in `install.yaml` | k3s process 1.59 GiB with the full CRDs, 0.64 to 0.80 GiB with the minimal ones |
| MLflow job executor switched off (`MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false`) | Server 1.44 GiB (OOM-killed at a 900 MiB limit) down to 379 MiB |
| MLflow app started directly under uvicorn, not through `mlflow server` | The `mlflow server` parent process stays resident at 189 MiB; without it the pod uses about 240 MiB |
| Plain Prometheus, Alertmanager, Pushgateway and Grafana Deployments instead of kube-prometheus-stack | 51 + 18 + 15 + 249 MiB (table below); no operator, no node-exporter, no kube-state-metrics |
| No KServe, Knative or Istio (ADR 0001); no Argo Events (ADR 0005) | Not installed, so not measured |
| 2 serving replicas and one canary step instead of 4 replicas and two steps (ADR 0004) | About 170 MiB per serving pod |
| One workflow at a time (`parallelism: 1`) | A pipeline step and a drift check side by side cost about 400 MiB |
| Drift check every 10 minutes instead of every 5; load generator at 4 requests per second instead of 8 | Fewer 200 MiB pods starting; the load generator used 30 % of a core at 8 requests per second |
| One replica and small requests and limits for every platform component | See the table below |

Working-set memory per pod after `make demo`, from cAdvisor (`make footprint`):

| Pod | MiB |
|---|---|
| Grafana | 249 |
| MLflow | 237 |
| Serving API, 2 pods | 180 + 167 |
| SeaweedFS | 108 |
| Load generator | 85 |
| Prometheus | 51 |
| PostgreSQL | 40 |
| Argo Rollouts controller | 31 |
| Argo Server | 28 |
| Argo workflow controller | 26 |
| Alertmanager | 18 |
| CoreDNS | 17 |
| Pushgateway | 15 |
| Total in pods | 1251 |

The node container as a whole, Kubernetes included (`docker stats`, sampled
every 20 seconds during `make demo`): 2.17 GiB at rest after the demo, 2.56 GiB
at the peak, during the canary, when a third serving pod and the deploy step
run. At that peak the VM still had 0.70 GiB available. A pipeline step pod
uses 150 to 320 MiB while it runs.

Two things are not memory but come from the same machine:

- Disk. The pipeline image is 2.0 GB (MLflow, Evidently, scikit-learn) and is
  built as one extra layer on top of the 856 MB serving image, so the two
  share everything else. Importing both into the node costs the same space a
  second time.
- CPU. With 2 vCPUs, a busy host makes every step slower. Training and deploying
  v1 took 3 minutes on a quiet host; while another project was compiling on
  the same machine it had not finished after 17 minutes. The demo's waits are
  sized for a slow host.

## Consequences

- The demo fits, with roughly 1 GiB of the VM left for the page cache. It does
  not fit if anything else of size runs in the same VM.
- Starting the MLflow app under uvicorn relies on the environment variables
  `mlflow server` passes to its child process. They are internal to MLflow and
  can change with a version; the version is pinned and the manifest names the
  flags each variable stands for.
- The minimal CRDs carry no validation schema: a malformed Workflow is
  rejected by the controller at run time, not by the API server at submit
  time. `make manifests` and the CI smoke job are the check.
- One workflow at a time means a drift check waits while a pipeline runs, and
  a retraining run waits for a drift check to finish.
- A single canary step at 50 % exposes half of live traffic to a bad model
  until the analysis aborts it (about 45 seconds in the demo).
- k3s keeps its state in SQLite. Under a starved host its compaction once
  exceeded its deadline and k3s restarted itself; the cluster recovered
  without help in about a minute. An etcd-backed cluster (kind) does not have
  this failure, and costs 175 MiB more.

## Alternatives considered

1. kind locally. Rejected on the measured 175 MiB; kept for CI, where memory
   is not short.
2. A bigger VM. Not available: the machine has 8 GB in total and the VM size
   belongs to the machine's owner, not to this project.
3. Dropping Grafana (249 MiB, the largest optional component). Rejected: the
   dashboard is the fastest way to see the canary and the rollback happen.
