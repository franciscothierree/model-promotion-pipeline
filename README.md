# model-promotion-pipeline

A model is only allowed into production if it beats the one already there, and it is taken out again, without a person, if live metrics say it was a mistake. This repository is that promotion path, built end to end on a single-node Kubernetes cluster that fits in a 3.8 GiB Docker VM: train, evaluate, gate, register, canary, analyse, roll back, detect drift, retrain.

`make demo` runs the whole story in about 12 minutes; `make demo-bad-model` forces a bad model past the gate and shows the canary analysis sending it back. The output of both, from a real run, is in [`docs/`](docs/).

## What it demonstrates

- **A promotion gate as code.** Four checks decide whether a candidate replaces the champion; the decision is stored with the model ([`src/mpp/gate.py`](src/mpp/gate.py)).
- **Registry aliases as a state machine.** `candidate`, `champion` and `previous` in the MLflow registry, with tested transitions and one level of rollback ([`src/mpp/registry.py`](src/mpp/registry.py)).
- **Canary with automatic rollback.** An Argo Rollouts canary judged by three Prometheus queries scoped to the canary pods (one compares them with the stable pods); a failed analysis puts the Rollout and the registry back ([`deploy/serving/`](deploy/serving), [`src/mpp/deploy.py`](src/mpp/deploy.py)).
- **Drift that starts retraining.** An Evidently check pushes a metric, a Prometheus alert fires, Alertmanager posts it to the Argo Server, and the training workflow starts ([`deploy/pipeline/`](deploy/pipeline), [`deploy/monitoring/`](deploy/monitoring)).
- **No training/serving skew.** One feature function, one wheel in both images, tests that compare the two paths bit for bit ([`src/mpp/features.py`](src/mpp/features.py), [`tests/test_skew.py`](tests/test_skew.py)).
- **A measured memory budget.** Every component was sized against measurements; the choices are in [ADR 0002](docs/adr/0002-memory-budget.md).

## Architecture

```mermaid
flowchart LR
  DS["ConfigMap data-source"]

  subgraph WF["Argo Workflow train-and-promote"]
    direction LR
    V["validate-data"] --> T["train"] --> E["evaluate"] --> R["register"] --> G["gate"] --> D["deploy"]
  end

  subgraph ML["MLflow"]
    MS["tracking server and registry"]
    PG[("PostgreSQL")]
    S3[("SeaweedFS S3")]
    MS --> PG
    MS --> S3
  end

  subgraph SV["Rollout churn-api"]
    ST["stable pods"]
    CA["canary pods"]
  end

  LG["loadgen"]
  AT["AnalysisTemplate canary-slo"]
  PR["Prometheus"]
  PGW["Pushgateway"]
  AM["Alertmanager"]
  AS["Argo Server event endpoint"]
  EB["WorkflowEventBinding retrain-on-drift"]
  DC["CronWorkflow drift-check"]
  GF["Grafana"]

  DS --> V
  DS --> LG
  WF -->|"runs, aliases"| MS
  D -->|"sets model version"| SV
  SV -->|"loads pinned version"| MS
  LG -->|"POST /predict"| SV
  PR -->|"scrapes /metrics"| SV
  AT -->|"queries"| PR
  AT -->|"verdict"| SV
  DC -->|"GET /recent"| SV
  DC -->|"training data"| MS
  DC -->|"mpp_drift_share"| PGW
  PR -->|"scrapes"| PGW
  PR -->|"InputDriftDetected"| AM
  AM -->|"webhook"| AS
  AS --> EB
  EB -->|"submits"| WF
  GF -->|"queries"| PR
```

## Quick start

Requirements:

- Docker (Colima or Docker Desktop), with at least 3.8 GiB for the VM and nothing else of size running in it
- About 8 GB free on Docker's data disk for the two images and the cluster: in the recorded run free space went from 13 GB to 5.2 GB. With 3.6 GB free the node evicted pods under `DiskPressure` during the install and `make demo` timed out waiting for the platform. `docker builder prune` frees the build cache.
- k3d (default) or kind (`CLUSTER_PROVIDER=kind`, used in CI)
- kubectl, uv, make, python3, git, openssl, curl
- Network access on first install: the Argo manifests are fetched from their GitHub releases

