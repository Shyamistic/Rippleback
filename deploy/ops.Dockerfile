# The public ops MCP endpoint (W29). Build from the repository root:
#   docker build -f deploy/ops.Dockerfile -t rb-ops:local .
#
# The image carries the ops server, the W05 agents and the G1 generator for the demo slice. It
# carries no fault payloads (harness/faults is not copied) and no credentials.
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
COPY harness/__init__.py /srv/harness/__init__.py
COPY harness/generators /srv/harness/generators

RUN adduser --system --uid 10001 --no-create-home rippleback
USER rippleback

ENV RB_OPS_HOST=0.0.0.0 \
    RB_OPS_PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=6 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('RB_OPS_PORT', '8000') + '/healthz', timeout=2)"
ENTRYPOINT ["python", "-m", "rippleback.ops"]
