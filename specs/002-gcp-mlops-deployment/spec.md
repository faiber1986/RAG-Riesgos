# Especificación de Feature: Despliegue MLOps de RiskRAG en GCP

**Feature Branch**: `002-gcp-mlops-deployment`

**Created**: 2026-12-10

**Status**: Approved for Implementation

**Input**: Despliegue productivo y reproducible en Google Cloud Platform (GCP) del sistema GraphRAG de riesgos financieros (`RiskRAG`) para la entrega integradora del curso **Estud-IA · Arquitectura en la nube · Nivel intermedio (DevOps)**, usando Terraform, Docker, Kubernetes (GKE), Helm, Prometheus + Grafana, Fluent Bit, SonarCloud/CI y GitHub Actions bajo un techo duro FinOps `<= $20 USD` (`$0` con Free Trial) y proveedor LLM `gemini`.

**Fuentes autoritativas**:
- Constitución del proyecto (`.specify/memory/constitution.md` v1.1.0).
- Rúbrica y evidencias de las Semanas 1–5 de `Estud-IA_cloud` (Ficha de servicio, Contenedor multi-stage sin secretos, CI/CD, Camino de red, Kubernetes + sondas + rollback, Telemetría Prometheus/Grafana/Fluent Bit, y Terraform modular con estado remoto y detección de *drift*).

---

## Ficha Operativa del Servicio (Evidencia Semana 1 · Estud-IA)

| Campo | Definición en RiskRAG |
|---|---|
| **Usuario objetivo** | Analistas de riesgos financieros (crédito, mercado, liquidez, ALM, operacional) y comité evaluador de arquitectura cloud. |
| **Oportunidad operativa** | Localmente, RiskRAG requiere levantar manualmente Docker Compose, un entorno Python 3.12 con PyTorch/FlagEmbedding (`bge-m3`), bases con ~1.1 GB de datos pre-ingeridos y claves locales, sin trazabilidad centralizada ni recuperación automática ante caídas. |
| **Servicio publicado** | WebApp + API REST (`webapp.query:app` en FastAPI) respaldada por Qdrant (10.584 vectores), Neo4j 2026.05 + GDS (~29.500 entidades, ~101.600 aristas, 53 comunidades Leiden) y síntesis generativa vía **Google Gemini** (`LLM_SYNTH_PROVIDER=gemini`). |
| **Alcance INCLUIDO** | Serving online del GraphRAG pre-ingerido, contenedor multi-stage CPU-only, CI/CD en GitHub Actions con OIDC, IaC modular en Terraform (`dev`/`prod`), GKE Standard Zonal Spot, sondas HTTP, métricas Prometheus/Grafana, logs estructurados con Fluent Bit → Cloud Logging, e hidratación de datos desde GCS. |
| **Alcance EXCLUIDO** | Re-ejecutar OCR con GPU (MinerU / olmOCR) dentro de GKE: la ingesta pesada permanece desacoplada como pipeline offline (Colab/local) cuyos snapshots inmutables alimentan el clúster online (patrón MLOps Offline-to-Online). |

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Contenedor reproducible y seguro sin ayuda externa (Priority: P1 · Semana 2)

Un evaluador o desarrollador construye y arranca la imagen Docker de `RiskRAG` en cualquier host Linux/Windows sin instalar Python ni arrastrar binarios CUDA ni secretos `.env` en las capas de la imagen.

**Why this priority**: Es la unidad atómica de despliegue tanto local como en GKE. Sin una imagen CPU-only limpia y sin secretos, el despliegue en Kubernetes excedería disco/RAM o expondría credenciales.

**Independent Test**: Construir la imagen `riskrag-webapp`, inspeccionar que corre con usuario no-root (`uid=10001`), verificar ausencia de `.env` en `docker history`, y validar `GET /healthz` (`200 OK`).

**Acceptance Scenarios**:
1. **Given** el código fuente en `main`, **When** se ejecuta `docker build -t riskrag-webapp:test .`, **Then** se construye una imagen multi-stage con PyTorch CPU-only, sin compiladores (`gcc`) en la etapa `runtime` y ejecutándose bajo usuario sin privilegios `app` (`10001`).
2. **Given** un contenedor iniciado con `GEMINI_API_KEY` inyectada por variable de entorno (sin archivo `.env`), **When** se consulta `GET /healthz`, **Then** responde `200 OK` con versión de build (`APP_VERSION`) sin exponer secretos en logs ni respuestas.

---

### User Story 2 — Validación continua y bloqueo de cambios defectuosos (Priority: P1 · Semanas 1 y 2)

Cada cambio propuesto por `push` o Pull Request pasa por un pipeline de integración continua en GitHub Actions que ejecuta pruebas unitarias, pruebas de arquitectura hexagonal (`test_architecture.py`), cobertura XML para SonarCloud y verificación de build del contenedor antes de permitir promoción al registro de GCP.

**Why this priority**: Separa integración continua de despliegue controlado; impide que una violación arquitectónica o regresión del agente llegue a GKE.

