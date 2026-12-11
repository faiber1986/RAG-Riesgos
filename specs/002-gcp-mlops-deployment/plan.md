# Plan de Implementación: Despliegue MLOps de RiskRAG en GCP

**Branch**: `002-gcp-mlops-deployment` | **Date**: 2026-12-10 | **Spec**: [spec.md](./spec.md)

**Input**: Especificación de feature `specs/002-gcp-mlops-deployment/spec.md` e investigación `research.md`.

---

## Summary

Se empaqueta y despliega el sistema **RiskRAG** en **Google Cloud Platform (GKE Standard Zonal)** cumpliendo todas las evidencias técnicas del curso *Estud-IA · Arquitectura en la nube (DevOps)* y preservando intactos los invariantes hexagonales de la Constitución v1.1.0. El despliegue desacopla la ingesta pesada offline de la inferencia online hidratando los almacenes con estado (`Neo4j 2026.05 + GDS` y `Qdrant`) desde snapshots en Cloud Storage, sirve consultas con `BAAI/bge-m3` en CPU + síntesis con **Google Gemini**, instrumenta telemetría completa (**Prometheus + Grafana + Fluent Bit**), automatiza calidad y entrega con **GitHub Actions + SonarCloud + OIDC**, y gobierna toda la nube mediante **Terraform modular multi-entorno (`dev`/`prod`)** con gasto `< $20 USD` (`$0` en Free Trial).

---

## Technical Context

**Language/Version**: Python 3.12 (imagen base `python:3.12-slim-bookworm`), HCL (Terraform `>= 1.6`), YAML (Kubernetes `1.30+` / Helm `3.x` / GitHub Actions).

**Primary Dependencies**: `fastapi`, `uvicorn`, `FlagEmbedding` (`bge-m3` sobre `torch` CPU-only), `qdrant-client`, `neo4j`, `openai` (protocolo compatible con **Gemini API**), `langgraph` (confinado a `agent/`), `prometheus-client` (confinado a `webapp/`).

**Storage**:
- `StatefulSet` Neo4j `2026.05-community` + plugin `graph-data-science` con PVC `10Gi` (`standard-rwo` / `pd-balanced`).
- `StatefulSet` Qdrant con PVC `8Gi` (`standard-rwo`).
- PVC `5Gi` para caché de pesos HuggingFace (`BAAI/bge-m3`) y SQLite de caché de síntesis.
- Google Cloud Storage: 1 bucket para `terraform.tfstate` (con versionado y lock nativo) y 1 bucket para snapshots de hidratación (`neo4j_seed.tar.gz`, `qdrant_seed.tar.gz`).

**Testing**: `pytest` + `pytest-cov` (`coverage.xml` para SonarCloud), `test_architecture.py` (AST hexagonal), `terraform fmt -check` + `terraform validate`, smoke tests HTTP contra `/healthz`, `/readyz`, `/metrics` y `/api/query`.

**Target Platform**: Google Kubernetes Engine (GKE) Standard Zonal (`us-central1-a`), 1 nodo `e2-standard-4` (4 vCPU, 16 GB RAM, Spot VM). Equivalencia local declarada: Docker Compose / Minikube.

**Project Type**: Plataforma MLOps web + grafo + base vectorial + stack de observabilidad.

**Performance & Operational Goals**:
- `startupProbe` absorbe carga inicial de `bge-m3` (<180s); consultas subsecuentes responden con trazabilidad completa.
- Rollout sin caída (`maxSurge: 1, maxUnavailable: 0`) y reversión en `< 60s` vía `kubectl rollout undo` o `git revert`.

**Constraints**:
- Techo financiero estricto `<= $20 USD` (`$0` con Free Trial de `$300`).
- Prohibido copiar `.env` o llaves JSON de GCP en imágenes o git.
- `domain/` libre de SDKs cloud o de telemetría (`AD-1`).

**Scale/Scope**: Corpus completo en producción (13 libros, 10.584 fragmentos, ~29.500 entidades, ~101.600 aristas, 53 comunidades).

