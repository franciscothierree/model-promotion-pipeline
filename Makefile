# model-promotion-pipeline — everything runs through these targets.
# Requires: docker (Colima or Docker Desktop), k3d or kind, kubectl, uv, make, python3.

CLUSTER          ?= mpp
# k3d (default, lighter) or kind (used in CI). See docs/adr/0002-memory-budget.md.
CLUSTER_PROVIDER ?= k3d
export KUBECONFIG := $(CURDIR)/.kubeconfig
export CLUSTER CLUSTER_PROVIDER

.DEFAULT_GOAL := help
.PHONY: help test lint typecheck unit manifests images cluster platform demo demo-bad-model \
        demo-clean smoke ui footprint reports

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

test: lint typecheck unit ## Lint, type-check and unit tests (same as CI)

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy

unit:
	uv run pytest

manifests: ## Render every kustomization (needs network for the pinned Argo manifests)
	@for dir in argo platform monitoring pipeline serving; do \
		kubectl kustomize deploy/$$dir > /dev/null && echo "deploy/$$dir ok" || exit 1; \
	done

images: ## Build the pipeline and serving images from the same wheel
	docker build -f docker/Dockerfile --target pipeline -t mpp-pipeline:dev .
	docker build -f docker/Dockerfile --target serving -t mpp-serving:dev .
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
