# model-promotion-pipeline — everything runs through these targets.
# Requires: docker (Colima or Docker Desktop), k3d or kind, kubectl, uv, make, python3.

CLUSTER          ?= mpp
# k3d (default, lighter) or kind (used in CI). See docs/adr/0002-memory-budget.md.
CLUSTER_PROVIDER ?= k3d
export KUBECONFIG := $(CURDIR)/.kubeconfig
export CLUSTER CLUSTER_PROVIDER
# The runtime dependencies live in extras (one per image); tests need all of them.
UV_RUN := uv run --frozen --all-extras

.DEFAULT_GOAL := help
.PHONY: help test lint typecheck unit test-rules manifests images cluster platform demo demo-bad-model \
        demo-clean smoke ui footprint reports

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

test: lint typecheck unit ## Lint, type-check and unit tests (same as CI)

lint:
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .

typecheck:
	$(UV_RUN) mypy

unit:
	$(UV_RUN) pytest

test-rules: ## promtool: config syntax and the drift alert's unit test (needs docker)
	docker run --rm -v "$(CURDIR)/deploy/monitoring:/m:ro" --entrypoint promtool \
		prom/prometheus:v3.17.0 check config --syntax-only /m/config/prometheus.yml
	docker run --rm -v "$(CURDIR)/deploy/monitoring:/m:ro" --entrypoint promtool \
		prom/prometheus:v3.17.0 test rules /m/tests/rules_test.yml

manifests: ## Render every kustomization (needs network for the pinned Argo manifests)
	@for dir in argo platform monitoring pipeline serving; do \
		kubectl kustomize deploy/$$dir > /dev/null && echo "deploy/$$dir ok" || exit 1; \
	done

images: ## Build the serving image and the pipeline image layered on top of it
	docker build -f docker/Dockerfile --target serving -t mpp-serving:dev .
	docker build -f docker/Dockerfile --target pipeline -t mpp-pipeline:dev .
	scripts/check-image-skew.sh

cluster: ## Create the single-node cluster
	scripts/cluster.sh create

platform: images cluster ## Install MLflow, Argo, monitoring, pipeline and serving
	scripts/install.sh

demo: platform ## v1 -> drift -> alert -> retrain -> gate -> canary -> v2
	scripts/demo.sh

demo-bad-model: ## Force a worse model through; watch the analysis fail and the rollback
	scripts/demo-bad-model.sh

smoke: platform ## CI: train and deploy v1, then call the API
	scripts/smoke.sh

ui: ## Port-forward MLflow, Argo, Grafana and Prometheus
	scripts/ui.sh

footprint: ## Measured memory per pod and for the node
	scripts/footprint.sh

reports: ## Download the latest Evidently report and model card into reports/
	scripts/reports.sh

demo-clean: ## Delete the cluster and local images
	scripts/cluster.sh delete
	-docker image rm mpp-pipeline:dev mpp-serving:dev
	rm -f .kubeconfig
