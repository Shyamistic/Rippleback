# The head-hash witness (W23). Build context: the repository root.
#
# The image holds only rippleback/witness and three libraries. It carries no gateway code, no
# contracts and no agent code, and it runs as its own user with its own volume for the key.
FROM python:3.13-slim
ENV PIP_DEFAULT_TIMEOUT=90 PIP_RETRIES=10 PYTHONUNBUFFERED=1
RUN python -m pip install --no-cache-dir "cryptography>=43" "rfc8785>=0.1.4" "psycopg[binary]>=3.2"
WORKDIR /srv
COPY rippleback/__init__.py /srv/rippleback/__init__.py
COPY rippleback/witness /srv/rippleback/witness
RUN useradd --system --uid 10002 --no-create-home witness \
    && mkdir -p /var/lib/witness && chown 10002 /var/lib/witness
USER 10002
VOLUME /var/lib/witness
EXPOSE 8090
CMD ["python", "-m", "rippleback.witness"]
