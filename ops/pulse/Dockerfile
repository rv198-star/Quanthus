FROM python:3.10-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 10001 pulse
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY config/pipelines/pulse.v1.json ./config/pipelines/pulse.v1.json

RUN python -m pip install --no-cache-dir --no-build-isolation . \
    && mkdir -p /srv/quanthus/work /srv/quanthus/run/pulse /srv/quanthus/logs/pulse /srv/quanthus/receipts/pulse \
    && chown -R pulse:pulse /srv/quanthus

USER pulse
EXPOSE 8091

CMD ["pulse-cli", "serve", "--config", "/srv/quanthus/config/pipelines/pulse.v1.json", "--secrets", "/run/secrets/vendor-keys.json", "--work-root", "/srv/quanthus/work", "--run-root", "/srv/quanthus/run/pulse", "--log-root", "/srv/quanthus/logs/pulse", "--receipt-root", "/srv/quanthus/receipts/pulse", "--host", "0.0.0.0", "--port", "8091"]
