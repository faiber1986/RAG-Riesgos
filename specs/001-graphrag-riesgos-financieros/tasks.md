# Tasks: GraphRAG de Riesgos Financieros

**Feature**: `001-graphrag-riesgos-financieros` | **Fuente**: plan.md, data-model.md, contracts/, quickstart.md
**Constitución**: `.specify/memory/constitution.md` (5 principios NON-NEGOTIABLE)

## Format: `[ID] [P?] [Story?] Descripción con ruta de archivo`

- `[P]` = paralelizable (archivos independientes, sin dependencia pendiente).
- `[US1/US2/US3]` = pertenece a esa historia de usuario. Fases Setup/Foundational/Polish sin etiqueta.
- Cada tarea traza a su AD/FR/principio.

## Convención de rutas

Código bajo `rag_risk_pipeline/`. Los directorios `domain/`, `adapters/`,
`retrieval/`, `eval/`, `schema/`, `seeds/` son nuevos; `pipeline/`, `webapp/`,
`notebooks/`, `tests/` existen y se **extienden**.

## Nota sobre la forma de este plan

Esto es un **pipeline de datos**, no una web de features independientes. Nada es
consultable hasta que el grafo y el vector store están poblados, así que la
capacidad de ingesta vive en Foundational. Las historias de usuario son las
porciones verticales que se validan **encima** de un store poblado: US1 recupera
con procedencia, US2 cruza tipos de riesgo, US3 endurece la compuerta de coste.

---

## Phase 1: Setup (infraestructura compartida)

- [x] T001 [P] Crear `docker-compose.yml` en la raíz: `neo4j:2026.05-community` con `NEO4J_PLUGINS='["graph-data-science"]'` + `NEO4J_dbms_security_procedures_unrestricted=gds.*`, y `qdrant/qdrant`. Volúmenes `neo4j_data/`, `qdrant_data/` (ya en .gitignore). **U2 RESUELTO (2026-07-12)**: `2026.06` no existía; corregido a `2026.05-community`; `docker compose up` + bootstrap confirmaron GDS 2026.05.0 y `gds.leiden` en Community. (AD-15)
- [x] T002 [P] Migrar `rag_risk_pipeline/schema/chunk_metadata.schema.json`: `risk_type: string` → `risk_types: string[]` (`minItems:1`) + `primary_risk_type`. (FR-22)
- [x] T003 [P] Crear `rag_risk_pipeline/schema/chunk_partial.schema.json`: como `chunk_metadata` pero **sin** `risk_types`/`primary_risk_type` (salida de `chunking`, AD-3). `additionalProperties:false`.
- [x] T004 [P] Crear `rag_risk_pipeline/schema/graph_node.schema.json` y `graph_edge.schema.json`, `additionalProperties:false`, según data-model.md.
- [x] T005 [P] Crear `rag_risk_pipeline/seeds/risk_edges.yaml`: 8 `RiskType` + las 6 aristas cruzadas bidireccionales con `mechanism` y `source` (data-model.md §Semilla). (FR-6, FR-7)
- [x] T006 [P] Crear `rag_risk_pipeline/seeds/risk_prototypes.yaml`: textos prototipo de los 8 tipos + umbral de similitud para `classify`. (AD-16)

---

## Phase 2: Foundational (prerrequisitos que bloquean TODAS las historias)

**Nada de las historias de usuario funciona hasta completar esta fase.**

### Dominio (`domain/` — cero imports de infra, AD-1)

- [x] T007 [P] `domain/contracts.py`: dataclasses `Entity`, `Edge`, `Chunk`, `RetrievalResult` según data-model.md y contracts/retriever.md.
- [x] T008 [P] `domain/ontology.py`: tipos de nodo/arista, los 8 `RiskType`, carga de `aliases`. Fuente de verdad del enum.
- [x] T009 [P] `domain/config.py`: objeto único `Settings` desde `.env`; la clave de API nunca se serializa ni se registra. (AD-14, principio §Config)
- [x] T010 [P] `domain/cache_key.py`: `sha256(chunk_text ‖ model_id ‖ ontology_slice_hash)` con `json_canonical`. (AD-7)
- [x] T011 [P] `domain/risk_filter.py`: tipo único `RiskFilter` que produce filtro de Qdrant (`MatchAny`) y cláusula Cypher; se aplica también a cada salto de expansión. Punto único de aislamiento. (AD-4, principio I)
- [x] T012 `domain/ports.py`: interfaces `GraphStore`, `VectorStore`, `Extractor`, `Cache`. (depende de T007)
- [x] T013 `tests/test_architecture.py`: recorre imports y **falla** si `domain/` importa infra o si `langchain`/`ragas` se importan fuera de `eval/`. (AD-1, AD-12, principio §Restricciones)

