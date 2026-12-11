# Investigación Técnica (Phase 0): Despliegue MLOps en GCP (`002`)

**Feature**: `002-gcp-mlops-deployment` | **Date**: 2026-12-10

Este documento resuelve empíricamente las incógnitas de empaquetado, memoria, telemetría y costos antes de fijar la infraestructura en `plan.md` (regla de verificación tecnológica de la Constitución).

---

## R1. Imagen Docker Multi-Stage CPU-Only vs. PyTorch por defecto

- **Problema**: `FlagEmbedding>=1.2.10` declara dependencia sobre `torch`. Un `pip install -r requirements-local.txt` directo en Linux x86_64 descarga `torch` compilado con librerías NVIDIA CUDA/cuDNN (~2.6 GB de wheels comprimidos, >5.5 GB descomprimidos), inútiles en nodos GKE sin GPU (`e2-standard-4`).
- **Decisión**: Construir un `Dockerfile` en dos etapas (`build` y `runtime` sobre `python:3.12-slim-bookworm`, alineado con Python 3.12 de la Constitución y con la Variante B de `Estud-IA_cloud/semana-02/sesion-4`):
  1. En `build`, instalar primero `torch --index-url https://download.pytorch.org/whl/cpu` hacia `--prefix=/install` y luego el resto de dependencias de runtime (excluyendo `pytest`, que solo corre en CI).
  2. En `runtime`, copiar `/install` a `/usr/local`, crear usuario de sistema sin privilegios `app` (`UID 10001`), fijar `HF_HOME=/data/hf_cache` (montable como volumen para no re-descargar `BAAI/bge-m3` en reinicios) y exponer `:8000`.
- **Alternativas descartadas**:
  - *Hornear los 2.2 GB de `BAAI/bge-m3` dentro de la imagen Docker*: inflaría cada `docker push` en GitHub Actions a ~4 GB en cada cambio de 2 líneas de código Python. Usar un PVC / directorio de caché (`HF_HOME`) descarga el modelo una sola vez en el clúster y mantiene el push de CI rápido (<60s).

---

## R2. Proveedor Gemini para Síntesis y Razonamiento del Agente Online

- **Hallazgo en el código existente**: `domain/config.py` ya define `_GEMINI` con `env_key="GEMINI_API_KEY"`, protocolo compatible OpenAI (`https://generativelanguage.googleapis.com/v1beta/openai/`), `extra_body={"reasoning_effort": "none"}` y precios verificados.
- **Decisión operativa en K8s**:
  - Configurar en el `ConfigMap` de Kubernetes:
    - `LLM_PROVIDER=gemini`
    - `LLM_SYNTH_PROVIDER=gemini`
    - `LLM_SYNTH_MODEL=gemini-2.5-flash` (configurable sin recompilar imagen; `gemini-2.5-flash` ofrece excelente fidelidad de síntesis bilingüe ES/EN con citas de página y bajísimo costo cubierto por los créditos de Gemini del usuario).
  - Inyectar únicamente `GEMINI_API_KEY` y `NEO4J_PASSWORD` vía Kubernetes `Secret`.

---

## R3. Telemetría MLOps alineada con `Estud-IA_cloud` (Sesión 8) y Arquitectura Hexagonal

- **Restricción del curso**: En `semana-04/sesion-8`, Prometheus y Grafana se instalan en el namespace `monitoring` mediante los charts `prometheus-community/prometheus` y `grafana/grafana`, descubriendo pods automáticamente por anotaciones en `spec.template.metadata.annotations`:
  - `prometheus.io/scrape: "true"`
  - `prometheus.io/port: "8000"`
  - `prometheus.io/path: "/metrics"`
