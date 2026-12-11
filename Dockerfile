# syntax=docker/dockerfile:1
# Imagen productiva Multi-Stage CPU-Only para RiskRAG (Feature 002 · Estud-IA Semana 2).
# - Etapa `build`: instala PyTorch CPU-only (ahorra ~2.5 GB de binarios CUDA) y compila wheels.
# - Etapa `runtime`: imagen limpia sin compiladores (gcc), sin `.env` y con usuario UID 10001.

FROM python:3.12-slim-bookworm AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /src

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-local.txt .

# 1) Instalar torch CPU-only explícitamente antes de FlagEmbedding para evitar arrastrar CUDA.
# 2) Instalar dependencias de la aplicación en /install para copiarlas limpias a runtime.
RUN pip install --no-cache-dir --prefix=/install \
        --index-url https://download.pytorch.org/whl/cpu \
        "torch>=2.2.0" \
    && grep -vE '^\s*(pytest|#)' requirements-local.txt > requirements-runtime.txt \
    && pip install --no-cache-dir --prefix=/install -r requirements-runtime.txt


FROM python:3.12-slim-bookworm AS runtime

ARG APP_VERSION=dev

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_VERSION=${APP_VERSION} \
    PYTHONPATH=/app/rag_risk_pipeline \
    HF_HOME=/data/hf_cache \
    CACHE_DB_PATH=/data/cache/graph_extract.db \
    AGENT_TRACE_PATH=/data/cache/agent_traces.jsonl \
    AGENT_TRACE_STDOUT=1 \
    LLM_PROVIDER=gemini \
    LLM_SYNTH_PROVIDER=gemini \
    LLM_SYNTH_MODEL=gemini-2.5-flash

COPY --from=build /install /usr/local

WORKDIR /app

# Copiamos únicamente el paquete de ejecución (sin secretos, sin PDFs, sin datos locales).
COPY rag_risk_pipeline/ ./rag_risk_pipeline/

# Usuario del sistema sin privilegios (Estud-IA Semana 2 + SonarCloud docker security).
RUN useradd --system --create-home --uid 10001 --shell /usr/sbin/nologin app \
    && mkdir -p /data/hf_cache /data/cache /app/.cache \
    && chown -R app:app /data /app/.cache

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]

CMD ["python", "-m", "uvicorn", "webapp.query:app", "--host", "0.0.0.0", "--port", "8000"]