### Adaptadores (`adapters/` — importan domain, únicos que tocan infra)

- [x] T014 [P] `adapters/neo4j/upsert.py`: escritura `MERGE` idempotente sobre clave de negocio (data-model.md), aristas con procedencia obligatoria, aristas semilla con `doc_id="seed"`. Ningún `CREATE`. (AD-8, principio II)
- [x] T015 [P] `adapters/neo4j/bootstrap.py`: al arrancar, `gds.version()` + `gds.leiden.stream` sobre 3 nodos; crea constraints de unicidad; **aborta con el mensaje de config exacto** si GDS no carga. (AD-15) **VERIFICADO contra Neo4j vivo (2026-07-12)**: GDS 2026.05.0, leiden OK, 11 constraints.
- [x] T016 [P] `adapters/qdrant/store.py`: reutiliza `ingest_qdrant.{get_model,embed}`; `ensure_collection` con índices de payload `MatchAny` sobre `risk_types`; `search` **sin** filtro forzado (el `RiskFilter` decide). (FR-20, FR-22)
- [x] T017 [P] `adapters/anthropic/extractor.py`: cliente Batch; enrutado por `math_intensity` (high→opus-4-8, medium→sonnet-5, low→haiku-4-5); `output_config.format` con `contracts/graph_extraction.schema.json`; `cache_control ttl:"1h"`; `thinking:{"type":"disabled"}` en Sonnet; sin `temperature`. (AD-9, AD-10, AD-11)
- [x] T018 [P] `adapters/cache/sqlite.py`: caché por clave de contenido; persiste resultados al llegar; implementa `Cache`. (AD-7, AD-11)

### Pipeline de ingesta (`pipeline/` — etapas puras)

- [x] T019 `pipeline/pagemap.py`: `content_list.json` → `page_index.json` (offsets→página). **BLOQUEADO por U1**: verificar el shape real con Merton en Colab antes de escribir. Aborta si el mapeo no cubre el documento. (AD-6, FR-21)
- [x] T020 Adaptar `pipeline/chunking.py`: recibe `page_index.json` como argumento **obligatorio**, mapea bloques a página por offset, **elimina `_PAGE_MARK`**, y **deja de escribir** `risk_type`. Valida salida contra `chunk_partial.schema.json`. (AD-6, AD-3, FR-22) (depende de T019, T003) **Nota L1**: la adaptación no puede regresar la fidelidad matemática (principio IV) — el `tests/test_pipeline.py` existente que asevera que ninguna ecuación LaTeX se parte entre chunks debe seguir pasando.
- [x] T021 [P] `pipeline/classify.py`: zero-shot por similitud coseno del embedding bge-m3 (reutilizado de Qdrant) contra los prototipos de `risk_prototypes.yaml`; escribe `risk_types[]`+`primary_risk_type`; **cero llamadas API**; valida contra `chunk_metadata.schema.json`. Emite un **reporte de distribución** de `risk_types` por ejecución (insumo de SM-8, medido a nivel de corpus en T039). (AD-16, FR-22)
- [x] T022 [P] `pipeline/seed.py`: siembra los 8 `RiskType` y las aristas cruzadas de `risk_edges.yaml` con procedencia sentinela. Idempotente. (FR-6, FR-7) (depende de T014)
- [x] T023 `pipeline/graph_extract.py`: orquesta el Batch vía `adapters/anthropic`; indexa por `custom_id`; persiste al llegar; reanuda un lote interrumpido; nodos `Formula` vía `latex_utils.canonicalize_latex` (reutilizado). Valida contra `graph_node/edge.schema.json`. (AD-9, AD-11, FR-8) (depende de T017, T018, T021) **Hallazgo revisión (robustez)**: `collect()` devuelve `entry.result` como unión etiquetada (succeeded/errored/expired/canceled); ramificar por `result.type` y contabilizar fallos del lote antes de leer el grafo, no asumir `.message`. **Hallazgo revisión (caché)**: confirmar con `count_tokens` que el bloque de sistema (ontología + few-shots) supera 4.096 tokens; si no, el prompt caching falla en silencio (AD-10) — añadir few-shots hasta superar el umbral.

