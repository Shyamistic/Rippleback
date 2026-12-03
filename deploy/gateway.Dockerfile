# The Rippleback gateway (W03). Build context: the repository root.
#
# Dependencies are installed from uv.lock, so the image runs the pinned resolution. The same image
# also runs the store tool server (python -m rippleback.store).
FROM python:3.13-slim

WORKDIR /srv
ENV PIP_DEFAULT_TIMEOUT=90 PIP_RETRIES=10
COPY pyproject.toml uv.lock README.md /srv/
RUN python -m pip install --no-cache-dir "uv>=0.5" \
    && uv export --frozen --no-emit-project --format requirements-txt --output-file /tmp/requirements.txt \
    && python -m pip install --no-cache-dir -r /tmp/requirements.txt \
    && python -m pip uninstall --yes uv \
    && rm /tmp/requirements.txt

COPY rippleback /srv/rippleback
COPY contracts /srv/contracts
# The repair service imports the B1 and B2 baselines (agent-only undo) for the same comparisons.
COPY baselines /srv/baselines
RUN python -m pip install --no-cache-dir --no-deps /srv

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv \
    RB_CONTRACTS_DIR=/srv/contracts \
    RB_AGENT_HOST=0.0.0.0 \
    RB_AGENT_PORT=8080

RUN useradd --system --uid 10001 --no-create-home rippleback \
    && mkdir -p /var/lib/rippleback && chown 10001 /var/lib/rippleback
USER 10001
EXPOSE 8080 8081
CMD ["python", "-m", "rippleback.gateway"]
