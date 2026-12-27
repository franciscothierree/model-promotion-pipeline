# ADR 0001: FastAPI + Argo Rollouts for serving, not KServe

Status: accepted

## Context

The serving layer must load a model from the registry, expose metrics, shift
traffic to a new version in steps, and roll back on an SLO breach. KServe
(v0.21.0 at the time of writing) does all of this through its
`InferenceService` resource and is the usual answer on Kubernetes.

The demo runs on a single node with 3.8 GB of memory shared with MLflow,
PostgreSQL, the object store, Argo and the monitoring stack (ADR 0002).

## Decision

Serve with a small FastAPI application, deployed as an Argo Rollouts `Rollout`
whose canary steps run an `AnalysisTemplate` against Prometheus.

## Why not KServe by default

- **Footprint.** KServe's canary traffic split depends on its Serverless mode,
  which needs Knative Serving and a networking layer (Istio or Kourier), plus
  cert-manager and the KServe controller. That is several controllers and a
  sidecar per pod before the first model is served. Raw-deployment mode is
  lighter but does not split traffic by percentage on its own. This was not
  measured here: the budget left no room to install it next to the rest.
- **What the project is about.** The point is the promotion decision and the
  rollback. Argo Rollouts keeps the analysis queries, thresholds and steps in
  two short YAML files that a reviewer can read in a minute.
- **Rollback signal.** KServe's canary moves traffic but does not judge it; an
  automatic rollback on a metric still needs Argo Rollouts, Flagger or custom
  code on top.

## What would change to adopt KServe

1. Install cert-manager, Knative Serving with Kourier, and KServe; raise the
   node memory accordingly.
2. Replace `deploy/serving/rollout.yaml` and `service.yaml` with an
   `InferenceService`. Its `storageUri` would point at the model version in
   the artifact store, and `canaryTrafficPercent` would replace the
   `setWeight` steps.
3. Move the feature code into a KServe custom predictor (a `kserve.Model`
   subclass calling `mpp.features.build_features`) so the skew guarantee is
   kept. The stock scikit-learn runtime would bypass it.
4. Replace `mpp.rollout` (patch the Rollout, wait for the verdict) with a
   client that patches `canaryTrafficPercent` step by step and queries
   Prometheus itself, or keep Argo Rollouts and point it at the Knative
   revisions.
5. Keep everything else: pipeline, gate, registry aliases, drift job and alert
   do not depend on the serving layer.

## Consequences

- No scale-to-zero, no model-server protocol (V2 inference), no multi-model
  serving. They are out of scope.
- Traffic is split by pod ratio, not by a router (ADR 0004).