```sh
make demo            # build images, create the cluster, install the platform, run the scenario
make demo-bad-model  # after `make demo`: force a worse model past the gate, watch the rollback
make ui              # port-forward MLflow, Argo, Grafana and Prometheus
make test            # ruff, mypy, pytest (no cluster needed)
make demo-clean      # delete the cluster, the two local images and .kubeconfig
```

| Command | What it does |
|---|---|
| `make demo` | Trains and deploys v1 on baseline data, switches the data source to the drifted regime, runs the drift check, waits for the alert to start `retrain-on-drift-*`, follows the gate and the canary, then checks drift again against v2. |
| `make demo-bad-model` | Submits the workflow with `flip-labels=true force-promote=true`, prints the failed analysis measurements, and exits non-zero unless the workflow failed, a new AnalysisRun ended `Failed`, the champion is unchanged and the Rollout is `Healthy` on the champion's version. |
| `make ui` | Four `kubectl port-forward` processes; Ctrl-C stops them. |
| `make test` | `ruff check`, `ruff format --check`, `mypy` (strict), `pytest`. |
| `make demo-clean` | `k3d cluster delete` or `kind delete cluster`, then removes `mpp-pipeline:dev`, `mpp-serving:dev` and `.kubeconfig`. |

Other targets: `make test-rules` (promtool config check and alert unit test, needs Docker), `make manifests` (renders every kustomization), `make footprint` (memory per pod), `make reports` (downloads the model card and the latest Evidently report into `reports/`), `make help`.

The cluster's kubeconfig is written to `./.kubeconfig`; the default kubeconfig is not modified.

Measured on an Apple M1 with 8 GB of RAM, Docker in a Colima VM with 2 vCPUs and 3.8 GiB of memory:

| | Measured |
|---|---|
| Cluster node at rest after `make demo` (`docker stats`) | 2.17 GiB |
| Cluster node at its peak, during the canary | 2.56 GiB |
| Memory left available in the VM at that peak | 0.70 GiB (two containers of another project used 0.45 GiB) |
| `make demo`, from no cluster and a cleared build cache | 12 min 2 s (722 s) |
| `make demo-bad-model` | 2 min 47 s (167 s) |
| Images | `mpp-serving:dev` 856 MB, `mpp-pipeline:dev` 2.0 GB (one layer on top of the serving image) |

Durations depend on how busy the host is; per-pod figures and the choices that made it fit are in [ADR 0002](docs/adr/0002-memory-budget.md).

## What you see

Lines taken from a real run on the machine described above (full logs: [`docs/demo-output.txt`](docs/demo-output.txt), [`docs/demo-bad-model-output.txt`](docs/demo-bad-model-output.txt)). `make demo`:

```text
==> 1/6 Train v1 on baseline data and deploy it
    2026-12-27 20:00:28,380 INFO min_auc         PASS  auc 0.8307 vs floor 0.7000
    2026-12-27 20:00:28,380 INFO beats_champion  PASS  no champion yet: first promotion
    2026-12-27 20:00:28,380 INFO gate PASSED: v1 is the champion
    champion   -> v1
    previous   -> (unset)
==> 2/6 Inject drift: the data source switches to the drifted regime
==> 3/6 Drift check (Evidently) against v1's training data
    2026-12-27 20:02:25,933 INFO drift check against v1 training data: 4 columns drifted, share 0.80
  mpp_drift_share in Prometheus: 0.8
==> 4/6 Alert fires and starts the retraining workflow
  alert state: firing
  workflow started by Alertmanager: retrain-on-drift-yp9kj
==> 5/6 Retraining, promotion gate, canary rollout
    2026-12-27 20:03:55,776 INFO min_auc         PASS  auc 0.7705 vs floor 0.7000
    2026-12-27 20:03:55,776 INFO beats_champion  PASS  auc 0.7705 vs champion v1 0.6027 + margin 0.0100
    2026-12-27 20:03:55,776 INFO gate PASSED: v2 is the champion
    2026-12-27 20:04:11,969 INFO rolling out v2 (currently deployed: v1)
    2026-12-27 20:05:27,418 INFO rollout complete: v2 serves 100% of traffic
    churn-api-5965f8d4d8-2-1   Successful   82s
==> 6/6 Result
    champion   -> v2
    previous   -> v1
    2026-12-27 20:06:45,122 INFO drift check against v2 training data: 0 columns drifted, share 0.00
  mpp_drift_share in Prometheus: 0
==> Done: v1 -> v2. Run 'make ui' for MLflow, Argo, Grafana; 'make demo-bad-model' for the rollback.
```

