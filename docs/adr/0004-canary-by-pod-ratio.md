# ADR 0004: Canary traffic split by pod ratio, not by a traffic router

Status: accepted

## Context

Argo Rollouts can shift canary traffic in two ways. With `trafficRouting`
(Traefik, NGINX, Istio and others) the router sends an exact percentage to the
canary. Without it, the controller scales the canary and stable ReplicaSets so
that the pod counts approximate the weight, and one Service spreads requests
over all ready pods.

The cluster is created without an ingress controller (k3d starts with Traefik
and the service load balancer disabled) and the node has no memory to spare
for one (ADR 0002).

## Decision

No traffic router. The `churn-api` Rollout runs 2 replicas behind a single
Service, with one canary step: `setWeight: 50`, an analysis, then 100. During
the analysis one pod runs the new version and one the old. Each serving pod
costs about 125 MiB and the node has none to spare (ADR 0002), so the demo
runs the smallest Rollout that still has a canary to analyse.

The analysis must still judge the canary alone. Argo Rollouts puts the
`rollouts-pod-template-hash` label on every pod. Prometheus copies it onto the
scraped series as `rollouts_pod_template_hash`
(`deploy/monitoring/config/prometheus.yml`), and the Rollout passes the two
hashes to the `AnalysisTemplate` as `canary-hash` and `stable-hash`
(`podTemplateHashValue: Latest` and `Stable`). Each query filters on them.

## Consequences

- Weights are coarse: halves with 2 replicas, so half of live traffic
  reaches a bad canary until the analysis aborts it. A 5% canary would need 20
  replicas or a traffic router.
- The split is a pod ratio, so the actual request share depends on how the
  Service spreads connections. It is approximate, not enforced.
- A canary that receives no traffic produces empty query results, and
  `len(result) > 0` fails the measurement. No evidence means no promotion.
- The `prediction-distribution` metric compares the canary's share of positive
  predictions with the stable version's over the same minute of live traffic,
  so a change in the traffic itself affects both sides equally. It tolerates an
  absolute difference of 0.25. The tolerance is wide on purpose: a retrained
  model is promoted because the relation between inputs and label changed, so
  its positive share is expected to differ from the old model's. The check is
  meant to stop a model whose output is inverted or collapsed to one class. On
  the synthetic data the honest retrain differs from the stale model by 0.16
  and the label-flipped model by 0.57; `tests/test_demo_premise.py` holds both
  sides of the 0.25 limit.
- The first deployment has no stable version to compare with; the Rollout is
  created directly at the champion's version and no canary runs.

## What would change with a router

1. Install the router and add `strategy.canary.trafficRouting` plus separate
   canary and stable Services to the Rollout.
2. Weights become exact and independent of the replica count, so small steps
   (5%, 10%) are possible and fewer replicas are needed.
3. The analysis queries stay the same: they select pods by template hash, not
   by route.
