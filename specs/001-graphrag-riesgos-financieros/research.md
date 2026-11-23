# Phase 0 — Investigación

La investigación de fondo ya está hecha y versionada en `docs/research-brief.md`
(producida por el analyst de BMad con fuentes verificables) y en las
verificaciones de tecnología del arquitecto. Este documento la consolida en
formato decisión y aísla las **incógnitas empíricas** que no se resuelven en
papel — solo ejecutando.

## Decisiones ya cerradas (referencia)

| Decisión | Elección | Fuente |
|---|---|---|
| Enfoque de grafo | Construir sobre el pipeline propio; adoptar de MS GraphRAG/LightRAG solo las ideas (Leiden, local/global), no el paquete | `research-brief.md` §1 |
| Extracción | Restringida por ontología cerrada (JSON Schema en la llamada) | `research-brief.md` §2; evidencia ODKE+ 98,8% |
| Detección de comunidades | `gds.leiden` en Neo4j GDS **Community** (verificado: «includes all algorithms») | `research-brief.md` §3 |
| Aristas cruzadas | **Bidireccionales** market↔liquidity (corrección al plan) | `research-brief.md` §4; Brunnermeier & Pedersen RFS 2009 |
| Incremental barato | Caché direccionada por contenido (sustituye el incremental de LightRAG) | AD-7 |

## Verificaciones de tecnología (esta sesión)

- **Neo4j + GDS.** Community incluye todos los algoritmos; `gds.leiden.{stream,write}` disponible. Se elige el par de **calendario** `2026.05` + GDS `2026.05.0` (documentado como compatible) en vez de `5.26` + GDS `2.13`, por un issue conocido de GDS sobre Docker en 5.26.0. GDS exige `NEO4J_dbms_security_procedures_unrestricted=gds.*`.
- **Batch API + prompt caching.** Verificado contra la doc: el caching funciona en Batch, pero el TTL por defecto de 5 min expira en lotes largos → **`cache_control` con `ttl:"1h"` es obligatorio**. Los aciertos dentro del lote son *«better»*, no *«guaranteed»* — riesgo residual del modelo de coste. `max_tokens:0` (pre-warm) está prohibido dentro de un lote.
- **`custom_id`.** Acepta `^[a-zA-Z0-9_-]{1,64}$`; un UUIDv5 (36 chars, con guiones) encaja. `custom_id == chunk_id` es válido (AD-11).
- **RAGAS con Claude.** Requiere `langchain_anthropic.ChatAnthropic` + `ragas.llms.LangchainLLMWrapper`; arrastra LangChain, confinado a `eval/` (AD-12).
- **Entorno local.** Python 3.12.12 vía `uv`; `anthropic` 0.116, `neo4j` 6.2, `qdrant-client` 1.18, `sympy` 1.14 con `parse_latex` funcional (`\frac`≡`\dfrac`).

## Incógnitas empíricas (a resolver ejecutando, no diseñando)

Estas son las únicas incógnitas reales. Ninguna cambia la arquitectura; todas se
resuelven con el piloto sobre el documento más pequeño (Merton, 22 páginas) y la
compuerta tras el primer libro.

### U1 — Shape exacto de `content_list.json` de MinerU — **RESUELTO 2026-07-12**

- **Hallazgo empírico (Merton, 262 bloques):** raíz `list`; cada bloque es un dict con `type`, `bbox` (píxeles) y `page_idx` (int **0-based**, presente en el 100%). Texto en `text`/`content`/`table_body`/`list_items`; ecuaciones con `text_format:"latex"`; encabezados con `text_level`. **No hay offsets de carácter** — solo `page_idx` y `bbox`.
- **Diseño resultante:** se tomó la alternativa anticipada: `pagemap` deriva la página del `page_idx` por bloque (→1-based) y emite un **stream de bloques paginados**, no rangos de offset. `chunking` lo consume vía `blocks_from_page_index` (se eliminó `_PAGE_MARK`). Aborta si un bloque no trae `page_idx` (principio IV).
- **Verificado:** `pagemap.py` + `chunking` adaptado, 35 tests en verde (fixture con el shape real de Merton). Desbloquea T019/T020 y el MVP (US1).

### U2 — ¿Levanta el par Neo4j + GDS en `docker compose`? — **RESUELTO 2026-07-12**

- **Hallazgo empírico:** el tag `neo4j:2026.06` **no existe** en el registro; la última versión calendario publicada es **2026.05**. Corregido a `neo4j:2026.05-community` (propagado a constitución, plan, tasks, architecture).
- **Verificado contra infra viva:** `docker compose up` levanta ambos servicios; el bootstrap de AD-15 confirmó **GDS 2026.05.0** operativo y `gds.leiden.stream` ejecutando sobre 3 nodos en **Community Edition** (la afirmación del brief era correcta; solo el número de versión estaba mal). 11 constraints de unicidad creados. La siembra (T022) corrió idempotente contra el grafo real, con `market↔liquidez` bidireccional y cero aristas sin procedencia.
- **Fallback (no necesario):** `5.26` + GDS `2.13` o `leidenalg`+`python-igraph`. No se usó.

### U3 — Reparto real de `math_intensity` sobre el corpus

- **Decisión pendiente:** el techo de coste (SM-4) asume 60/25/15 (`low`/`medium`/`high`). Un reparto 20/30/50 —plausible para McNeil y Merton— rebasa el techo duro de $60.
- **Cómo se resuelve:** la compuerta tras el primer libro (Jorion) mide el reparto real y el `cache_read_input_tokens` efectivo, y recalibra la proyección antes de gastar el 90% restante.
- **No bloquea el diseño:** es un dato operativo, no una decisión de arquitectura.

## Salida

Todas las incógnitas de **diseño** están resueltas (viven en `docs/architecture.md`).
Las tres incógnitas restantes son empíricas y tienen su procedimiento de
resolución y su fallback. No hay `NEEDS CLARIFICATION` que bloquee la Phase 1.
