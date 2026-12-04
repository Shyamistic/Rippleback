# The operator console and its API (R6). Build from the repository root:
#   docker build -f deploy/console.Dockerfile -t rb-console:local .
#
# Stage one builds the Vite console; stage two is the Python service of rippleback.console_api, which
# serves the built console and the console API on one port. The image holds no credential: the
# gateway's control token (backend `gateway`) is passed at run time and never leaves the service.
# It carries the simulation's packages (agents, baselines, harness, contracts) and the independent
# verifier, as the ops image does. It is for the team's own demo: compose.console.yaml publishes it
# on loopback only, and nothing in deploy/prod refers to it.
FROM node:22-alpine AS console
WORKDIR /console
COPY console/package.json console/package-lock.json ./
RUN npm ci
COPY console/ ./
RUN npm run build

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
COPY verify /srv/verify
RUN python -m pip install --no-cache-dir /srv/verify
COPY --from=console /console/dist /srv/console-dist

RUN adduser --system --uid 10001 --no-create-home rippleback
USER rippleback

ENV RB_CONSOLE_HOST=0.0.0.0 \
    RB_CONSOLE_PORT=8100 \
    RB_CONSOLE_ALLOW_ALL_INTERFACES=1 \
    RB_CONSOLE_STATIC_DIR=/srv/console-dist
EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=6 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('RB_CONSOLE_PORT', '8100') + '/health', timeout=2)"
ENTRYPOINT ["python", "-m", "rippleback.console_api"]
