# The sealed-prompt consumer and the repair redo workers (harness/stack/intake.py), as a container
# for the production host. It is not an agent: it takes sealed prompts from the gateway's intake,
# runs the agents' steps as the agent identities (tokens minted inside the gateway container), and
# serves the redo tasks a repair queues, by `docker exec` into the agent containers. For that it
# mounts the Docker socket, which is root on the host, so it runs only the code of this image, has no
# published port and no credential of its own, and is on agent_net only. Build context: the repo root.
FROM docker:27-cli AS cli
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
COPY rippleback/__init__.py /srv/rippleback/__init__.py
COPY rippleback/llmproxy /srv/rippleback/llmproxy
RUN mkdir -p /srv/harness/stack && touch /srv/harness/__init__.py
COPY harness/stack/__init__.py /srv/harness/stack/__init__.py
COPY harness/stack/intake.py /srv/harness/stack/intake.py
COPY --from=cli /usr/local/bin/docker /usr/local/bin/docker
ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv
CMD ["python", "-m", "harness.stack.intake", "--prefix", "rb-prod", "--gateway-url", "http://gateway:8080"]