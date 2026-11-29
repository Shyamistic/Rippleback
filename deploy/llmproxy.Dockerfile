# The LLM proxy and its fake provider (W18). Build context: the repository root.
#
# The same pinned dependencies as the gateway image. It also runs the fake provider
# (python -m rippleback.llmproxy.fake_server) for rehearsals with no AWS account.
# /var/lib/llmproxy is the response cache; the proxy runs read-only apart from it.
FROM python:3.13-slim
WORKDIR /srv
COPY pyproject.toml uv.lock README.md /srv/
RUN python -m pip install --no-cache-dir "uv>=0.5" \
    && uv export --frozen --no-emit-project --format requirements-txt --output-file /tmp/requirements.txt \
    && python -m pip install --no-cache-dir -r /tmp/requirements.txt \
    && python -m pip uninstall --yes uv \
    && rm /tmp/requirements.txt
COPY rippleback /srv/rippleback
COPY contracts /srv/contracts
RUN python -m pip install --no-cache-dir --no-deps /srv
ENV PYTHONUNBUFFERED=1 \
    RB_LLMPROXY_CACHE_DIR=/var/lib/llmproxy
RUN useradd --system --uid 10001 --no-create-home rippleback \
    && mkdir -p /var/lib/llmproxy \
    && chown 10001 /var/lib/llmproxy
USER 10001
EXPOSE 8080
CMD ["python", "-m", "rippleback.llmproxy"]