---

## Phase 3: User Story 1 — Verificar una definición con procedencia (P1) 🎯 MVP

**Meta**: Elena consulta un concepto en español y obtiene la respuesta citando la
página exacta del corpus. **Test independiente**: ingerir Merton, consultar un
concepto, comprobar Documento+páginas correctas y texto resaltado.

- [x] T024 [US1] `retrieval/local.py`: Qdrant top-k → entidades vía `DEFINED_IN` → expansión k-hop en Neo4j → contexto con procedencia. Aplica `RiskFilter` en la expansión, no solo en la recuperación inicial. (FR-12, AD-4, principio I)
- [x] T025 [US1] `retrieval/router.py`: clasifica la consulta (local/global/cross) e infiere `risk_type`; por defecto `local`. (FR-11)
- [x] T026 [US1] Cablear la ingesta de un documento: `pipeline/run_all.py --doc merton` que encadena pagemap→chunking→classify→graph_extract→upsert Neo4j + embed/upsert Qdrant sobre Merton. Incluye un `cost_gate` mínimo (`count_tokens`+confirmación) antes del Batch. **Nota P1**: el núcleo del Principio V (proyección + confirmación, sin gasto silencioso) se satisface aquí; la cláusula `--dry-run`-sin-gasto se endurece en T034 (US3). (FR-3 básico) (depende de T019-T023, T014-T018)
- [x] T027 [US1] `webapp/`: extender la FastAPI existente con página de consulta; muestra `document_title`+rango de páginas real por fragmento (no `chunk_id`); declara «no encontré esto en el corpus» bajo el umbral. (FR-16, FR-17, principio §honestidad)
- [x] T028 [US1] Aserción de aislamiento: consulta a `risk_type="credit"` sin `cross_risk` no devuelve **ni un** chunk de otro tipo, ni por expansión. `tests/test_isolation.py`. (FR-11, FR-23, principio I)
- [x] T029 [US1] Aserción de procedencia y paginación: toda arista tiene `chunk_id`+`doc_id`; <5% de chunks con `page_start=1`. `tests/test_provenance.py`. (FR-5, FR-21, SM-5, SM-7)

**Checkpoint US1**: Merton ingerido, una consulta local devuelve definición con
cita de página. MVP demostrable.

---

## Phase 4: User Story 2 — Consulta cruzada bidireccional (P1)

**Meta**: Marco pregunta cómo el riesgo de mercado amplifica el de liquidez y ve
el bucle completo con fragmentos de ambos lados. **Test independiente**: preguntas
cruzadas del golden set devuelven ambos lados y nombran los mecanismos.

- [x] T030 [P] [US2] `pipeline/communities.py`: `gds.leiden` sobre la proyección `Concept`+`Model`+`Method` (Diferido del spine), escribe `communityId`+`level`; resumen por comunidad vía Sonnet en batch → nodos `Community` con `dominant_risk_type`. (FR-9, FR-10, AD-15)
- [x] T031 [US2] `retrieval/cross_risk.py`: recorre `AMPLIFIES`/`TRANSMITS_TO` en **ambos sentidos**; si no hay arista directa, busca camino entre entidades; solo declara ausencia si no hay ni arista ni camino. (FR-14, principio §honestidad)
- [x] T032 [P] [US2] `retrieval/global_.py`: responde temáticas desde resúmenes de comunidad filtrados por `risk_type`. (FR-13) (depende de T030)
- [x] T033 [US2] Aserción cruzada: `MATCH (:RiskType{name:"market"})-[:AMPLIFIES]->(:RiskType{name:"liquidity"})` existe en ambos sentidos; la consulta devuelve fragmentos de ambos lados. `tests/test_cross_risk.py`. (FR-7, FR-14, SM-1)

**Checkpoint US2**: la pregunta que motivó el proyecto se responde con evidencia
de ambos lados y mecanismos nombrados.

---

## Phase 5: User Story 3 — Ingesta con compuerta de coste (P2)