---

## Constitution Check

*GATE: Verificado contra `.specify/memory/constitution.md` v1.1.0.*

| Principio / Restricción | Compuerta en `002` | Cómo lo satisface este plan | Verificación |
|---|---|---|---|
| **I — Aislamiento en un punto** | `RiskFilter` intacto | No se modifica `domain/risk_filter.py` ni `retrieval/`; el contenedor ejecuta el mismo núcleo validado. | `pytest tests/test_retrieval.py tests/test_agent.py` en CI. |
| **II — Procedencia obligatoria** | Grafo con `chunk_id` + `doc_id` | Los snapshots en GCS provienen del grafo local ya verificado; Neo4j corre con `MERGE` idempotente. | Smoke test `/api/query` verifica `document_title` y `pages`. |
| **III — Taxonomía cerrada** | Ontología fija | `domain/ontology.py` y `seeds/` viajan inmutables en la imagen Docker. | `pytest tests/test_pipeline.py` en CI. |
| **IV — Ningún default silencioso** | Fallo ruidoso ante falta de datos/claves | `/readyz` devuelve `503` explícito si Qdrant o Neo4j no están listos; `Settings` enmascara secretos. | Test unitario de `/readyz` degradado y sano. |
| **V + Enmienda 1.1.0 — FinOps y Bordes** | `< $20 USD`, `domain/` puro, sin `.env` en imagen | Telemetría en `webapp/telemetry.py`; GKE Zonal Spot `max_node_count=1`; snapshots offline; workflow `destroy`. | `test_architecture.py` + presupuesto GCP + `.dockerignore`. |

**Resultado del gate: PASA.** Cero violaciones.

---

## Camino de una Petición en la Red (Evidencia Semana 3 · Estud-IA)

```text
Internet (Analista / Evaluador HTTP :80)
  │
  ▼
[GCP External Network Load Balancer] (IP pública asignada al Service LoadBalancer `riskrag-webapp`)
  │  Regla de firewall gestionada por GKE hacia puerto de nodo / pod
  ▼
[VPC `riskrag-vpc` · Subred `us-central1` (10.10.0.0/20) + Rangos secundarios Pods/Services]
  │
  ▼
[Namespace `riskrag` · Pod `riskrag-webapp` (:8000)]
  ├──► Sondas Kubelet: GET /healthz (liveness) · GET /readyz (readiness)
  ├──► Scraper Prometheus (`namespace: monitoring`): pull GET /metrics cada 30s
  ├──► DNS interno K8s: `http://qdrant.riskrag.svc.cluster.local:6333` (búsqueda vectorial `bge-m3`)
  ├──► DNS interno K8s: `bolt://neo4j.riskrag.svc.cluster.local:7687` (recorrido causal GDS/Cypher)
  ├──► Salida HTTPS (:443 via Cloud NAT / Egress): `generativelanguage.googleapis.com` (Gemini síntesis)
  └──► `stdout` JSON (`event="riskrag_agent_trace"`) ──► DaemonSet `fluent-bit` ──► Google Cloud Logging
