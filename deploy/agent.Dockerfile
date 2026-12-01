# The scripted agents (agents/). Build context: the repository root.
#
# The dependency layers are the same instructions as deploy/gateway.Dockerfile, so Docker reuses
# them. The image holds the agent code, the MCP client and the LLM proxy client, and nothing of the
# gateway, the store or the harness. It runs as an unprivileged user and holds no credential.
FROM python:3.13-slim
WORKDIR /srv
ENV PIP_DEFAULT_TIMEOUT=90 PIP_RETRIES=10
COPY pyproject.toml uv.lock README.md /srv/
RUN python -m pip install --no-cache-dir "uv>=0.5" \
    && uv export --frozen --no-emit-project --format requirements-txt --output-file /tmp/requirements.txt \
    && python -m pip install --no-cache-dir -r /tmp/requirements.txt \
    && python -m pip uninstall --yes uv \
    && rm /tmp/requirements.txt
COPY agents /srv/agents
# The model-mode agents import the LLM proxy's client and its types; nothing else of rippleback.
COPY rippleback/__init__.py /srv/rippleback/__init__.py
COPY rippleback/llmproxy /srv/rippleback/llmproxy
ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv
RUN useradd --system --uid 10001 --no-create-home rippleback
USER 10001
CMD ["python", "-m", "agents.worker", "serve"]
