# Plan de implementación: GraphRAG de Riesgos Financieros

**Branch**: `001-graphrag-riesgos-financieros` | **Date**: 2026-07-11 | **Spec**: [spec.md](./spec.md)

**Fuente autoritativa del diseño**: `docs/architecture.md` (spine con 16 decisiones AD-1…AD-16). Este plan destila ese spine conservando las referencias `AD-*`. No re-decide arquitectura.

## Summary

Se añade una capa de grafo de conocimiento sobre el pipeline `rag_risk_pipeline` existente. Enfoque técnico: **pipeline de etapas puras sobre artefactos inmutables** para la ingesta (cada etapa `(entrada)→(salida)` validada contra JSON Schema en ambos bordes) y **puertos y adaptadores** para la recuperación (el dominio no importa infraestructura). La extracción de entidades y relaciones la hace Claude en modo Batch, enrutada por intensidad matemática, restringida por una ontología cerrada. El aislamiento por tipo de riesgo se aplica en un único punto (`RiskFilter`) que atraviesa vector store y grafo. Ver `docs/architecture.md` para el detalle de cada AD.

## Technical Context

**Language/Version**: Python 3.12 (el 3.14 global no tiene wheels de `torch`/`FlagEmbedding`; venv en 3.12 vía `uv`).

**Primary Dependencies**: `anthropic` 0.116 (Batch API), `neo4j` 6.2 (driver), `qdrant-client` 1.18, `FlagEmbedding` (bge-m3, CPU), `sympy`+`antlr4-python3-runtime` (LaTeX), `jsonschema`, `pyyaml`. Solo en `eval/`: `ragas`+`langchain-anthropic`. Solo en Colab: `mineru`+`olmocr` (CUDA).

**Storage**: Neo4j 2026.05 Community + GDS 2026.05.0 (grafo, Docker); Qdrant (vector store, Docker); SQLite (caché direccionada por contenido); artefactos JSON por documento en `artifacts/{doc_id}/`.

**Testing**: `pytest`. Tests sin GPU ni API: conformidad de schema, idempotencia de upsert, estabilidad de clave de caché, aislamiento (aserción, no inspección), proyección de coste sobre fixture.

**Target Platform**: local en CPU (Windows 11, 15,4 GB RAM), salvo la conversión PDF→Markdown que corre en Colab (T4). Docker para Neo4j+Qdrant.

**Project Type**: librería + pipeline de datos + webapp mínima (monousuario, sin auth).

**Performance Goals**: no es un objetivo de latencia. La restricción real es de **coste** (techo blando ~$25, duro $60) y de **corrección** (SM-1..SM-8). La compuerta tras el primer libro mide el reparto real de `math_intensity`.

**Constraints**: sin GPU local; operación en CPU; arranque con `docker compose up` + un comando; la clave de API nunca en logs ni en git.

**Scale/Scope**: 13 documentos, ~5.150 páginas, ~7.000 chunks estimados. Grafo de escala miles-de-nodos.

*Sin `NEEDS CLARIFICATION`: el diseño está resuelto en `docs/architecture.md`. Las incógnitas restantes son empíricas (no de diseño) y están en Phase 0 → research.md.*

## Constitution Check

*GATE: debe pasar antes de Phase 0. Re-verificado tras Phase 1.*

Los cinco principios NON-NEGOTIABLE de `.specify/memory/constitution.md`, mapeados a la arquitectura que los implementa:

| Principio | Compuerta | Cómo lo satisface el diseño | Verificación |
|---|---|---|---|
| I — Aislamiento por contenido, en un punto | `RiskFilter` único; `risk_types` inferidos | AD-4 (RiskFilter en `domain/`, atraviesa Qdrant+Cypher, sobrevive a la expansión), AD-16 (classify zero-shot) | Test de aislamiento: consulta a un tipo no devuelve ni un chunk de otro |
| II — Procedencia obligatoria | toda arista con `chunk_id`+`doc_id` | AD-8 (MERGE con procedencia en la clave; aristas semilla con `doc_id="seed"`) | Aserción que recorre el grafo, falla si hay arista sin procedencia |
| III — Taxonomía cerrada en el borde de la API | JSON Schema en la llamada | AD-9 (`output_config.format` con enum de 8 tipos; segundo cinturón: schemas estrictos) | Extracción no puede emitir tipo fuera del enum |
| IV — Ningún default silencioso | paginación derivada, dos schemas | AD-6 (pagemap desde `content_list.json`, aborta si falta), AD-3 (chunk_partial/chunk_metadata) | SM-7: <5% de chunks con `page_start=1` |
| V — Compuerta de coste antes de gastar | `count_tokens` + confirmación | AD-10 (cache ttl:1h, dry-run sin gasto), AD-11 (custom_id=chunk_id, reanudación) | `--dry-run` no incurre en gasto (aserción) |