```

**Estrategia de cambio, criterio de parada y reversión**:
- **Estrategia**: `RollingUpdate` (`maxSurge: 1`, `maxUnavailable: 0`). El pod nuevo carga `bge-m3` y solo recibe tráfico cuando `readinessProbe` (`GET /readyz`) devuelve `200 OK`.
- **Criterio de parada**: Si la nueva revisión no alcanza `Ready` en `180s` o el smoke test post-deploy falla, Kubernetes detiene el reemplazo y conserva activa la réplica anterior; el workflow de CD marca fallo.
- **Reversión**:
  - *Inmediata (operación)*: `kubectl rollout undo deployment/riskrag-webapp -n riskrag`.
  - *Declarativa (GitOps / IaC)*: `git revert <sha>` sobre el cambio de manifiesto/código, disparando reconciliación automática desde `main`.
  - *Lo que no vuelve en una reversión*: Secretos rotados fuera de Git y estado persistido en PVCs (`Neo4j` / `Qdrant`) o estado de Terraform con datos.

---

## Project Structure

### Documentation (this feature)

```text
specs/002-gcp-mlops-deployment/
├── spec.md                         # Especificación funcional, ficha Semana 1 y SMO-*
├── research.md                     # Investigación empírica Docker CPU, Gemini, Helm, FinOps
├── plan.md                         # Este documento (arquitectura, red, estructura, contratos)
├── quickstart.md                   # Guía reproducible paso a paso (local + GCP + limpieza)
├── contracts/
│   ├── operational-endpoints.md    # Contratos HTTP de /healthz, /readyz y /metrics
│   └── agent-trace-log.schema.json # JSON Schema del log estructurado para Fluent Bit
└── tasks.md                        # Lista ejecutable de tareas T101..T122
```

### Infrastructure & Application Additions (repository root)

```text
.
├── Dockerfile                              # Multi-stage python:3.12-slim-bookworm + torch CPU + UID 10001
├── .dockerignore                           # Impide entrada de .env, PDFs, neo4j_data/, qdrant_data/, .venv/
├── sonar-project.properties                # Configuración SAST / cobertura alineada con Estud-IA_cloud
├── rag_risk_pipeline/
│   ├── webapp/
│   │   ├── telemetry.py                    # Métricas Prometheus RED/MLOps + CompositeCloudTracer (stdout JSON)
│   │   └── query.py                        # Rutas /healthz, /readyz, /metrics + middleware de latencia
│   └── tests/
│       └── test_telemetry_and_health.py    # Tests unitarios de sondas, /metrics y trazas stdout
├── scripts/
│   └── package_and_upload_seeds.ps1        # Empaqueta neo4j_data y qdrant_data hacia GCS
├── infra/
│   ├── terraform/
│   │   ├── modules/
│   │   │   └── riskrag_gcp/                # Módulo reutilizable (VPC, GKE Zonal Spot, AR, GCS, OIDC)
│   │   └── envs/
│   │       ├── dev/                        # Entorno dev (plan/validación parametrizada — Sesión 10)
│   │       └── prod/                       # Entorno prod (despliegue real del curso en us-central1-a)
│   ├── k8s/
│   │   ├── 00-namespaces.yaml              # Namespaces `riskrag` y `monitoring`
│   │   ├── 01-configmap.yaml               # Config no sensible (NEO4J_URI, QDRANT_URL, LLM_SYNTH_PROVIDER=gemini)
│   │   ├── 02-secrets.example.yaml         # Plantilla sin valores reales (documenta GEMINI_API_KEY, NEO4J_PASSWORD)
│   │   ├── 03-qdrant-statefulset.yaml      # StatefulSet + PVC + initContainer GCS + scrape :6333/metrics
│   │   ├── 04-neo4j-statefulset.yaml       # StatefulSet Neo4j 2026.05 + GDS + PVC + initContainer GCS
│   │   └── 05-webapp-deployment.yaml       # Deployment + Service LoadBalancer + sondas + scrape :8000/metrics
│   └── helm/
│       ├── prometheus-values.yaml          # Basado en Sesión 8 (scrape por anotaciones, ligero en RAM)
│       ├── grafana-values.yaml             # Datasource Prometheus preconfigurado
│       ├── fluent-bit-values.yaml          # DaemonSet JSON parser → Google Cloud Logging
│       └── dashboards/
│           └── riskrag-mlops-dashboard.json # Tablero Grafana: RED HTTP + Confianza/Saltos Agente + Qdrant
└── .github/
    └── workflows/
        ├── ci.yml                          # Pytest + coverage.xml + test_architecture + Sonar + Docker build GHA cache
        ├── cd-gke.yml                      # OIDC GCP → Push Artifact Registry → Deploy GKE → Smoke Test + Rollback
        └── terraform.yml                   # `plan` en PR + `apply` / `destroy` manual (workflow_dispatch FinOps)
```
