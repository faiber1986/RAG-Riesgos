# Contratos de Endpoints Operativos (`/healthz`, `/readyz`, `/metrics`)

**Feature**: `002-gcp-mlops-deployment` | **Módulo**: `rag_risk_pipeline/webapp/query.py` & `telemetry.py`

---

## 1. Liveness Probe — `GET /healthz` (alias compatible `GET /health`)

Verifica únicamente que el proceso ASGI (`uvicorn` + `FastAPI`) está vivo y el bucle de eventos responde. **Nunca** consulta bases de datos externas (evita cascadas de reinicios en Kubernetes cuando Neo4j o Qdrant están arrancando, lección clave de `Estud-IA_cloud/semana-04/sesion-7`).

- **Response `200 OK`** (`application/json`):
```json
{
  "status": "ok",
  "service": "riskrag-webapp",
  "version": "sha-8c607e3",
  "synth_provider": "gemini"
}
```

---

## 2. Readiness Probe — `GET /readyz`

Verifica que el pod está listo para recibir tráfico del `Service` de Kubernetes comprobando conectividad TCP/HTTP ligera hacia `QDRANT_URL` y `NEO4J_URI`.

- **Response `200 OK`** (cuando ambos stores responden):
```json
{
  "status": "ready",
  "checks": {
    "qdrant": "ok",
    "neo4j": "ok"
  }
}
```
- **Response `503 Service Unavailable`** (cuando algún store falla o sigue hidratándose):
```json
{
  "status": "not_ready",
  "checks": {
    "qdrant": "ok",
    "neo4j": "unreachable"
  }
}
```

---

## 3. Prometheus Scrape Endpoint — `GET /metrics`

Expone métricas en formato OpenMetrics / Prometheus (`text/plain; version=0.0.4; charset=utf-8`), descubierto automáticamente mediante las anotaciones del Pod:
- `prometheus.io/scrape: "true"`
- `prometheus.io/port: "8000"`
- `prometheus.io/path: "/metrics"`

### Métricas garantizadas

| Nombre de Métrica | Tipo | Etiquetas (`labels`) | Propósito Operativo / MLOps |
|---|---|---|---|
| `riskrag_http_requests_total` | `Counter` | `method`, `path`, `status` | Método RED: tasa de peticiones y tasa de errores HTTP. |
| `riskrag_http_request_duration_seconds` | `Histogram` | `method`, `path` | Método RED: latencia HTTP (`p50`, `p95`, `p99`). |
| `riskrag_queries_total` | `Counter` | `mode`, `risk_type`, `answerable`, `cross_risk` | Volumen funcional por tipo de riesgo, modo y tasa de "no encontrado". |
| `riskrag_query_latency_seconds` | `Histogram` | `mode` | Latencia end-to-end del pipeline RAG + síntesis Gemini. |
| `riskrag_agent_confidence` | `Histogram` | `answerable` | Distribución de confianza de evidencia del bucle ReAct (detecta degradación semántica). |
| `riskrag_agent_iterations` | `Histogram` | `decomposed` | Número de saltos/herramientas invocadas por `RiskAgent` por consulta. |
| `riskrag_fragments_returned` | `Histogram` | `mode` | Cantidad de fragmentos con procedencia entregados al usuario. |