**Independent Test**: Provocar un fallo controlado en una rama/PR (o test), observar el bloqueo del workflow con log auditable, corregirlo y verificar promoción de imagen etiquetada por SHA inmutable (`sha-<commit>`).

**Acceptance Scenarios**:
1. **Given** un Pull Request hacia `main`, **When** se dispara el workflow `ci.yml`, **Then** ejecuta `pytest` con reporte `coverage.xml`, valida `test_architecture.py` y construye la imagen con caché de GitHub Actions (`type=gha`).
2. **Given** un test fallido o importación prohibida en `domain/`, **When** corre `ci.yml`, **Then** el job falla y bloquea el job de publicación/despliegue en Artifact Registry y GKE.

---

### User Story 3 — Orquestación en GKE con persistencia, sondas y rollback (Priority: P1 · Semanas 3 y 4)

El sistema corre en un clúster GKE Zonal con separación entre servicios con estado (`StatefulSet` con PersistentVolumeClaim para Qdrant y Neo4j + GDS, hidratados desde snapshots en GCS) y servicio web sin estado (`Deployment` de `riskrag-webapp`), gobernado por sondas `livenessProbe` (`/healthz`) y `readinessProbe` (`/readyz`), permitiendo reversión inmediata (`kubectl rollout undo` o `git revert`).

**Why this priority**: Resuelve el camino completo de una petición en la nube y garantiza continuidad operativa ante fallos de réplica o despliegues defectuosos.

**Independent Test**: Consultar la URL pública del balanceador/Ingress con una pregunta local y una cruzada del corpus, verificar respuesta fundada con Gemini + procedencia (documento y página), simular versión defectuosa y ejecutar rollback verificable.

**Acceptance Scenarios**:
1. **Given** los PVCs de Neo4j y Qdrant hidratados desde GCS, **When** el Pod `riskrag-webapp` alcanza estado `Ready`, **Then** `GET /readyz` responde `200 OK` confirmando conectividad real a Qdrant (colección `riskrag`) y Neo4j.
2. **Given** una dependencia caída (p. ej. Qdrant no disponible), **When** Kubernetes evalúa las sondas, **Then** `/readyz` devuelve `503` (retirando el pod del Service sin matarlo innecesariamente), mientras `/healthz` sigue devolviendo `200` si el proceso FastAPI está vivo.
3. **Given** un despliegue con imagen o configuración errónea, **When** se ejecuta `kubectl rollout undo deployment/riskrag-webapp -n riskrag` (o reversión por commit), **Then** el tráfico permanece en la revisión sana anterior sin pérdida de datos en los `StatefulSet`.

---

### User Story 4 — Observabilidad MLOps con Prometheus, Grafana y Fluent Bit (Priority: P1 · Semana 4)

El operador visualiza en Grafana las métricas recolectadas por Prometheus mediante modelo *pull* por anotaciones (`prometheus.io/scrape: "true"`) y audita en Google Cloud Logging (vía DaemonSet de Fluent Bit) tanto logs operativos como la traza JSON completa de decisiones del agente ReAct (`RiskAgent`).

**Why this priority**: En sistemas de IA/RAG un `HTTP 200` no basta: una respuesta con confianza degradada o latencia excesiva en recuperación vectorial/grafo solo es visible con telemetría MLOps específica.

**Independent Test**: Ejecutar 5 consultas contra `/api/query`, verificar el target `riskrag-webapp` en `UP` dentro de Prometheus, visualizar paneles con datos en Grafana y filtrar en logs los eventos JSON `event="riskrag_agent_trace"`.

**Acceptance Scenarios**:
1. **Given** Prometheus y Grafana instalados con Helm en el namespace `monitoring`, **When** Prometheus descubre los pods de `riskrag` por anotaciones `prometheus.io/*`, **Then** recolecta métricas HTTP RED (Rate, Errors, Duration) y métricas MLOps (`riskrag_queries_total`, `riskrag_query_latency_seconds`, `riskrag_agent_confidence`, `riskrag_agent_iterations`).
2. **Given** Fluent Bit corriendo como DaemonSet, **When** `RiskAgent` responde una consulta, **Then** el adaptador `Tracer` emite una línea JSON estructurada a `stdout` que Fluent Bit parsea y envía a Cloud Logging sin guardar claves ni duplicar el texto crudo de los fragmentos.

---

### User Story 5 — Infraestructura como Código con Terraform y Control FinOps `<= $20 USD` (Priority: P1 · Semana 5)

Toda la infraestructura GCP (VPC, subred IP-alias, Firewall/NAT, Artifact Registry, GCS de snapshots, OIDC para GitHub Actions y clúster GKE Zonal Spot) está descrita en un módulo Terraform reutilizable entre entornos (`envs/dev` y `envs/prod`), con estado remoto bloqueado en GCS, revisión de `terraform plan` en PR y destrucción limpia para no superar jamás los `$20 USD`.

**Why this priority**: Garantiza reproducibilidad de la nube desde cero, trabajo seguro en equipo sobre estado compartido y cumplimiento estricto de la restricción presupuestaria.

