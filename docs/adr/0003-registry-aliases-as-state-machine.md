# ADR 0003: Registry aliases as the promotion state machine

Status: accepted

## Context

MLflow deprecated model stages (`Staging`, `Production`) in favour of aliases
and tags. The pipeline needs three facts at any time: which version was just
trained, which one serves, and which one to go back to.

## Decision

Three aliases on the registered model `churn-classifier`, moved only by
`mpp.registry`:

| Alias | Meaning | Moved by |
|---|---|---|
| `candidate` | registered, not yet judged | `register` step |
| `champion` | what serving should run | gate (on pass), rollback |
| `previous` | the champion before the last promotion | gate (on pass) |

Transitions: `mark_candidate`, `promote`, `reject`, `rollback`. Each version
also carries a `mpp.status` tag (`candidate`, `champion`, `previous`,
`retired`, `rejected`, `rolled_back`) so its history stays readable after aliases move.

The functions take an `AliasStore` protocol. Tests use an in-memory store
(`tests/test_registry.py`) and the real MLflow registry on SQLite
(`tests/test_pipeline.py`).

## Pods pin a version, they do not follow the alias

The deploy step resolves `champion` to a version number once and writes it to
the Rollout's pod-template annotation; the pod receives it as `MODEL_VERSION`.
If pods resolved the alias themselves at start-up, a stable pod restarted in
the middle of a canary would load the canary's model, and the analysis would
compare a version with itself. Without `MODEL_VERSION` the service falls back
to the `champion` alias, which is convenient outside the cluster.

## Consequences

- One level of rollback. A second consecutive rollback raises
  `RegistryStateError` instead of guessing.
- Alias moves are separate API calls, not a transaction. The workflow holds
  an Argo mutex (`promotion`) so two pipelines cannot interleave them; a crash
  between two calls is not repaired automatically.
- The registry is the source of truth for "what should serve"; the Rollout is
  the source of truth for "what does serve". The gate moves `champion` before
  the canary runs, so during a canary the alias names a version that is not
  yet proven. After a failed canary the deploy step puts the Rollout back on
  the version it was serving (read from the Rollout before patching) and rolls
  the registry back to `previous`. If that first read fails, the Rollout was
  never patched and only the registry is rolled back.
- The two can still disagree, and only a log line says so: when an earlier
  deploy step died after the gate (so `previous` never served), or when there
  is no `previous` to restore. Nothing reconciles this automatically.
