# Phase 1 — Modelo de datos

Deriva de `docs/architecture.md` (§Semilla estructural, AD-8) y del glosario del
PRD. Los contratos JSON viven en `contracts/`.

## Artefactos de ingesta (inmutables, por documento)

Cada etapa escribe bajo `artifacts/{doc_id}/`, validado contra su schema en ambos
bordes (AD-3). Ninguna etapa escribe en el directorio de otra.

| Artefacto | Produce | Schema | Contenido |
|---|---|---|---|
| `document.md` | mineru (Colab) | — | Markdown con LaTeX + tablas HTML |
| `content_list.json` | mineru (Colab) | — | Bloques con índice de página |
| `page_index.json` | pagemap | — | Stream de bloques ya paginados `{index, kind, text, page, level?, text_format?}`. **U1 (2026-07-12):** MinerU no da offsets de carácter; la página se deriva del `page_idx` (0-based→1-based) por bloque. |
| `chunks.json` | chunking | `chunk_partial.schema.json` | Chunks **sin** `risk_types` |
| `chunks_classified.json` | classify | `chunk_metadata.schema.json` | Chunks **con** `risk_types[]` |
| `graph.json` | graph_extract | `graph_node`+`graph_edge` | Entidades y aristas del documento |

## Nodos del grafo

Clave de `MERGE` idempotente (AD-8) entre paréntesis. Todo nodo lleva
`risk_types: string[]` y `primary_risk_type` salvo los estructurales.

| Nodo | Clave MERGE | Campos clave |
|---|---|---|
| `RiskType` | `name` | uno de los 8: market, credit, liquidity, operational, alm, counterparty, legal, generic_rm. **Semilla determinista** (FR-6). |
| `Concept` | `(type, canonical_name)` | `canonical_name` (inglés), `aliases[]` (español), `risk_types[]` |
| `Model` | `(type, canonical_name)` | ídem (Merton, CreditMetrics, GARCH…) |
| `Method` | `(type, canonical_name)` | Monte Carlo, EVT, varianza-covarianza… |
| `Regulation` | `(type, canonical_name)` | Basel III, FRTB, SA-CCR |
| `Instrument` | `(type, canonical_name)` | bono, swap, CDS, repo |
| `Event` | `(type, canonical_name)` | default, fire sale, margin call |
| `Formula` | `canonical_latex` | forma canónica (simbólica o textual); `canonicalization: symbolic\|textual` (FR-8) |
| `Chunk` | `chunk_id` | UUIDv5; `page_start`, `page_end`, `section_path`, `text` |
| `Document` | `doc_id` | sha256(pdf)[:16]; incluye el sentinela `doc_id="seed"` |
| `Community` | `(level, community_id)` | `summary`, `dominant_risk_type` (FR-10) |

## Aristas del grafo

Clave de `MERGE`: `(tipo, origen, destino, chunk_id)`. **Toda arista lleva
`chunk_id` y `doc_id` no nulos** (AD-8, principio II).

| Arista | Origen → Destino | Semilla/Extraída | Propiedades |
|---|---|---|---|
| `MEASURES` | Concept → RiskType | extraída | `chunk_id`, `doc_id`, `confidence` |
| `AMPLIFIES` | RiskType → RiskType | **semilla** (bidireccional) | `mechanism`, `source`, `chunk_id="seed::…"`, `doc_id="seed"` |
| `TRANSMITS_TO` | RiskType → RiskType | **semilla** | ídem |
| `APPLIES_TO` | Model → RiskType | extraída | procedencia |
| `COMPUTES` | Formula → Concept | extraída | procedencia |
| `INPUT_TO` | Concept → Concept | extraída | procedencia |
| `ASSUMES` | Model → Concept | extraída | procedencia |
| `GOVERNED_BY` | Concept → Regulation | extraída | procedencia |
| `DEFINED_IN` | Entidad → Chunk | extraída | procedencia (ancla de FR-5) |
| `PART_OF` | Chunk → Document | derivada | — |
| `IN_COMMUNITY` | Concept → Community | derivada (Leiden) | `level` |

### Semilla de aristas cruzadas (determinista, `seeds/risk_edges.yaml`)

Del `research-brief.md` §4. Bidireccional entre market y liquidity.

| Origen | Arista | Destino | `mechanism` | `source` |
|---|---|---|---|---|
| market | AMPLIFIES | liquidity | margin_spiral | Brunnermeier & Pedersen RFS 2009 |
| market | AMPLIFIES | liquidity | loss_spiral | Brunnermeier & Pedersen RFS 2009 |
| liquidity | AMPLIFIES | market | fire_sale | Brunnermeier & Pedersen 2009; PLOS One 2016 |
| credit | AMPLIFIES | counterparty | wrong_way_risk | BIS, Counterparty credit risk in Basel III |
| counterparty | TRANSMITS_TO | credit | default_contagion | BIS |
| operational | TRANSMITS_TO | legal | conduct_failure | Basilea, riesgo operativo |

## Reglas de validación (de los principios)

- Todo nodo no estructural: `risk_types` con `minItems: 1` (I).
- Toda arista: `chunk_id` y `doc_id` no nulos; las semilla usan `doc_id="seed"` (II).
- `RiskType.name` ∈ enum de 8; la extracción no puede crear otros (III).
- Chunk sin `risk_types` valida contra `chunk_partial`, no contra `chunk_metadata` (IV).
- `Formula`: dos formas canónicas distintas nunca comparten nodo (FR-8).

## Migración del contrato existente

`rag_risk_pipeline/schema/chunk_metadata.schema.json` migra de `risk_type: string`
a `risk_types: string[]` + `primary_risk_type` (FR-22). Los índices de payload de
Qdrant se reconstruyen para pertenencia a conjunto (`MatchAny`) en vez de igualdad.