**Independent Test**: Ejecutar `terraform fmt -check`, `terraform validate` y `terraform plan` en ambos entornos (`dev` y `prod`), comprobar bloqueo de estado en GCS, verificar detección de *drift* ante un cambio manual de etiqueta y validar workflow de `terraform destroy`.

**Acceptance Scenarios**:
1. **Given** el módulo reutilizable en `infra/terraform/modules/riskrag_stack`, **When** se invoca desde `envs/dev` y `envs/prod`, **Then** genera planes aislados parametrizados sin duplicar código HCL.
2. **Given** un Pull Request que modifica `infra/terraform/**`, **When** corre GitHub Actions, **Then** publica el resultado de `terraform plan` sin aplicar cambios hasta su aprobación/merge o disparo autorizado.
3. **Given** finalizada una sesión de laboratorio o sustentación, **When** se ejecuta el workflow `infra-lifecycle.yml` con acción `destroy`, **Then** elimina el clúster GKE y el balanceador deteniendo el consumo por hora, conservando únicamente los buckets GCS de estado y snapshots (`<$0.10/mes`).

---

## Edge Cases & Operational Failure Modes

- **Arranque en frío (*Cold Start*) de `BAAI/bge-m3`**: El modelo pesa ~2.2 GB y su carga inicial en CPU tarda ~20–45 segundos. Para evitar que Kubernetes mate el contenedor durante la carga (error clásico de sondas visto en Sesión 7), se configura `startupProbe` con margen de hasta 180s separada de `livenessProbe`.
- **Preempción de nodo Spot VM en GKE**: GCP puede reclamar una VM Spot con aviso de 30s. Como los datos viven en `PersistentVolume` (`pd-balanced`) adjuntos a `StatefulSet` y `riskrag-webapp` no guarda estado crítico en memoria, GKE reprograma los Pods automáticamente en el nodo de reemplazo sin perder un solo vector ni nodo del grafo.
- **Caída o cuota agotada de Gemini API**: Si `GEMINI_API_KEY` falla o alcanza rate-limit, `HeuristicPolicy` mantiene viva la recuperación ReAct determinista y la UI entrega los fragmentos recuperados con procedencia exacta en lugar de devolver un `HTTP 500` (degradación elegante ya contemplada en el dominio).

---

## Requirements *(mandatory)*

### Requisitos Funcionales de Operación y MLOps (`FRO-*`)

- **FRO-1 (Proveedor Síntesis)**: El despliegue cloud utilizará `LLM_SYNTH_PROVIDER=gemini` autenticándose exclusivamente mediante `GEMINI_API_KEY` inyectada desde un `Secret` de Kubernetes hacia `domain.config.Settings`.
- **FRO-2 (Sondas diferenciales)**: `webapp/query.py` expondrá `GET /healthz` (proceso vivo + metadatos de versión `APP_VERSION`) y `GET /readyz` (verificación activa de alcance a Qdrant y Neo4j, devolviendo `200` o `503`).
- **FRO-3 (Exposición Prometheus)**: `webapp/query.py` expondrá `GET /metrics` en formato texto estándar de Prometheus (`text/plain; version=0.0.4`) sin romper la pureza hexagonal de `domain/`.
- **FRO-4 (Trazabilidad estructurada para Fluent Bit)**: El sistema contará con un `Tracer` compatible con contenedores que conserve el archivo JSONL opcional y emita eventos JSON de una línea por `stdout` (`event="riskrag_agent_trace"`) además de actualizar contadores e histogramas MLOps.
- **FRO-5 (Hidratación Offline-to-Online)**: Un `Job` o `initContainer` en Kubernetes restaurará los datos pre-ingeridos de Qdrant y Neo4j desde Google Cloud Storage si los volúmenes persistentes están vacíos.
- **FRO-6 (Terraform Modular Multi-Entorno)**: La infraestructura se estructurará con un módulo base reutilizado en al menos dos directorios de entorno (`envs/dev` y `envs/prod`) con backend remoto `gcs`.
- **FRO-7 (CI/CD Zero-Key)**: GitHub Actions se autenticará contra GCP mediante Workload Identity Federation (OIDC), sin almacenar llaves JSON de Service Account en el repositorio ni en secretos estáticos.

### Criterios de Éxito Medibles (`SMO-*`)

- **SMO-1 (Integridad Arquitectónica)**: `100%` de la suite `pytest` (incluyendo `test_architecture.py` y nuevos tests de `/healthz`, `/readyz`, `/metrics` y `Tracer`) pasa en CI en `< 3 minutos`.
- **SMO-2 (Higiene de Imagen)**: `0` secretos/archivos `.env` en capas Docker; ejecución bajo UID `10001`; reducción de tamaño de al menos `45%` frente a imagen con PyTorch CUDA por defecto.
- **SMO-3 (Telemetría Completa)**: Targets de aplicación en estado `UP` en Prometheus, dashboard importado en Grafana mostrando tráfico/latencia/confianza real, y trazas JSON consultables vía Fluent Bit → Cloud Logging.
- **SMO-4 (Presupuesto Duro FinOps)**: Gasto acumulado facturable `<= $20.00 USD` (`$0.00 USD` efectivos usando el crédito Free Trial de `$300` + GKE Free Tier Zonal).
