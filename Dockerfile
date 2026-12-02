# Runs as uid 65532, the uid the cluster runs the exporter under.
FROM python:3.15-slim

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY src/ /app/src/
ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PORT=8080

RUN addgroup --gid 65532 exporter \
    && adduser --uid 65532 --ingroup exporter --shell /usr/sbin/nologin --disabled-password exporter
USER 65532:exporter

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-q", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"]

ENTRYPOINT ["python", "-m", "smartlife_exporter"]
