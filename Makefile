# Rippleback make targets.
#
# Linux, macOS and CI use this file. Windows has no GNU make by default:
# run .\make.ps1 <target> instead, which runs exactly the same commands.
#
# PY points at the project virtual environment created by `make setup`.
PY ?= .venv/bin/python
PYTHON ?= python3.13
.PHONY: setup lint format types test verifier check e4x compose-config cp3 detect clean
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

# Checkpoint 3 on the real stack (see make.ps1 for what it runs). Needs Docker and verify/.venv.
cp3:
	RB_STACK_PROJECT=$${RB_STACK_PROJECT:-rb-r2b} RB_PG_PORT=$${RB_PG_PORT:-55415} \
	 RB_GATEWAY_PORT=$${RB_GATEWAY_PORT:-18580} RB_BANK_PORT=$${RB_BANK_PORT:-18581} \
	 RB_MAILPIT_SMTP_PORT=$${RB_MAILPIT_SMTP_PORT:-18582} RB_MAILPIT_API_PORT=$${RB_MAILPIT_API_PORT:-18583} \
	 RB_AGENT_SUBNET=$${RB_AGENT_SUBNET:-10.97.85.0/24} RB_SINKHOLE_IP=$${RB_SINKHOLE_IP:-10.97.85.53} \
	 RB_HOLD_WINDOWS='{"default_s":30,"windows_s":{"pay":40,"mail":40,"report":15}}' \
	 $(PY) -m harness.stack cp3 $(if $(RB_STACK_KEEP),--keep)

# Detection through the real gateway: F01, F05, F06, twenty seeds each (see make.ps1).
detect:
	RB_STACK_PROJECT=$${RB_STACK_PROJECT:-rb-r2b} RB_PG_PORT=$${RB_PG_PORT:-55415} \
	 RB_GATEWAY_PORT=$${RB_GATEWAY_PORT:-18580} RB_BANK_PORT=$${RB_BANK_PORT:-18581} \
	 RB_MAILPIT_SMTP_PORT=$${RB_MAILPIT_SMTP_PORT:-18582} RB_MAILPIT_API_PORT=$${RB_MAILPIT_API_PORT:-18583} \
	 RB_AGENT_SUBNET=$${RB_AGENT_SUBNET:-10.97.85.0/24} RB_SINKHOLE_IP=$${RB_SINKHOLE_IP:-10.97.85.53} \
	 RB_HOLD_WINDOWS='{"default_s":30,"windows_s":{"pay":40,"mail":40,"report":15}}' \
	 $(PY) -m harness.stack detect
