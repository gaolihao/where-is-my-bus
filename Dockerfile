FROM python:3.13-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app

# The libraries change less often than the code, so they get their own layer.
COPY pyproject.toml README.md ./
RUN mkdir bus && touch bus/__init__.py \
    && pip install --no-cache-dir . && pip uninstall -y where-is-my-bus

COPY bus ./bus
COPY web ./web

RUN useradd --no-create-home rider && mkdir data && chown rider data
USER rider
VOLUME /app/data

# Sorting the schedule needs room, and /tmp is in memory.
ENV HOST=0.0.0.0 PORT=8300 TMPDIR=/app/data SQLITE_TMPDIR=/app/data
EXPOSE 8300
# The first start downloads the schedule and arranges it, which takes a few minutes.
HEALTHCHECK --interval=15s --timeout=5s --start-period=15m \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8300/healthz')"]
CMD ["sh", "-c", "python -m bus.update --missing && exec python -m bus.app"]
