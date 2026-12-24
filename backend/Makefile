.PHONY: install run test lint fmt

install:   ## Install dependencies (uv)
	uv sync

run:       ## Run the app locally with reload
	uv run wandergenie

test:      ## Run unit + integration tests
	uv run pytest -q

lint:      ## Lint and check formatting
	uv run ruff check . && uv run ruff format --check .

fmt:       ## Auto-fix lint and format
	uv run ruff check --fix . && uv run ruff format .
