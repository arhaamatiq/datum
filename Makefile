.PHONY: help setup test test-py test-go db-up db-migrate console-build eval-build1 eval-build3 sw-status

PYTHON := .venv/bin/python
PYTEST := .venv/bin/pytest

help:
	@echo "Datum targets:"
	@echo "  make test          Run Python, Go, and Console build checks"
	@echo "  make db-up         Start PostgreSQL 17 and run advisory-locked migrations"
	@echo "  make eval-build1   Run Build 1 held-out CAD agent & Breakwater validator audit"
	@echo "  make eval-build3   Run Build 3 parallel CAD swarm scaling & coupling benchmark"
	@echo "  make sw-status     Check remote native SOLIDWORKS worker health over Tailscale/SSH"

test-py:
	PYTHONPATH=packages/datum-cad:packages/datum-agent:packages/datum-eval:packages/datum-swarm $(PYTEST) -q

test-go:
	cd services/exchange && go test ./...

console-build:
	cd apps/console && npm run build

test: test-py test-go console-build

db-up:
	docker compose up -d postgres
	cd apps/console && npm run db:migrate

eval-build1:
	PYTHONPATH=packages/datum-cad:packages/datum-agent:packages/datum-eval $(PYTHON) -m datum_eval.runner --split held_out

eval-build3:
	PYTHONPATH=packages/datum-cad:packages/datum-swarm $(PYTHON) -m datum_swarm.benchmark

sw-status:
	curl -sf -H "X-Datum-Token: $$SOLIDWORKS_WORKER_TOKEN" "$${SOLIDWORKS_WORKER_URL:-http://127.0.0.1:7700}/api/v1/status" | $(PYTHON) -m json.tool
