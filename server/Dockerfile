# Kartam gateway: one image for AWS (primary) and BharatGen's NeSA servers (failover).
# All settings come from KARTAM_* environment variables; Mancha keys come from the platform's
# secret store at run time. Nothing secret is ever copied into the image (.dockerignore).
#
#   docker build -t kartam-server server
#   docker run -p 8765:8765 --env-file server/.env kartam-server
#
# Behind a load balancer, set FORWARDED_ALLOW_IPS to its address range so client IPs in logs
# are real. Keep /metrics off the public listener (Prometheus scrapes it from inside).

FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first: this layer is reused until uv.lock changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY kartam_server ./kartam_server
RUN uv sync --frozen --no-dev

FROM python:3.13-slim
RUN useradd --create-home --uid 10001 kartam
WORKDIR /app
COPY --from=build --chown=kartam:kartam /app /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER kartam
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=2).status != 200)"]
CMD ["uvicorn", "kartam_server.app:app", "--host", "0.0.0.0", "--port", "8765", "--proxy-headers"]
