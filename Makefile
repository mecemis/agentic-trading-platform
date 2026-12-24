.PHONY: leak-scan setup test test-unit test-integration test-correctness lint format docker-up docker-down migrate migrate-new clean check-clock check-lookahead check-i18n ci seed setup-nats run-all stop-all init eval eval-gate diagrams

setup:
	uv sync --all-packages

test:
	uv run pytest --cov --cov-report=term-missing --cov-report=html

test-unit:
	uv run pytest -m unit

test-integration:
	uv run pytest -m integration

lint:
	uv run ruff check .
	uv run mypy .

format:
	uv run ruff format .
	uv run ruff check --fix .

docker-up:
	docker compose up -d nats postgres redis prometheus grafana loki

docker-down:
	docker compose down

migrate:
	cd infrastructure/alembic && uv run alembic upgrade head

migrate-new:
	@read -p "Migration message: " msg; \
	cd infrastructure/alembic && uv run alembic revision -m "$$msg"

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .mypy_cache -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name .ruff_cache -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name "*.egg-info" -exec rm -rf {} + 2>/dev/null || true
	rm -rf dist/ htmlcov/ .coverage

check-clock:
	@echo "Checking for banned direct clock usage in service code..."
	@# `tests/` dirs are excluded — test infrastructure is allowed to
	@# use the stdlib clock directly. The escape hatch
	@# (`# clock-ban-allow`) is used in leaf libs where `get_clock()`
	@# injection isn't viable (protocol-level dataclass default_factory,
	@# the clock implementation itself).
	@if grep -rn "datetime\.now\|datetime\.utcnow\|time\.time()" apps/ libs/ \
		--include="*.py" \
		--exclude-dir=__pycache__ \
		--exclude-dir=.venv \
		--exclude-dir=tests \
		| grep -v "clock-ban-allow"; then \
		echo "ERROR: Direct clock usage found. Use platform_config.clock instead."; \
		exit 1; \
	else \
		echo "OK: No banned clock usage found."; \
	fi

# i18n invariant: Turkish display text lives ONLY in the locale catalogs
# (apps/dashboard/src/locales/). Turkish characters anywhere else in
# dashboard source mean a hardcoded string bypassed the catalog. Test files
# are excluded — TR-behavior tests legitimately assert Turkish output.
# (Grep-based like check-clock because the dashboard ESLint gate is
# currently broken repo-wide.)
check-i18n:
	@echo "Checking dashboard for Turkish literals outside locale catalogs..."
	@if grep -rlE "[ğüşıöçĞÜŞİÖÇ]" apps/dashboard/src --include="*.ts" --include="*.tsx" \
		| grep -v "^apps/dashboard/src/locales/" \
		| grep -vE "\.test\.(ts|tsx)$$"; then \
		echo "ERROR: Turkish literals found outside apps/dashboard/src/locales/. Move them into the locale catalogs."; \
		exit 1; \
	else \
		echo "OK: No Turkish literals outside locale catalogs."; \
	fi

# Correctness invariants that MUST NEVER regress: schema-version
# compatibility, point-in-time feature contract, DLQ routing, etc.
# These run on every CI change and block merges on failure. Keep this
# target small and fast — it's meant to be a canary, not a full suite.
check-lookahead:
	@echo "Running correctness invariants (schema + PIT contract)..."
	uv run pytest tests/correctness/ -m unit -q

test-correctness: check-lookahead

ci: lint test check-lookahead check-i18n

# Pre-publish: gitleaks over the whole history (Docker, nothing leaves the
# machine), then .env values and private details. Both must report clean.
GITLEAKS_IMAGE ?= zricethezav/gitleaks:v8.21.2
leak-scan:
	docker run --rm -v "$(CURDIR)":/repo:ro $(GITLEAKS_IMAGE) git /repo --no-banner --redact
	uv run python scripts/leak_scan.py

# Advisor eval. CI tier: model-free retrieval gate on the pinned snapshot.
diagrams:
	uv run python scripts/diagrams.py

eval-gate:
	uv run rag-golden-check
	uv run rag-gate

# Local tier: every retrieval arm, needs Ollama with the embedding models.
eval: eval-gate
	uv run rag-ablation

seed:
	PYTHONPATH=apps/strategy-registry-svc/src uv run python -m strategy_registry_svc.seed

setup-nats:
	uv run python scripts/setup_nats.py

run-all:
	./scripts/run_services.sh

stop-all:
	./scripts/run_services.sh --stop

init: docker-up
	@echo "Waiting for PostgreSQL..."
	@until docker compose exec -T postgres pg_isready -U platform -d platform >/dev/null 2>&1; do sleep 1; done
	$(MAKE) migrate
	$(MAKE) setup-nats
	$(MAKE) seed
	@echo "Initialization complete! Run 'make run-all' to start services."