`make demo-bad-model`:

```text
==> 2/3 Train on inverted labels and force the promotion past the gate
    2026-12-27 20:08:12,168 INFO min_auc         FAIL  auc 0.2400 vs floor 0.7000
    2026-12-27 20:08:12,168 INFO beats_champion  FAIL  auc 0.2400 vs champion v2 0.7572 + margin 0.0100
    2026-12-27 20:08:12,168 WARNING gate FAILED but --force is set: v3 promoted
    2026-12-27 20:08:29,411 INFO rolling out v3 (currently deployed: v2)
    2026-12-27 20:09:24,937 ERROR rollout of v3 ended as aborted
    2026-12-27 20:09:25,259 WARNING registry rolled back: champion alias is v2 again
    2026-12-27 20:09:30,339 WARNING rollout back on v2: healthy
    prediction-distribution: Failed (failed 2, successful ) last value [0.5288486591988317]
    error-rate: Successful (failed , successful 2) last value [0]
    latency-p95: Successful (failed , successful 2) last value [0.035942065612438914]
==> 3/3 Result
  workflow phase: Failed (expected: Failed)
    champion   -> v2
  rollout: phase=Healthy step=2/2 pods-on-new-version=2/2
==> Rollback verified: analysis failed, v2 still serves 100% of traffic.
```

| UI | URL | What to look at |
|---|---|---|
| MLflow | http://localhost:5001 | Runs, registry aliases, model card, Evidently report |
| Argo | http://localhost:2746 | Workflows in namespace `mpp` |
| Grafana | http://localhost:3000 | Dashboard "Model promotion": traffic share, error rate, p95 latency and positive prediction rate by model version, input drift share |
| Prometheus | http://localhost:9090 | Alerts (`InputDriftDetected`) |

## How promotion works

