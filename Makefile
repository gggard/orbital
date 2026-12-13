VENV := .venv

$(VENV)/bin/python:
	uv venv $(VENV)

install: $(VENV)/bin/python
	uv pip install -p $(VENV)/bin/python -e '.[dev]'

run:
	$(VENV)/bin/uvicorn orbital.main:app --host 0.0.0.0 --port 8000

test:
	$(VENV)/bin/pytest -q --cov=orbital --cov-report=term-missing --cov-report=xml

lint:
	$(VENV)/bin/ruff check src tests

typecheck:
	$(VENV)/bin/mypy src

setup-minikube:
	bash deploy/minikube/setup.sh

setup-auth:
	bash deploy/auth/setup-auth.sh

# Console API types: snapshot the control plane's OpenAPI schema into the UI
# and regenerate the TypeScript types from it (see src/orbital/openapi.py)
api-types: $(VENV)/bin/python
	$(VENV)/bin/python -m orbital.openapi
	cd ui && npm run api-types

ui-install:
	cd ui && npm install

ui-dev:
	cd ui && npm run dev

ui:
	cd ui && npm run build && npm run start -- --port 3000

# Browser end-to-end tests of the built console (Playwright) against a local
# control plane with a simulated reconciler; needs `make install ui-install`
# and Chromium (`cd ui && npx playwright install chromium`). See
# docs/DEVELOPMENT.md, "Console end-to-end tests".
ui-e2e:
	cd ui && npm run build && npm run e2e

# documentation screenshots (docs/images): the console on the demo platform
docs-screenshots:
	cd ui && npm run build && npm run screenshots

# the landing page's demo film (docs/images/deploy-demo.*): needs ffmpeg
docs-film:
	cd ui && npm run build && npm run film

# the monitoring screenshots: needs helm, Prometheus and Grafana (docs/DEVELOPMENT.md)
PROMETHEUS ?= prometheus
GRAFANA_HOME ?= /usr/share/grafana
docs-screenshots-monitoring:
	$(VENV)/bin/python e2e/monitoring_demo.py --prometheus $(PROMETHEUS) \
		--grafana-home $(GRAFANA_HOME) --screenshots

# CLI (cli/): installed into the same venv as the control plane so the
# contract tests can run CLI commands against the real API in-process
cli-install: install
	uv pip install -p $(VENV)/bin/python -e './cli[dev]'

# Upgrade-test fixture: a backup of a real install of release VERSION, built
# from REF (default: the VERSION tag; HEAD when cutting a release). See
# tests/upgrade/make_fixture.py and docs/DEVELOPMENT.md "Releasing".
db-fixture: $(VENV)/bin/python
	@test -n "$(VERSION)" || (echo "usage: make db-fixture VERSION=vX.Y.Z [REF=HEAD]"; exit 2)
	$(VENV)/bin/python tests/upgrade/make_fixture.py $(VERSION) $(REF) --db $(or $(DB),sqlite)

cli-test:
	cd cli && ../$(VENV)/bin/pytest -q --cov=orbital_cli --cov-report=term-missing --cov-report=xml

cli-lint:
	cd cli && ../$(VENV)/bin/ruff check . ../e2e && ../$(VENV)/bin/ruff format --check . ../e2e

cli-typecheck:
	cd cli && ../$(VENV)/bin/mypy

# End-to-end tests (e2e/README.md). Local tier: the real CLI binary against a
# real control plane, Kubernetes simulated. Cluster tier: needs ORBITAL_E2E_URL.
e2e-local:
	$(VENV)/bin/pytest e2e/test_cli_local.py e2e/test_mcp_local.py -v -p no:cacheprovider

e2e-cluster:
	$(VENV)/bin/pytest e2e/test_cli_cluster.py -v -p no:cacheprovider

# API permission tables in docs/ADMIN.md, generated from the access policy
access-doc: $(VENV)/bin/python
	$(VENV)/bin/python -m orbital.access --write

# the agent skill's command reference, generated from the CLI (cli/tests/test_skill.py)
skill-doc: $(VENV)/bin/python
	$(VENV)/bin/python -m orbital_cli.skilldoc --write

docs-install: $(VENV)/bin/python
	uv pip install -p $(VENV)/bin/python -e '.[docs]'

docs-serve:
	$(VENV)/bin/mkdocs serve

docs-build:
	$(VENV)/bin/mkdocs build --strict

# Container images for cluster deployment (see docs/INSTALL.md)
IMAGE_PREFIX ?= localhost:45000/orbital
TAG ?= 0.6.0

images:
	docker build -t $(IMAGE_PREFIX)/control-plane:$(TAG) .
	docker build -t $(IMAGE_PREFIX)/console:$(TAG) ui
	docker build -t $(IMAGE_PREFIX)/cli:$(TAG) cli

push-images:
	docker push $(IMAGE_PREFIX)/control-plane:$(TAG)
	docker push $(IMAGE_PREFIX)/console:$(TAG)
	docker push $(IMAGE_PREFIX)/cli:$(TAG)

.PHONY: install run test lint typecheck access-doc skill-doc api-types db-fixture cli-install cli-test cli-lint cli-typecheck e2e-local e2e-cluster setup-minikube setup-auth ui-install ui-dev ui ui-e2e docs-screenshots docs-film docs-screenshots-monitoring docs-install docs-serve docs-build images push-images
