FROM python:3.13-slim

WORKDIR /srv
COPY pyproject.toml /srv/pyproject.toml
COPY rippleback /srv/rippleback

RUN python -m pip install --no-cache-dir "rfc8785>=0.1.4"

ENV PYTHONPATH=/srv
ENV RB_BANK_HOST=0.0.0.0
ENV RB_BANK_PORT=8080
ENV RB_BANK_DB_PATH=/var/lib/rippleback/bank.sqlite

RUN mkdir -p /var/lib/rippleback

EXPOSE 8080
CMD ["python", "-u", "-m", "rippleback.effects.bank_service"]