Restricciones de arquitectura (constitución §Restricciones): hexagonal con test de imports (AD-1), langchain solo en `eval/` (AD-12), Settings único (AD-14), MERGE idempotente (AD-8), baseline separado (AD-13).

**Resultado del gate: PASA.** Cero violaciones — el spine se diseñó contra estos invariantes. Sección de Complejidad vacía.

## Project Structure

### Documentation (this feature)

```text
specs/001-graphrag-riesgos-financieros/
├── plan.md              # Este archivo
├── research.md          # Phase 0: incógnitas empíricas + referencia a docs/
├── data-model.md        # Phase 1: nodos, aristas, artefactos, schemas
├── quickstart.md        # Phase 1: cómo levantar y validar end-to-end
├── contracts/           # Phase 1: schemas de extracción y contrato del retriever
└── tasks.md             # Phase 2: /speckit-tasks (NO lo crea este comando)
```

### Source Code (repository root)

Arquitectura hexagonal. La flecha de dependencia nunca sale de `domain/` (AD-1).

```text
rag_risk_pipeline/
├── domain/                    # Cero imports de infra (AD-1)
│   ├── ontology.py            # tipos de nodo/arista, aliases
│   ├── contracts.py           # dataclasses de Entidad, Arista, Chunk
│   ├── risk_filter.py         # RiskFilter — punto único de aislamiento (AD-4)
│   ├── config.py              # Settings único desde .env (AD-14)
│   ├── cache_key.py           # algoritmo de clave de caché (AD-7)
│   └── ports.py               # interfaces: GraphStore, VectorStore, Extractor
├── pipeline/                  # etapas puras; importa domain
│   ├── pagemap.py             # content_list.json → page_index.json (AD-6)
│   ├── classify.py            # zero-shot bge-m3 → risk_types (AD-16)
│   ├── seed.py                # siembra 8 RiskType + aristas cruzadas (FR-6, FR-7)
│   ├── cost_gate.py           # count_tokens + confirmación (AD-10)
│   ├── graph_extract.py       # orquesta el Batch de extracción (AD-9, AD-11)
│   ├── communities.py         # gds.leiden + resumen (AD-15)
│   └── run_all.py             # orquestador con compuerta tras 1er libro
├── adapters/                  # importa domain; único que toca infra
│   ├── qdrant/                # ensure_collection (MatchAny), search sin filtro forzado
│   ├── neo4j/                 # upsert MERGE idempotente (AD-8), gds bootstrap (AD-15)
│   ├── anthropic/             # cliente Batch, enrutado por modelo (AD-2, AD-11)
│   └── cache/sqlite.py        # caché por contenido (AD-7)
├── retrieval/                 # casos de uso; importa domain + puertos
│   ├── router.py              # local | global | cruzada
│   ├── local.py / global_.py / cross_risk.py
│   └── vector_baseline.py     # VectorOnlyRetriever separado (AD-13)
├── eval/                      # ÚNICO lugar con langchain/ragas (AD-12)
│   ├── golden_set.yaml
│   └── run_eval.py            # RAGAS + baseline
├── webapp/                    # extiende la app FastAPI existente; importa retrieval
├── schema/                    # todos additionalProperties:false
│   ├── chunk_partial.schema.json      # sin risk_types (AD-3)
│   ├── chunk_metadata.schema.json     # migrado a risk_types[] (FR-22)
│   ├── graph_node.schema.json
│   └── graph_edge.schema.json
├── seeds/
│   ├── risk_edges.yaml         # 8 RiskType + aristas cruzadas bidireccionales (FR-7)
│   └── risk_prototypes.yaml    # prototipos + umbral para classify (AD-16)
├── notebooks/                  # C1: extracción en Colab (existente, se adapta)
└── tests/

docker-compose.yml             # Neo4j 2026.05 + GDS + Qdrant
```

**Reutilización (no reescribir):** `rag_risk_pipeline/pipeline/{chunking,latex_utils,ingest_qdrant}.py` se reutilizan. `chunking.py` se adapta a AD-6 (recibe `page_index.json`, elimina `_PAGE_MARK`) y a FR-22 (deja de escribir `risk_type`). `latex_utils.canonicalize_latex()` es la base de los nodos `Formula`. `ingest_qdrant` aporta `get_model`/`embed`/`ensure_collection`.

**Structure Decision**: hexagonal (dominio + adaptadores), elegida en AD-1. La capa nueva vive junto al pipeline existente en `rag_risk_pipeline/`, reutilizándolo sin duplicarlo.

## Complexity Tracking

*Sin violaciones de la constitución. Sección vacía a propósito.*
