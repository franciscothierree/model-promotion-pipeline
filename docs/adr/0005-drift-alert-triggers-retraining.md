# ADR 0005: Drift alert to retraining through Alertmanager and the Argo event endpoint

Status: accepted

## Context

A drift signal must start the training workflow without a person in the loop.
The usual tool is Argo Events (EventBus, EventSource, Sensor: three more
workloads). The node has no memory to spare (ADR 0002).

## Decision

Use what is already running:

1. The `drift-check` workflow (a `CronWorkflow`, every 10 minutes) compares
   recent live inputs with the champion's training data using Evidently and
   pushes `mpp_drift_share` to the Pushgateway. A batch job cannot be
   scraped, hence the push.
2. Prometheus evaluates `InputDriftDetected`: `mpp_drift_share >= 0.5`, and
   the result is less than 25 minutes old (the Pushgateway never expires a
   value, so the rule checks `mpp_drift_last_check_timestamp_seconds`).
3. Alertmanager posts the alert to the Argo Server's built-in event endpoint,
   `/api/v1/events/mpp/drift`, authenticating with its own service-account
   token. Its Role allows exactly: list event bindings, get workflow
   templates, create workflows. Kubernetes RBAC cannot restrict `create` by
   name, so this account could create any Workflow in the `mpp` namespace;
   only Alertmanager holds its token.
4. A `WorkflowEventBinding` matches `discriminator == "drift" &&
   payload.status == "firing"` and submits `train-and-promote`.

## Consequences

- No extra component for eventing.
- One retraining per drift episode: Alertmanager does not re-notify while the
  alert keeps firing (`repeat_interval: 12h`). Once the retrained model is the
  champion, its training data becomes the reference, the share drops and the
  alert resolves.
- If the retrained model fails the gate, the alert stays firing and nothing
  retries until the repeat interval. A person has to look, which is the
  intended behaviour for a model that cannot be fixed by retraining alone.
- The rule has no `for:` clause: one drift check at or above 0.5 starts a
  retraining. The check runs every 10 minutes, so waiting for a second one
  would add 10 minutes to every reaction.
- The token restricts Alertmanager, not the endpoint. The Argo Server also
  runs with `--auth-mode=server` so that the UI needs no login, and in that
  mode a request without a token is served with the Argo Server's own service
  account. The Pushgateway accepts any push. Anything that can reach either
  Service from inside the cluster can therefore start a retraining. Dropping
  `--auth-mode=server` closes the first path and costs the login-free UI.
- Live inputs are sampled from one replica's in-memory buffer of the last 500
  records (`GET /recent`). A real system would log requests to durable
  storage; that store is out of scope.
- The drift check looks at input distributions only. It does not see concept
  drift without labels; the gate does, because it scores both models on fresh
  labelled data.
