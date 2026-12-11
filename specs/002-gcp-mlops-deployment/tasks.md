# Tasks: Despliegue MLOps de RiskRAG en GCP (`002-gcp-mlops-deployment`)

**Input**: Documentos de diseño en `/specs/002-gcp-mlops-deployment/` (`spec.md`, `plan.md`, `research.md`, `contracts/`).

---

## Phase 1: Aplicación Cloud-Ready, Gemini y Telemetría en Código (Etapa Local)

**Purpose**: Instrumentar sondas diferenciales, métricas Prometheus y logs JSON estructurados para Fluent Bit sin violar la arquitectura hexagonal (`AD-1`).

- [x] T101 Añadir `prometheus-client>=0.20.0` y `pytest-cov>=5.0.0` en `requirements-local.txt`
- [x] T102 Implementar `rag_risk_pipeline/webapp/telemetry.py` con contadores/histogramas RED + MLOps y `CompositeCloudTracer` (`JsonlTracer` + `stdout` JSON `riskrag_agent_trace` + métricas Prometheus)
- [x] T103 [P] Conectar `CompositeCloudTracer` en `rag_risk_pipeline/agent/trace.py` (`build_tracer`) de forma retrocompatible
- [x] T104 Añadir endpoints `GET /healthz` (`/health`), `GET /readyz` y `GET /metrics` + middleware HTTP RED en `rag_risk_pipeline/webapp/query.py`
- [x] T105 Crear suite `rag_risk_pipeline/tests/test_telemetry_and_health.py` validando sondas (`200`/`503`), exposición Prometheus, esquema de traza JSON en `stdout` y enrutado `LLM_SYNTH_PROVIDER=gemini`

---

## Phase 2: Contenedorización Reproducible y Calidad Estática (Evidencia Semana 2)

**Purpose**: Construir imagen Docker multi-stage CPU-only segura (sin `.env`, sin `gcc` en runtime, usuario `10001`) y configurar SonarCloud.

- [x] T106 [P] Crear `.dockerignore` excluyendo `.env*`, `Libros Riesgo/`, `*.pdf`, `neo4j_data/`, `qdrant_data/`, `artifacts/`, `.venv/` y cachés
- [x] T107 [P] Crear `Dockerfile` multi-stage (`python:3.12-slim-bookworm`, PyTorch CPU-only wheel index, usuario sin privilegios `app` UID `10001`, `HEALTHCHECK` contra `/healthz`)
- [x] T108 [P] Crear `sonar-project.properties` y `.env.example` documentando configuración con `GEMINI_API_KEY`

---

## Phase 3: Infraestructura como Código en GCP con Terraform Modular (Evidencia Semana 5)

**Purpose**: Describir toda la infraestructura cloud en un módulo reutilizable en dos entornos (`dev` y `prod`) con estado remoto bloqueado en GCS y OIDC para GitHub Actions.

- [x] T109 Crear módulo reutilizable `infra/terraform/modules/riskrag_gcp/` (`versions.tf`, `variables.tf`, `vpc.tf`, `registry_storage.tf`, `gke.tf`, `iam_oidc.tf`, `outputs.tf`) con GKE Zonal Spot `e2-standard-4` (`max_node_count = 1`)
- [x] T110 [P] Instanciar entorno `infra/terraform/envs/dev/` y entorno `infra/terraform/envs/prod/` con backend remoto `gcs`
- [x] T111 [P] Crear script `scripts/package_and_upload_seeds.ps1` para empaquetar `neo4j_data` y `qdrant_data` y subirlos al bucket GCS de semillas

---

## Phase 4: Manifiestos Kubernetes y Stack de Observabilidad Helm (Evidencia Semanas 3 y 4)

**Purpose**: Orquestar almacenes persistentes, servicio FastAPI con sondas/rollback, Prometheus + Grafana por anotaciones y Fluent Bit DaemonSet.

- [x] T112 [P] Crear manifiestos Kubernetes en `infra/k8s/` (`00-namespaces.yaml`, `01-configmap.yaml`, `02-secrets.example.yaml`, `03-qdrant-statefulset.yaml`, `04-neo4j-statefulset.yaml`, `05-webapp-deployment.yaml`)
- [x] T113 [P] Crear valores Helm en `infra/helm/` (`prometheus-values.yaml`, `grafana-values.yaml`, `fluent-bit-values.yaml`) y tablero `infra/helm/dashboards/riskrag-mlops-dashboard.json`

---

## Phase 5: Pipelines CI/CD y FinOps en GitHub Actions (Evidencia Semanas 2, 4 y 5)

**Purpose**: Automatizar validación continua, despliegue controlado por OIDC con smoke test + rollback automático, y ciclo de vida `plan`/`apply`/`destroy` de Terraform.

- [x] T114 [P] Crear `.github/workflows/ci.yml` (`pytest` + `coverage.xml` + `test_architecture.py` + SonarCloud opcional + build Docker con caché `type=gha`)
- [x] T115 [P] Crear `.github/workflows/cd-gke.yml` (push a Artifact Registry por SHA, despliegue en GKE, espera de rollout, smoke test contra `/readyz` y `/api/query`, y `rollout undo` automático en fallo)
- [x] T116 [P] Crear `.github/workflows/terraform.yml` (`terraform fmt/validate/plan` en PR + `apply`/`destroy` manual `workflow_dispatch` con protección FinOps)

---

## Phase 6: Despliegue en Vivo en Cuenta GCP y Recolección de Evidencias del Curso

**Purpose**: Ejecutar sobre la cuenta GCP recién creada por el usuario y recopilar capturas/salidas para la sustentación.

- [ ] T117 Bootstrap de proyecto GCP (APIs + bucket `tfstate` + subida de snapshots `neo4j`/`qdrant`)
- [ ] T118 Aplicar Terraform `envs/prod` y configurar secretos OIDC/K8s (`GEMINI_API_KEY`, `NEO4J_PASSWORD`)
- [ ] T119 Instalar charts Helm (`prometheus`, `grafana`, `fluent-bit`) y desplegar `riskrag` vía GitHub Actions
- [ ] T120 Ejecutar pruebas E2E en vivo (consulta local + consulta cruzada con Gemini, Targets `UP` en Prometheus, dashboard Grafana, logs JSON en Cloud Logging, prueba de `rollout undo` y `terraform destroy` post-demo)