**Meta**: Andrés dirige la ingesta del corpus sin que el gasto se dispare.
**Test independiente**: `--dry-run` proyecta coste sin gastar; la ejecución real
se detiene tras el primer libro.

- [x] T034 [US3] Endurecer `pipeline/cost_gate.py`: proyección por modelo con multiplicadores (batch 0,5×, lectura de caché 0,1×); `--dry-run` que **no** incurre en gasto (aserción); `--yes` para no interactivo. (FR-3, AD-10, principio V)
- [ ] T035 [US3] `pipeline/run_all.py`: procesa los 13 documentos y **se detiene tras Jorion**, mostrando entidades, aristas, coste real vs proyectado y el **reparto medido de `math_intensity`** (resuelve U3). Aprobar/ajustar/abortar. (FR-24, SM-4) (depende de T026, T034)
- [x] T036 [US3] Reanudación: un lote interrumpido se reanuda solo con los chunks sin resultado; cero re-facturación. `tests/test_resume.py`. (FR-24, AD-11)
- [x] T037 [US3] Aserción de caché: relanzar tras ajustar la ontología solo re-extrae los chunks cuya clave cambió; dos ejecuciones idénticas → cero llamadas. `tests/test_cache.py`. (FR-4, AD-7)

**Checkpoint US3**: el corpus completo es ingestable con el gasto bajo control y
medido antes de comprometerlo.

---

## Phase 6: Polish y evaluación (transversal — valida los Success Criteria)

- [x] T038 [P] `eval/golden_set.yaml`: ≥20 preguntas con respuesta y página conocidas, cubriendo local/global/cruzada. (FR-18) **HECHO (2026-08-06)**: 25 preguntas (15 local / 6 cruzadas / 4 globales, 2 de ellas no respondibles a propósito para medir la abstención de SM-C3), los 8 tipos de riesgo, los 6 mecanismos sembrados, 40 chunks reales citados con doc_id + páginas de PDF. `tests/test_golden_set.py` valida la estructura siempre y la procedencia contra `artifacts/` cuando están.
- [x] T039 [US2] `eval/run_eval.py`: RAGAS (`faithfulness`, `context_recall`, `context_precision`) con juez Sonnet vía LangChain (confinado a `eval/`); baseline `VectorOnlyRetriever` **sin filtro** en cruzadas; mide aristas cruzadas descubiertas (SM-6). **Asevera SM-8**: <40% de los chunks del corpus son `generic_rm` (consume el reporte de distribución de T021). (FR-19, FR-20, AD-12, AD-13, SM-8) **HECHO (2026-08-07)**: dos capas — determinista (gratis, recall por `chunk_id` contra el Conjunto de Oro; da SM-1/SM-3/SM-6/SM-8) y RAGAS con juez Sonnet anclado a Anthropic (`--judge`, opt-in; ragas/langchain en `eval/requirements-eval.txt`). Sale con código 1 si falla un criterio primario: compuerta, no solo informe.
  - **Primera corrida real (25 preguntas, stores vivos)**: SM-8 **7,2%** `generic_rm` PASA · SM-6 **0,50** (4/8) PASA · SM-1 **0,833** FALLA (listón 0,90) · SM-3 **−0,083** FALLA — *el baseline vectorial le gana al grafo en las cruzadas* (0,389 vs 0,472). Informe en `artifacts/eval/`.
  - **Segunda corrida, tras arreglar el router** (par sembrado en vez de top-2 suelto): SM-1 **1,000** PASA · SM-3 **+0,083** (el grafo ya GANA: 0,556 vs 0,472, aunque no llega al listón 0,15) · par mal inferido **0 de 6** · corrida entera en **92 s** frente a >40 min (los pares equivocados no tenían arista sembrada y caían al `shortestPath`).
  - **Piso de evidencia calibrado (2026-08-07)**: `domain.confidence.EVIDENCE_FLOOR` = **0,56**, antes 0,30 repetido en seis módulos. Barrido de 25 preguntas: abstención **0/2 → 2/2** con el recall intacto (0,449). Efecto colateral honesto: SM-1 baja de 1,000 a 0,833 porque X02 ahora se rinde en vez de responder con fragmentos que no contenían ninguno de sus chunks esperados — SM-1 penaliza abstenerse, SM-C3 lo premia, y esa tensión es del criterio, no del sistema. **Las dos bandas se solapan** (la mejor similitud de N01, fuera del corpus, es 0,557; la de X02, legítima, 0,514): la ventana útil mide trece milésimas y descansa sobre dos negativos. No es una frontera robusta; para mejorarla hacen falta más preguntas fuera del corpus, no otro número. Nota: esto NO es el umbral de CHK006 (aquel es el `similarity_floor` del clasificador, 0,35, y sigue igual); el código los citaba como si fueran el mismo.
  - **Hallazgos abiertos** (no corregidos aquí, son trabajo propio): (b) **SM-6 pasó de 0,50 a 0,000 (0/14) y es inalcanzable por diseño**: `CrossRiskRetriever` solo consulta el camino entre entidades cuando NO hay arista directa, así que con el par bien inferido las aristas descubiertas nunca participan. Antes salía 0,50 solo porque el router fallaba. O el recorrido devuelve también las aristas de entidades junto a la semilla (más transparencia FR-14, pero paga `shortestPath` en toda cruzada), o SM-6 se redefine sobre el grafo que ancla los fragmentos. Decisión de producto, no de código.
  - Requisitos previos que hubo que añadir: `Fragment.chunk_id` (sin identidad no hay recall verificable) y `Neo4jGraphStore.entity_path_edges` (sin aristas del camino, SM-6 solo podía contar semillas y era una tautología).
