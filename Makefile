SHELL := /bin/sh

IMAGE_TAG                   ?= dev
AGENT_IMAGE_REPOSITORY     ?= docent
MCP_IMAGE_REPOSITORY ?= docent-mcp
# Override of the Hermes base image (e.g. a mirror); the Dockerfile defaults to the pinned upstream image.
HERMES_BASE_IMAGE           ?=
CHART                       := charts/docent
NAMESPACE                   ?= docent
LINT_ARGS                   := -f examples/values-example.yaml -f $(CHART)/ci/lint-values.yaml

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS=":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

.PHONY: test
test: ## Run docent-mcp checks (rules, GitLab fence, auth guard) in docent-mcp/.venv
	cd docent-mcp && python3 -m venv .venv && .venv/bin/pip install -q . && .venv/bin/python -m tests.test_docent_mcp

.PHONY: lint
lint: ## Lint and render the Helm chart
	helm lint $(CHART) $(LINT_ARGS)
	helm template docent $(CHART) -n $(NAMESPACE) $(LINT_ARGS) >/dev/null

.PHONY: token
token: ## Print a fresh random DOCENT_MCP_TOKEN
	@openssl rand -hex 32

.PHONY: env
env: ## Create .env from .env.example (with a fresh DOCENT_MCP_TOKEN), if it doesn't exist
	@test ! -e .env || { echo ".env already exists"; exit 1; }
	@sed "s/^DOCENT_MCP_TOKEN=.*/DOCENT_MCP_TOKEN=$$(openssl rand -hex 32)/" .env.example > .env
	@echo "Created .env: now fill in the values marked 'change me'"

.PHONY: up
up: ## Build and start the whole stack locally with Docker Compose
	docker compose up --build -d
	@echo "Logs: make logs"

.PHONY: logs
logs: ## Follow the logs of the local stack
	docker compose logs -f

.PHONY: down
down: ## Stop the local stack (keeps the data volumes)
	docker compose down

.PHONY: docker-build
docker-build: ## Build the docent (agent) and docent-mcp images
	docker build $(if $(HERMES_BASE_IMAGE),--build-arg HERMES_IMAGE=$(HERMES_BASE_IMAGE)) -t $(AGENT_IMAGE_REPOSITORY):$(IMAGE_TAG) .
	docker build -t $(MCP_IMAGE_REPOSITORY):$(IMAGE_TAG) docent-mcp

.PHONY: docker-push
docker-push: ## Push both images
	docker push $(AGENT_IMAGE_REPOSITORY):$(IMAGE_TAG)
	docker push $(MCP_IMAGE_REPOSITORY):$(IMAGE_TAG)