- **Restricción de la Constitución (`AD-1`)**: `domain/` no puede importar `prometheus_client` ni nada de infraestructura, y `agent/` solo se comunica con el exterior mediante el puerto `Tracer` (`record(run: dict) -> None`).
- **Decisión**:
  - Añadir `prometheus-client>=0.20.0` a `requirements-local.txt`.
  - Crear `rag_risk_pipeline/webapp/telemetry.py` (capa borde `webapp/`) que define:
    - Métricas HTTP RED (`riskrag_http_requests_total`, `riskrag_http_request_duration_seconds`).
    - Métricas MLOps alimentadas desde el registro de `Tracer` (`riskrag_queries_total{mode, risk_type, answerable, cross_risk}`, `riskrag_query_latency_seconds`, `riskrag_agent_iterations`, `riskrag_agent_confidence`, `riskrag_fragments_returned`).
    - `CompositeCloudTracer`: delega en `JsonlTracer` (preservando retrocompatibilidad con `.cache/agent_traces.jsonl`), registra las métricas Prometheus y emite una línea JSON estructurada `{"event": "riskrag_agent_trace", "severity": "INFO", ...}` por `stdout` para **Fluent Bit**.
  - Para **Qdrant**: Qdrant ya expone métricas nativas en formato Prometheus en `GET :6333/metrics` sin necesidad de sidecar; basta añadir las mismas anotaciones `prometheus.io/*` a su `StatefulSet` para cumplir el ejercicio de Sesión 8 de comparar métricas de **dos servicios distintos** en PromQL y Grafana (`riskrag-webapp` + `qdrant`)!

---

## R4. Logs con Fluent Bit hacia Google Cloud Logging

- **Comparativa**: Fluentd (Ruby) consume ~400–600 MB de RAM por nodo; **Fluent Bit** (C, proyecto hermano CNCF de la familia Fluent) consume **~35–50 MB de RAM**. En un nodo único de 16 GB donde conviven Neo4j GDS (3.5 GB) y PyTorch `bge-m3` (3.5 GB), ahorrar 500 MB es crítico.
- **Decisión**: Desplegar el Helm chart oficial `fluent/fluent-bit` en `monitoring` como `DaemonSet`, configurado con parser `docker`/`cri` + filtro `kubernetes` + plugin de salida `stackdriver` (Google Cloud Logging) o `stdout`/Loki, aprovechando los **50 GiB/mes gratuitos** de Cloud Logging.

---

## R5. Estrategia de Hidratación de Datos Pre-Ingeridos (Neo4j + Qdrant)

- **Volumen medido localmente**:
  - `neo4j_data/`: `545.70 MB` (13 libros, ~29.500 entidades, ~101.600 relaciones, 53 comunidades).
  - `qdrant_data/`: `534.68 MB` (10.584 vectores `1024-dim` con payload `risk_types`).
- **Decisión**: Comprimir ambos directorios en artefactos `.tar.gz` (~300–400 MB totales) subidos a `gs://<PROJECT_ID>-riskrag-seed/` mediante un script local `scripts/upload_seed_data.ps1` (con contenedores detenidos para consistencia en disco). En Kubernetes, un `initContainer` con `google/cloud-sdk:slim` descarga y descomprime el archivo en el PVC (`/data` en Neo4j, `/qdrant/storage` en Qdrant) **únicamente si el directorio destino está vacío** (idempotente).

---

## R6. FinOps GCP: Validación de Precios (`us-central1-a`)

- **Control Plane GKE Standard Zonal**: `$0.10/h` cubierto al 100% por el crédito mensual permanente GKE Free Tier (`$74.40/mes`) en la primera zona.
- **Worker Node**: `1 x e2-standard-4` (4 vCPU, 16 GB RAM) con `spot = true` (`~$0.0804/h`).
- **Estado Remoto Terraform**: Bucket GCS en `us-central1` con versionado y bloqueo nativo de `.tflock` (`$0.02/GB-mes` ≈ `$0.01/mes`).
- **Costo proyectado total para el curso**: `$0.00 USD` con los `$300` de Free Trial; `~$7–$10 USD` en caso de facturación directa por ~50 horas de operación con destrucción vía workflow al finalizar sesiones.