- [x] T040 [P] [US2] `retrieval/vector_baseline.py`: `VectorOnlyRetriever` que implementa el mismo puerto; sin `RiskFilter` en cruzadas; no comparte estado con el grafo. (AD-13, SM-3) **HECHO (2026-08-06)**: firma unificada de `contracts/retriever.md` (sustituye al sistema entero, router incluido), mismo umbral y mismo presupuesto de fragmentos que el GraphRAG, sin reequilibrar los lados en cruzadas y con `edges_traversed` siempre vacío. 6 tests en `test_retrieval.py` protegen que siga siendo un rival justo.
- [ ] T041 [P] Idempotencia global: re-ingerir un documento deja el grafo idéntico (conteo de nodos/aristas). **Asevera FR-8**: dos fórmulas LaTeX con distinta forma canónica nunca colapsan en un nodo `Formula`, y dos con la misma sí se deduplican. `tests/test_idempotency.py`. (AD-8, FR-8, NFR)
- [ ] T042 [P] Actualizar `rag_risk_pipeline/README.md` y añadir `docs/` cruzados a spec/plan; documentar el arranque (`docker compose up` + `run_all`).

---

## Dependencias (orden de finalización de historias)

```
Setup (T001-T006)
  └─▶ Foundational (T007-T023)   ← bloquea todas las historias
        ├─▶ US1 (T024-T029)  🎯 MVP
        │     └─▶ US2 (T030-T033)     (comunidades + cruzada, sobre el store de US1)
        │           └─▶ US3 (T034-T037)  (compuerta sobre la ingesta de US1)
        └─▶ Polish/Eval (T038-T042)  (valida SM-* de US1 y US2)
```

- **U1** (shape de `content_list.json`) bloquea T019→T020→toda la ingesta. Se resuelve con Merton en Colab.
- **U2** (par Neo4j+GDS en docker) bloquea T001, T015. Se resuelve con `docker compose up` + bootstrap.

## Oportunidades de paralelización

- **Setup**: T001-T006 todas `[P]` (archivos distintos).
- **Dominio**: T007-T011 `[P]` (módulos independientes de `domain/`).
- **Adaptadores**: T014-T018 `[P]` (subpaquetes distintos).
- **US2**: T030 y T032 `[P]`; T040 `[P]`.

## Alcance MVP sugerido

**US1 completa** (T001-T029): infraestructura + dominio + adaptadores + ingesta de
un documento + recuperación local + página de consulta con procedencia. Demuestra
la propuesta de valor mínima —citar una definición por página— sobre Merton, sin
necesidad de comunidades ni consultas cruzadas.

## Conteo

- **Total**: 42 tareas.
- Setup: 6 · Foundational: 17 · US1: 6 · US2: 4 · US3: 4 · Polish: 5.
- Bloqueadas por verificación empírica: T001/T015 (U2), T019/T020 (U1).
