# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------- builder
FROM python:3.12-slim AS builder
RUN apt-get update \
 && apt-get install -y --no-install-recommends git nodejs ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY scripts ./scripts
COPY sources.yaml ./
COPY data/glossary_overrides.yaml data/golden_questions.yaml ./data/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable
# Crawl + index. The raw cache is a BuildKit cache mount so rebuilds are incremental.
# AEK_SYNC_STAMP busts the layer cache: pass a new value (CI passes the run id) to force a fresh crawl,
# otherwise Docker would reuse the previously baked index. AEK_STRICT=1 fails the build when the golden-question
# eval or the manifest sanity gate fails (CI uses it so a broken crawl is never published).
ARG AEK_SYNC_STAMP=local
ARG AEK_STRICT=0
RUN --mount=type=cache,target=/build/data/raw,id=aek-raw \
    echo "sync stamp: ${AEK_SYNC_STAMP}" \
 && /opt/venv/bin/ae-knowledge-mcp build --config sources.yaml --out /out/knowledge.db --cache /build/data/raw \
 && /opt/venv/bin/ae-knowledge-mcp stats --db /out/knowledge.db > /out/stats.json \
 && { /opt/venv/bin/ae-knowledge-mcp eval --db /out/knowledge.db --questions data/golden_questions.yaml \
      || [ "$AEK_STRICT" != "1" ]; } \
 && { /opt/venv/bin/python scripts/check_manifest.py /out/manifest.json || [ "$AEK_STRICT" != "1" ]; }

# ---------------------------------------------------------------- runtime
FROM python:3.12-slim AS runtime
RUN useradd -r -u 10001 -d /app aek && mkdir -p /app/data && chown -R aek /app
ENV AEK_DB_PATH=/app/data/knowledge.db \
    AEK_TRANSPORT=streamable-http \
    AEK_HOST=0.0.0.0 \
    AEK_PORT=8000 \
    AEK_LOG_LEVEL=INFO \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /out/knowledge.db /out/manifest.json /out/stats.json /app/data/
USER aek
WORKDIR /app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).status == 200 else 1)"
ENTRYPOINT ["ae-knowledge-mcp"]
CMD ["serve"]