- **Gate** ([`src/mpp/gate.py`](src/mpp/gate.py)). Candidate and champion are scored on the same 2000 rows, generated for the gate from the current data regime with a seed derived from the candidate's training seed (never equal to it; the champion's seed is not checked). Four checks, all must pass: `input_schema` (model signature equals the serving feature schema), `min_auc` (AUC >= 0.70), `latency_p95` (single-record inference p95 <= 50 ms, measured in the gate's own pod), `beats_champion` (AUC >= champion AUC + 0.01; passes when there is no champion).
- **Decision record.** The checks are stored as `gate_decision.json` on the run and as the `mpp.gate` tag on the version. A rejected candidate makes the `gate` step exit non-zero, so `deploy` does not run.
- **Aliases** ([`src/mpp/registry.py`](src/mpp/registry.py)). `candidate` is set at registration. On pass, `promote` moves the old champion to `previous` and the candidate to `champion`. On fail, `reject` drops `candidate` and tags the version `rejected`. `rollback` points `champion` back at `previous` and deletes `previous`.
- **Deploy** ([`src/mpp/deploy.py`](src/mpp/deploy.py)). The step writes the champion's version number to the Rollout's pod-template annotation `mpp.dev/model-version`; pods receive it as `MODEL_VERSION` and load exactly that version. Changing the annotation starts the canary.
- **Canary** ([`deploy/serving/rollout.yaml`](deploy/serving/rollout.yaml)). 2 replicas; steps: 1 of 2 pods → analysis, then the canary is promoted to 100%.
- **Analysis** ([`deploy/serving/analysis-template.yaml`](deploy/serving/analysis-template.yaml)). Three Prometheus queries, each measured 3 times at 15 s intervals after a 30 s delay; a second failed measurement aborts the rollout.

  | Metric | Passes when |
  |---|---|
  | `error-rate` | 5xx share of canary requests <= 0.05 |
  | `latency-p95` | canary p95 request latency <= 0.25 s |
  | `prediction-distribution` | absolute difference between canary and stable share of positive predictions <= 0.25 |

  An empty query result (canary without traffic) fails the measurement.
- **On failure.** If the Rollout ends aborted, does not settle within the step's 900 s timeout, or the step itself raises, the deploy step calls `registry.rollback` (when there is a `previous`), patches the Rollout back to the version it was serving before (read from the Rollout, not from the registry), waits for it to settle and exits non-zero. A failed first deployment has nothing to return to and is left as is.
- **Retraining trigger** ([`deploy/monitoring/config/rules.yml`](deploy/monitoring/config/rules.yml), [`deploy/pipeline/retrain-on-drift.yaml`](deploy/pipeline/retrain-on-drift.yaml)). `InputDriftDetected` fires when `mpp_drift_share >= 0.5` and the result is less than 25 minutes old. Alertmanager notifies once per episode (`repeat_interval: 12h`); the event binding submits `train-and-promote` with its default parameters.
- The workflow holds an Argo mutex (`promotion`), so two runs cannot move the aliases at the same time.

## Reproducibility and skew

Recorded on every run ([`src/mpp/pipeline.py`](src/mpp/pipeline.py), [`src/mpp/provenance.py`](src/mpp/provenance.py)):

- Parameters `rows`, `seed`, `regime`, `flip_labels`. An empty seed is replaced by a generated one, which is recorded.
- Tags `mpp.data_hash` (SHA-256 of the frame's dtypes and contents), `mpp.git_commit` (suffixed `-dirty` when the tree has uncommitted changes) and `mpp.image_digest`, on the run and copied to the model version.
- The train and test splits as run artifacts, the model with its signature, the test metrics, a model card (`model_card.md`) and the gate decision.

Skew:

- [`src/mpp/features.py`](src/mpp/features.py) is the only place where raw records become model inputs. Training, evaluation, the gate and the API all call `build_features`.
- [`tests/test_skew.py`](tests/test_skew.py) checks that the API hands the model a matrix exactly equal to the one built on the training path, and that online and offline probabilities are identical.
- In [`docker/Dockerfile`](docker/Dockerfile) the `pipeline` image is built `FROM` the `serving` image and adds one layer. [`scripts/check-image-skew.sh`](scripts/check-image-skew.sh) runs in `make images` and fails if the SHA-256 of `features.py` + `schema.py` differs between the two images, or if their numpy, scikit-learn or skops versions differ.
- Dependencies are installed with `uv sync --frozen` from `uv.lock`.

## Design decisions

- [ADR 0001](docs/adr/0001-serving-layer-not-kserve.md): FastAPI with Argo Rollouts for serving, and what adopting KServe would change.
- [ADR 0002](docs/adr/0002-memory-budget.md): the memory budget of the single node and the choices it forced.
- [ADR 0003](docs/adr/0003-registry-aliases-as-state-machine.md): three registry aliases as the promotion state machine; pods pin a version number.
- [ADR 0004](docs/adr/0004-canary-by-pod-ratio.md): canary traffic split by pod ratio, without a traffic router.
- [ADR 0005](docs/adr/0005-drift-alert-triggers-retraining.md): drift alert to retraining through Alertmanager and the Argo Server event endpoint, without Argo Events.

## Tested failure modes

Every test named here runs in `make test` unless the row says otherwise.

| Failure | What happens | Proven by |
|---|---|---|
| Candidate is worse than the champion | Gate fails `beats_champion`; aliases do not move | `tests/test_gate.py::test_worse_challenger_is_rejected`, `tests/test_pipeline.py::test_promotion_lifecycle_across_three_versions` |
| Improvement smaller than the margin | Gate fails `beats_champion` | `tests/test_gate.py::test_improvement_below_the_margin_is_rejected` |
| Model signature differs from the serving schema | Gate fails `input_schema` | `tests/test_gate.py::test_schema_mismatch_is_rejected`, `tests/test_gate.py::test_wrong_column_type_is_rejected` |
| Model too slow | Gate fails `latency_p95` | `tests/test_gate.py::test_slow_model_is_rejected`, `tests/test_gate.py::test_measure_times_single_record_inference` |
| Invalid training data | Run is marked `FAILED`, nothing is trained or registered | `tests/test_pipeline.py::test_invalid_data_stops_the_pipeline_before_training`, `tests/test_schema.py` |
| Bad model forced past the gate | Analysis fails, rollout is aborted, registry and Rollout return to the previous version | `make demo-bad-model` (needs the cluster); forcing is recorded: `tests/test_pipeline.py::test_force_promotes_a_failing_model_and_records_that_it_was_forced` |
| Canary aborted | `champion` alias restored, failed version tagged `rolled_back`, Rollout patched back | `tests/test_deploy.py::test_aborted_canary_rolls_back_registry_and_rollout`, `tests/test_rollout.py::test_wait_reports_an_aborted_canary` |
| Rollout never settles | Wait ends as `timed_out`; same rollback as an abort | `tests/test_rollout.py::test_wait_times_out_when_the_rollout_never_settles`, `tests/test_deploy.py::test_timed_out_canary_rolls_back_registry_and_rollout` |
| API server error during the canary | The wait keeps polling; an error that ends the step still rolls back | `tests/test_rollout.py::test_wait_keeps_polling_when_the_api_server_fails_mid_canary`, `tests/test_deploy.py::test_error_while_waiting_still_rolls_back` |
| API server unreachable before the canary starts | Registry rolled back, Rollout not touched, step fails | `tests/test_deploy.py::test_error_before_the_rollout_is_read_undoes_the_promotion` |
| `previous` alias names a version that never served | Rollout returns to the version it was serving | `tests/test_deploy.py::test_rollback_returns_to_the_deployed_version_not_to_a_previous_that_never_served` |
| Bad model's prediction mix vs an honest retrain | Flipped model differs from stable by more than the analysis limit read from the AnalysisTemplate (0.25); a retrained model stays under it | `tests/test_demo_premise.py::test_canary_analysis_separates_a_bad_model_from_an_honest_retrain` |
| First deployment fails | Nothing to roll back to; step fails without touching the registry | `tests/test_deploy.py::test_failed_first_deployment_has_nothing_to_roll_back_to` |
| Stable pod restarts during a canary | It loads its pinned version, not the `champion` alias | `tests/test_serving.py::test_a_pod_loads_the_pinned_version_not_the_champion` |
| No model available at start-up | The service does not start | `tests/test_serving.py::test_service_does_not_start_without_a_model` |
| Model raises during inference | Response is 500 and counted in `mpp_http_requests_total{code="500"}` | `tests/test_serving.py::test_model_failures_are_counted_as_server_errors` |
| Invalid request | 422, no prediction | `tests/test_serving.py::test_invalid_records_are_refused`, `tests/test_serving.py::test_empty_batch_is_refused` |
| Input drift | Drift share >= 0.5 on drifted traffic, 0 on same-regime traffic; the job pushes it under `job="drift-check"` with the champion's version | `tests/test_drift.py::test_drifted_traffic_is_detected`, `tests/test_drift.py::test_same_regime_shows_no_drift`, `tests/test_drift_job.py::test_drift_job_publishes_the_share_against_the_champions_training_data` |
| Drift after retraining | Share returns to 0 against the new training data | `tests/test_drift.py::test_retraining_on_drifted_data_clears_the_signal` |
| Too few live records | Drift check raises; the job logs a skip, exits 0 and pushes nothing | `tests/test_drift.py::test_too_few_live_records_is_an_error`, `tests/test_drift_job.py::test_drift_job_with_too_few_live_records_is_skipped_and_pushes_nothing` |
| Drift share crosses 0.5 | `InputDriftDetected` fires at 0.6, not at 0.4, resolves at 0, and ignores a result older than 25 minutes | `make test-rules` (needs Docker; [`deploy/monitoring/tests/rules_test.yml`](deploy/monitoring/tests/rules_test.yml)) |
| Manifest and code drift apart | Workflow command lines, analysis queries, alert series, version annotation and event endpoint are checked against the code | `tests/test_manifests.py` |
| Training/serving skew | Feature matrices and probabilities must be exactly equal | `tests/test_skew.py::test_serving_builds_the_same_features_as_training`, `tests/test_skew.py::test_online_and_offline_predictions_agree`; `scripts/check-image-skew.sh` (run by `make images`, needs Docker) |
| Second consecutive rollback | `RegistryStateError` | `tests/test_registry.py::test_rollback_cannot_be_applied_twice` |

## Versions

| Component | Version | Pinned in |
|---|---|---|
| Python | 3.12 | `pyproject.toml`, `docker/Dockerfile` (`python:3.12-slim-bookworm`) |
| uv | 0.14.0 | `docker/Dockerfile`, `.github/workflows/ci.yaml` |
| MLflow (`mlflow`, `mlflow-skinny`) | 3.19.0 | `pyproject.toml` |
| Evidently | 0.7.23 | `pyproject.toml` |
| scikit-learn | 1.10.0 | `uv.lock` |
| FastAPI | 0.168.5 | `uv.lock` |
| pandas | 2.3.3 | `uv.lock` |
| Argo Workflows | v4.1.8 (minimal CRDs) | `deploy/argo/kustomization.yaml`, `deploy/argo/workflows/kustomization.yaml` |
| Argo Rollouts | v1.11.0 | `deploy/argo/rollouts/kustomization.yaml` |
| Prometheus | v3.17.0 | `deploy/monitoring/prometheus.yaml` |
| Alertmanager | v0.35.1 | `deploy/monitoring/alertmanager.yaml` |
| Pushgateway | v1.11.4 | `deploy/monitoring/pushgateway.yaml` |
| Grafana | 13.4.1 | `deploy/monitoring/grafana.yaml` |
| PostgreSQL | 18-alpine | `deploy/platform/postgres.yaml` |
| SeaweedFS | 4.51 | `deploy/platform/seaweedfs.yaml` |

Tools used for the recorded run:

| Tool | Version |
|---|---|
| k3d | v5.9.0, node image `rancher/k3s:v1.37.4-k3s1` (pinned in `scripts/cluster.sh`) |
| kind | v0.33.0 (CI path; used locally only to measure its footprint) |
| kubectl | v1.38.0 |
| Docker | client 29.10.2, server 29.5.2, Colima 0.10.3 |
| uv | 0.14.0 |

## CI

[`.github/workflows/ci.yaml`](.github/workflows/ci.yaml) runs on pushes to `main` and on pull requests, in two jobs:

1. `test`: `make test`, then `make test-rules manifests`.
2. `smoke` (after `test`, with `CLUSTER_PROVIDER=kind`): `make smoke` builds the images, creates a kind cluster, installs the platform, trains and deploys v1, and calls `/predict`. On failure it prints pods, workflows, rollouts, analysis runs and recent events.

**Both jobs pass on GitHub** since commit `096195b`. The first run failed in the `smoke` job: on the amd64 runner the workflow pod's init container was OOM-killed at the executor's 128Mi memory limit, which had been enough on the local arm64 node; the limit is now 256Mi. One earlier attempt also failed on a 503 from `raw.githubusercontent.com` while kustomize fetched the Argo CRDs: the install depends on those remote manifests being reachable.

## Scope and limits

This shows the platform side of MLOps: pipeline, registry, gates, rollout, rollback. The model is deliberately trivial. I have not operated ML systems in production for a client.

Scope:

- The data is synthetic and seeded ([`src/mpp/data.py`](src/mpp/data.py)); the model is a scaled logistic regression. The gate gets labelled data by generating it; a real system has to wait for labels.
- One node. No high availability: every Deployment defined in `deploy/` has one replica; only the API has two.
- PostgreSQL, SeaweedFS, Prometheus and Alertmanager store their data in `emptyDir` volumes. State dies with the pod, and with the cluster.
- The recorded image "digest" is the local Docker image ID of the pipeline image (which is built on top of the serving image). Images are imported into the cluster (`k3d image import` / `kind load`) without a registry, so there is no registry digest to record.
- Grafana measured 249 MiB against a memory limit of 256Mi (ADR 0002, [`deploy/monitoring/grafana.yaml`](deploy/monitoring/grafana.yaml)): 7 MiB of headroom.
- No GPU, no feature store, no multi-model serving.

Promotion and rollback:

- Traffic is split by pod ratio, not by a router (ADR 0004). With 2 replicas the canary receives about half of live traffic.
- One level of rollback. A second consecutive rollback raises an error.
- Alias moves are separate API calls, not a transaction. A crash between two calls is not repaired automatically.
- The gate moves `champion` before the canary runs. If the deploy step's pod is killed after the gate, or a rollback finds no `previous`, the registry and the Rollout disagree and only the step's log says so (ADR 0003). The workflow has no retry and no exit handler.
- `force-promote` is a parameter of the production workflow. Whoever can submit it can bypass the gate; the version is tagged `mpp.forced=true`.
- The `evaluate` step's test metrics go into the model card only. The gate scores both models itself.
- Each gate run draws its own 2000-row holdout, so the same model gets different scores. In the recorded runs v2 scored AUC 0.7705 as the candidate in `make demo` and 0.7572 as the champion in `make demo-bad-model`: a spread of 0.0133, larger than the 0.01 margin of `beats_champion`.
- `wait_workflow` in [`scripts/lib.sh`](scripts/lib.sh) gives up after 1200 s by default. The deploy step can last longer: two waits of 900 s under a 2100 s deadline. On a canary that never settles, the demo script would print `Timeout` while the step is still restoring the previous version.

Drift and retraining:

- Drift is measured on inputs only, sampled from one replica's in-memory buffer of the last 500 records.
- The alert has no `for:` clause: one check at or above 0.5 starts a retraining. If the retrained model fails the gate, nothing retries until Alertmanager's 12 h repeat interval (ADR 0005).

Security (local demo configuration):

- Argo Server runs with `--auth-mode=server` over plain HTTP and Grafana grants anonymous Admin. A request without a token is served with the Argo Server's service account, so the event endpoint that starts retraining is open to anything inside the cluster, as are the Pushgateway, MLflow, Prometheus and the API's `GET /recent` (raw recent inputs).
- No NetworkPolicy (k3s runs with its network policy controller disabled), and no `securityContext` on the workloads defined here; both images run as UID 10001.
- Prometheus's ClusterRole can read pods in every namespace although its pod discovery is limited to `mpp`.

Not verified:

- `make demo` and `make demo-bad-model` have not been rerun since the executor memory limit went from 128Mi to 256Mi (`096195b`); the request is unchanged.
- The recorded runs in `docs/` were made at commit `3c78feb` (the `mpp.git_commit` tag in the output), from a deleted cluster and a cleared build cache. Commits after it change documentation, comments and one test fixture. Neither run exercises the path where the deploy step's first read of the Rollout fails and the registry is rolled back; that path is unit-tested only.
- On kind, only `make smoke` was run, not the full demo.
- The duration of a successful canary analysis is about 60 s by the template (30 s delay, 3 measurements 15 s apart). It was observed once at 2 min 21 s, in an earlier run at commit `d87741c`, and at 60 s in the recorded run (AnalysisRun started 20:04:19, last measurement 20:05:19). The cause of the longer one was not investigated. The failed analysis in `make demo-bad-model` aborted after 45 s (20:08:38 to 20:09:23), as configured.
- Before the recorded run, three attempts at the same commit failed while the platform was starting. The pod events saved from the third show the cause: `The node was low on resource: ephemeral-storage. Threshold quantity: 1047767465, available: 0.` The Docker disk had 3.6 GB free before the cluster started; with the build cache cleared (13 GB free) the run passed. See the disk requirement under "Quick start".
- `make ui` and `make reports` have no recorded run.

## Licence

Apache-2.0, see [LICENSE](LICENSE).
