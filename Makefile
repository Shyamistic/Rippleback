# Rippleback make targets.
#
# Linux, macOS and CI use this file. Windows has no GNU make by default:
# run .\make.ps1 <target> instead, which runs exactly the same commands.
#
# PY points at the project virtual environment created by `make setup`.
PY ?= .venv/bin/python
PYTHON ?= python3.13
.PHONY: setup lint format types test verifier check e4x compose-config clean
setup:
	$(PYTHON) -m venv .venv
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -e ".[dev]"
	$(PYTHON) -m venv verify/.venv
	verify/.venv/bin/python -m pip install -e "verify[dev]"
lint:
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .
types:
	$(PY) -m mypy --strict rippleback
test:
	$(PY) -m pytest
# rb-verify has its own project and environment; CI's verifier job runs these four steps.
verifier:
	cd verify && .venv/bin/python -m ruff check .
	cd verify && .venv/bin/python -m ruff format --check .
	cd verify && .venv/bin/python -m mypy --strict rb_verify
	cd verify && .venv/bin/python -m pytest
check: lint types test verifier
	$(PY) paper/e4x/checker.py --strict
e4x:
	$(PY) paper/e4x/checker.py --full --strict --write
compose-config:
	docker compose -f deploy/compose.yaml config --quiet
format:
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .
clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache
