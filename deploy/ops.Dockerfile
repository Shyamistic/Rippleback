# The public ops MCP endpoint (W29). Build from the repository root:
#   docker build -f deploy/ops.Dockerfile -t rb-ops:local .
#
# The image carries the ops server and every first-party package it imports, copied whole:
# `rippleback`, `agents` (the W05 runtime the demo slice drives) and `harness` (G1 and the dev
# fault families; `agents.runtime` imports `harness`, whose package init imports its scorer and
# checks). `contracts/` is copied because `harness.manifest` reads its schema from the source tree.
# tests/ops/test_ops_image.py fails when the ops code imports a package this file does not copy.
# Held-out fault families live in a separate private repository and are never in this image, and
# the image holds no credentials.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/srv

WORKDIR /srv
COPY pyproject.toml README.md /srv/
COPY rippleback /srv/rippleback
RUN python -m pip install --no-cache-dir /srv
COPY agents /srv/agents
COPY baselines /srv/baselines
COPY harness /srv/harness
COPY contracts /srv/contracts
# The independent verifier (R5a). It is installed as its own distribution and never imports
# rippleback; verify_receipt runs it as a child process on the exported bundle.
COPY verify /srv/verify
RUN python -m pip install --no-cache-dir /srv/verify

RUN adduser --system --uid 10001 --no-create-home rippleback
USER rippleback

ENV RB_OPS_HOST=0.0.0.0 \
    RB_OPS_PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=6 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('RB_OPS_PORT', '8000') + '/healthz', timeout=2)"
ENTRYPOINT ["python", "-m", "rippleback.ops"]
