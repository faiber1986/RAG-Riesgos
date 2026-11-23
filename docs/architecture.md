---
name: 'GraphRAG de Riesgos Financieros'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: 'Pipeline de etapas puras con artefactos inmutables (ingesta) + puertos y adaptadores (recuperación)'
scope: 'La capa de grafo sobre rag_risk_pipeline: ontología, extracción, persistencia, comunidades, recuperación y evaluación'
status: final
created: '2026-07-10'
updated: '2026-07-10'
binds: [FR-1..FR-24, SM-1..SM-8, SM-C1..SM-C3]
sources:
  - docs/prd.md
  - docs/prd-addendum.md
  - docs/research-brief.md
companions: []
---

# Architecture Spine — GraphRAG de Riesgos Financieros

## Paradigma de diseño

**Ingesta: pipeline de etapas puras sobre artefactos inmutables.** Cada etapa es una función `(artefacto_entrada) → artefacto_salida`, validada contra un JSON Schema en ambos bordes. Ninguna etapa muta lo que recibe. Reejecutar una etapa sobre la misma entrada produce el mismo byte de salida.

**Recuperación: puertos y adaptadores.** El dominio (ontología, filtros, políticas de recuperación) no importa infraestructura. Qdrant, Neo4j y la API de Claude son adaptadores detrás de puertos.

Mapa a directorios:

```
rag_risk_pipeline/
  domain/       # ontología, contratos, RiskFilter, políticas. Cero imports de infra.
  pipeline/     # etapas de ingesta (puras). Importa domain.
  adapters/     # qdrant/, neo4j/, anthropic/, mineru/. Importa domain.
  retrieval/    # casos de uso. Importa domain + puertos, nunca adapters concretos.
  eval/         # único lugar donde puede vivir langchain/ragas.
  webapp/       # importa retrieval. Nunca domain directamente.
```

```mermaid
graph TD
    webapp --> retrieval
    eval --> retrieval
    retrieval --> domain
    pipeline --> domain
    adapters --> domain
    retrieval -.puertos.-> adapters
    pipeline -.puertos.-> adapters
    style domain fill:#2d3748,color:#fff
```

La flecha nunca apunta hacia fuera de `domain`. Un import de `qdrant_client` dentro de `domain/` es un fallo de build, no un olor.

---

## Invariantes y reglas

### AD-1 — Dirección de dependencias [ADOPTED]

- **Binds:** `all`
- **Prevents:** que la lógica de aislamiento o de ontología quede atrapada dentro de un adaptador y no pueda testearse ni reutilizarse.
- **Rule:** `domain/` no importa nada de `adapters/`, `pipeline/`, `retrieval/`, `eval/` ni de ninguna librería de infraestructura (`qdrant_client`, `neo4j`, `anthropic`, `langchain`). Un test de arquitectura recorre los imports y falla si esto se viola.

### AD-2 — `chunk_id` tiene un único acuñador

- **Binds:** FR-5, FR-21, FR-22, todas las etapas de ingesta.
- **Prevents:** que dos unidades generen identidades distintas para el mismo chunk, rompiendo la procedencia y la idempotencia del grafo.
- **Rule:** `chunk_id` lo genera exclusivamente `chunking.enrich()` como `uuid5(NS, f"{doc_id}::{chunk.index}")`. Ninguna otra unidad acuña identidades de chunk. La extracción, el grafo y la caché **reciben** el `chunk_id`; nunca lo derivan.

### AD-3 — Artefactos inmutables entre etapas

- **Binds:** FR-1, FR-4, FR-21, FR-24.
- **Prevents:** que una etapa mute el estado de otra y que un fallo a mitad de camino deje el sistema en un estado no reconstruible.
- **Rule:** cada etapa lee y escribe ficheros bajo `artifacts/{doc_id}/`, validados contra su JSON Schema al leer y al escribir. Una etapa nunca escribe en el directorio de otra. Reejecutar una etapa sobrescribe su propia salida y nada más.
- **Contrato progresivo (dos schemas, no uno).** El payload del chunk se completa por etapas, así que hay **dos** schemas, no uno: `chunk_partial.schema.json` (salida de `chunking`; `risk_types`/`primary_risk_type` **ausentes**, no vacíos) y `chunk_metadata.schema.json` (salida de `classify`; los exige, `minItems: 1`). Ambos con `additionalProperties: false`. `classify` valida su entrada contra el primero y su salida contra el segundo. El schema final es el único que ve Qdrant y el que gobierna la ingesta al grafo. Así AD-3 se cumple en cada borde sin fingir que un chunk sin clasificar ya tiene tipo de riesgo.

### AD-4 — El Aislamiento se aplica en un único punto

- **Binds:** FR-11, FR-12, FR-13, FR-14, FR-23.
- **Prevents:** la fuga que el revisor de casos límite encontró — el vector store filtra y la expansión por el grafo se cuela por detrás. Dos unidades que construyan su propio filtro divergirán, y la divergencia será silenciosa.
- **Rule:** existe un único tipo `RiskFilter` en `domain/`. Es el **único** objeto que traduce una intención de aislamiento a un filtro de Qdrant y a una cláusula de Cypher. Ningún adaptador construye `FieldCondition` ni `WHERE` sobre `risk_types` por su cuenta. Un `RiskFilter` construido sin renuncia explícita se aplica **también** a cada salto de expansión del grafo, no solo a la recuperación inicial.

### AD-5 — Un solo dueño por campo del chunk

- **Binds:** FR-22, FR-2, FR-21.
- **Prevents:** que la clasificación de `risk_types` la escriban dos etapas con criterios distintos.
- **Rule:** cada campo del payload de chunk tiene exactamente una etapa que lo escribe.

| Campo | Etapa dueña |
|---|---|
| `chunk_id`, `text`, `section_path`, `token_count` | `chunking` |
| `page_start`, `page_end` | `chunking`, a partir de `page_index.json` (AD-6) |
| `math_intensity`, `latex_density`, `n_equations` | `chunking` (vía `latex_utils.profile_text`) |
| `risk_types`, `primary_risk_type` | `classify` — etapa nueva, **no** la extracción |
| `validation` | `validate_olmocr` |

La extracción del grafo **lee** `risk_types`; no los escribe. Acoplar clasificación y extracción haría imposible reclasificar sin re-pagar la extracción.

### AD-6 — La paginación se deriva, nunca se asume

- **Binds:** FR-21, SM-7.
- **Prevents:** el defecto verificado en `chunking.py:60`, donde `page = 1` por defecto y nadie inserta los marcadores que lo actualizarían. Falla en silencio.
- **Rule:** la etapa `pagemap` consume el `content_list.json` de MinerU y emite `page_index.json`: una lista de `(offset_inicio, offset_fin, pagina)` sobre el Markdown. `chunking` lo recibe como argumento **obligatorio** y mapea cada bloque a su página por offset. El regex `_PAGE_MARK` se elimina. Si `page_index.json` falta o no cubre el documento, la ingesta **aborta con error**; jamás cae a `page = 1`.

### AD-7 — Clave de caché: algoritmo fijo

- **Binds:** FR-4, FR-24.
- **Prevents:** que dos implementaciones calculen claves distintas y la caché sea inútil; y que un `ontology_version` monótono invalide el corpus entero al retocar un comentario.
- **Rule:**
  ```
  cache_key = sha256( chunk_text ‖ "\x00" ‖ model_id ‖ "\x00" ‖ ontology_slice_hash )
  ontology_slice_hash = sha256( json_canonical( { t: ontology[t] for t in tipos_usados } ) )
  ```
  `tipos_usados` son los tipos de nodo y arista que la extracción **previa** de ese chunk produjo. En la primera pasada, es el conjunto completo. `json_canonical` ordena claves y descarta comentarios. Un cambio cosmético en la ontología produce cero re-extracciones; añadir un tipo de arista solo invalida los chunks que producen aristas de ese tipo.

### AD-8 — Toda escritura al grafo es un upsert idempotente

- **Binds:** FR-5, FR-8, NFR de idempotencia.
- **Prevents:** que reingerir un documento duplique nodos, y que dos unidades elijan claves de identidad distintas para la misma entidad.
- **Rule:** ninguna unidad emite `CREATE`. Toda escritura es `MERGE` sobre la clave de negocio declarada en la ontología:

| Nodo | Clave de `MERGE` |
|---|---|
| `RiskType` | `name` (uno de los ocho) |
| `Concept`, `Model`, `Method`, `Regulation`, `Instrument`, `Event` | `(type, canonical_name)` |
| `Formula` | `canonical_latex` |
| `Chunk` | `chunk_id` |
| `Document` | `doc_id` |

  Las aristas se mergean sobre `(tipo, origen, destino, chunk_id)`. La misma relación afirmada por dos chunks distintos son **dos aristas**, no una: la procedencia forma parte de la identidad.

  **Procedencia de las aristas semilla.** Las aristas `RiskType→RiskType` son curadas (AD-9) y no proceden de un Chunk del corpus. Para no romper FR-5 (`chunk_id`/`doc_id` no nulos) ni inventar identidades ad hoc, llevan una **procedencia sentinela** determinista: `doc_id = "seed"` y `chunk_id = uuid5(NS, f"seed::{tipo}::{origen}::{destino}::{mechanism}")`. Existe un nodo `Document {doc_id:"seed", source_file:"risk_edges.yaml"}` al que apuntan. La aserción de integridad de FR-5 trata `"seed"` como procedencia válida; una consulta que pida citar página sobre una arista sentinela devuelve la referencia bibliográfica de su propiedad `source`, no un número de página.

### AD-9 — La taxonomía es cerrada en el borde de la API

- **Binds:** FR-1, FR-6, FR-7.
- **Prevents:** que el LLM invente tipos de riesgo o de arista, y que la validación quede como un post-proceso que alguien pueda saltarse.
- **Rule:** el JSON Schema que se pasa a `output_config.format` enumera literalmente los ocho `RiskType` y los tipos de arista permitidos. La restricción se aplica **en la llamada**, no después. La validación posterior contra `graph_node.schema.json` / `graph_edge.schema.json` (`additionalProperties: false`) es un segundo cinturón, no el primero. Las aristas `RiskType→RiskType` son **semilla determinista**: el schema de extracción no las admite como salida.

### AD-10 — El prefijo cacheado es un artefacto congelado, verificado, y con TTL de 1 hora

- **Binds:** FR-1, FR-3, SM-4.
- **Prevents:** dos fallos del prompt caching en modo Batch: (a) por debajo del umbral **no cachea, no da error**, y multiplica la factura; (b) con el TTL por defecto de **5 minutos**, un lote que tarda horas expira la caché entre peticiones y no reutiliza nada.
- **Rule:**
  - El prefijo de sistema (ontología + few-shots) se materializa como un artefacto único con hash y lleva `cache_control: {"type": "ephemeral", "ttl": "1h"}`. **El TTL de 1 hora es obligatorio en Batch** — la documentación lo recomienda explícitamente para lotes con contexto compartido. El coste de escritura sube a 2× (vs 1,25× del TTL de 5 min), pero las lecturas son 0,1× y hay ~7.000 de ellas: el premium es despreciable.
  - En el arranque, `count_tokens` verifica que el prefijo supera **4.096 tokens** (umbral de Opus 4.8 y Haiku 4.5; Sonnet 5 exige 2.048). Si no lo supera, el proceso **aborta**.
  - Verificación previa opcional con `max_tokens: 0` (pre-warm) **fuera del lote** — la Batch API rechaza `max_tokens: 0`. Tras el primer lote, si `cache_read_input_tokens == 0` en todas las respuestas, el proceso avisa.
- **Riesgo residual (hereda a la compuerta de coste):** dentro de un lote, los aciertos de caché son **"mejores", no garantizados** — la doc dice *«better cache hit rates»*, no *«guaranteed»*. Anthropic no promete que la petición 2 lea lo que escribió la 1 dentro del mismo lote. La palanca de caching del modelo de coste (~2×) es una expectativa, no una certeza. La compuerta tras el primer libro mide el `cache_read_input_tokens` real y recalibra.

### AD-11 — Contrato del lote: `custom_id` es el `chunk_id` [ADOPTED]

- **Binds:** FR-1, FR-3, FR-24.
- **Prevents:** que se indexen resultados por posición. La Batch API los devuelve **en cualquier orden**.
- **Rule:** `custom_id == chunk_id`. Verificado: el `custom_id` de la Batch API acepta `^[a-zA-Z0-9_-]{1,64}$`, y un UUIDv5 (36 caracteres, guiones incluidos) encaja sin transformación. Los resultados se indexan por `custom_id`, nunca por índice. Cada resultado se persiste en la caché **al llegar**, no al cerrar el lote. Un lote interrumpido se reanuda con los chunks sin resultado.

### AD-12 — Anticorrupción: LangChain no sale de `eval/`

- **Binds:** FR-19, AD-1.
- **Prevents:** que la cadena de dependencias de RAGAS (`ragas` → `langchain_anthropic` → `langchain_core`) se filtre al núcleo y acabe dictando cómo se llama al modelo en producción.
- **Rule:** `langchain*` y `ragas` solo pueden importarse desde `eval/`. El resto del sistema llama a la API de Claude por su SDK oficial. El mismo test de arquitectura de AD-1 lo comprueba.

### AD-13 — El baseline es un adaptador separado, no un flag

- **Binds:** FR-20, SM-3.
- **Prevents:** que el baseline comparta caché, reranker o expansión con el GraphRAG y deje de ser un rival honesto. Un `if use_graph:` acaba compartiendo estado.
- **Rule:** `VectorOnlyRetriever` es una clase independiente que implementa el mismo puerto que `GraphRetriever`. No comparte estado. En preguntas Cruzadas se construye **sin** `RiskFilter`; en locales, con él.

### AD-14 — Configuración en un solo lugar

- **Binds:** `all`
- **Prevents:** que cada módulo lea `os.environ` con nombres y defaults distintos.
- **Rule:** un único objeto `Settings` en `domain/config.py`, poblado desde `.env` en el arranque. Ningún otro módulo lee `os.environ`. La clave de API nunca se registra en logs ni se serializa.

### AD-15 — El grafo se verifica al arrancar, no al usarse

- **Binds:** FR-9.
- **Prevents:** descubrir a mitad de la ingesta que `gds.leiden` no cargó porque falta `dbms.security.procedures.unrestricted`.
- **Rule:** al levantar, el sistema ejecuta `CALL gds.version()` y una `gds.leiden.stream` sobre un grafo de juguete de tres nodos. Si falla, aborta con el mensaje de configuración exacto que falta. Los constraints de unicidad de AD-8 se crean en el mismo arranque, de forma idempotente.

### AD-16 — `classify` es zero-shot sobre embeddings, sin coste de API

- **Binds:** FR-22, SM-4, SM-8.
- **Prevents:** que la clasificación de `risk_types` se convierta en un lote de LLM no presupuestado, y que se pliegue en la extracción (lo que rompería AD-5).
- **Rule:** `classify` asigna `risk_types` por similitud coseno del embedding bge-m3 del chunk —**el mismo que ya se calcula para Qdrant**— contra ocho embeddings prototipo de los tipos de riesgo. Un chunk supera el umbral para 0..n tipos; si supera cero, es `generic_rm`; el de mayor similitud es `primary_risk_type`. Los prototipos y el umbral viven en `seeds/risk_prototypes.yaml`. **Cero llamadas a la API**: la etapa corre en CPU y no toca la Batch API, así que el modelo de coste de ~$22 no cambia. La Carpeta de Origen aporta un prior (sesga el umbral hacia el tipo de su carpeta), pero el contenido decide.
- **Consecuencia medible:** `classify` es determinista dado el modelo de embeddings y los prototipos, así que reclasificar es gratis y reproducible. El umbral se calibra contra el Conjunto de Oro junto con el de FR-17.

---

## Convenciones de consistencia

| Aspecto | Convención |
|---|---|
| Nombres de entidad | `canonical_name` en inglés, tal como aparece en la literatura. Nunca traducido. Los alias en español viven en `aliases: string[]`. |
| Nombres de tipo de nodo | `PascalCase` (`RiskType`, `Concept`). Tipos de arista `SCREAMING_SNAKE` (`AMPLIFIES`, `DEFINED_IN`). |
| Identificadores | `chunk_id`: UUIDv5. `doc_id`: sha256 truncado a 16 hex. `cache_key`: sha256 hex completo. |
| Fechas | ISO-8601 con zona, en UTC. |
| Artefactos | `artifacts/{doc_id}/{etapa}.json`. Un fichero por etapa, nunca compartido. |
| Errores de ingesta | Se abortan en voz alta. **Ningún valor por defecto silencioso** sustituye a un dato ausente (ver AD-6). |
| Logs | El coste acumulado y el modelo usado se registran por chunk. La clave de API, jamás. |
| Mutación de estado | Solo `adapters/` escribe en Qdrant o Neo4j. `domain/` y `retrieval/` son de solo lectura sobre ellos. |

---

## Stack

Versiones verificadas contra la web o contra el entorno local en 2026-07-10.

| Componente | Versión | Nota |
|---|---|---|
| Python | 3.12.12 | El 3.14 global no tiene wheels de `torch`/`FlagEmbedding`. |
| Neo4j (servidor) | `2026.05` Community | Ver aviso de versionado abajo. |
| Neo4j GDS | `2026.05.0` | Par documentado como compatible. Community **incluye todos los algoritmos**. |
| Neo4j (driver Python) | `6.2.0` | Compatible con servidor 4.4, 5.x y 202x.x. |
| Qdrant | 1.x (imagen `qdrant/qdrant`) | |
| `qdrant-client` | 1.18.0 | |
| `anthropic` | 0.116.0 | |
| Modelos | `claude-opus-4-8` / `claude-sonnet-5` / `claude-haiku-4-5` | Enrutado por `math_intensity`. |
| Embeddings | `BAAI/bge-m3` vía `FlagEmbedding` | Multilingüe. CPU. |
| `sympy` + `antlr4-python3-runtime` | 1.14.0 + 4.11.0 | `parse_latex` verificado: `\frac` ≡ `\dfrac`. |
| `jsonschema` | 4.26.0 | |
| `ragas` + `langchain-anthropic` | — | **Solo en `eval/`** (AD-12). |
| MinerU + olmOCR | — | **Solo en Colab.** Requieren CUDA. |

> **Aviso de versionado (desvía del plan).** El plan decía «Neo4j 5». La matriz oficial da **una sola** versión de GDS para el linaje 5 (Neo4j 5.26 → GDS 2.13), y existe un issue conocido de GDS sobre Docker en 5.26.0. El versionado por calendario ofrece pares explícitamente emparejados. Se elige `2026.05` + GDS `2026.05.0`. `[ASSUMPTION: el par de calendario levanta limpio en Docker; AD-15 lo verifica en el arranque y aborta si no]`
>
> GDS exige además `NEO4J_dbms_security_procedures_unrestricted=gds.*` en el contenedor. Sin eso los procedimientos no cargan y el fallo aparece tarde.

---

## Semilla estructural

### Etapas de ingesta

```mermaid
flowchart LR
    A[PDF] -->|Colab, GPU| B[mineru]
    B --> C1[document.md]
    B --> C2[content_list.json]
    C2 --> D[pagemap]
    D --> E[page_index.json]
    C1 --> F[chunking]
    E --> F
    F --> G[chunks.json]
    G --> H[classify]
    H --> I[chunks_classified.json]
    I --> J[cost_gate]
    J -->|confirmado| K[graph_extract]
    K --> L[graph.json]
    I --> M[embed + upsert Qdrant]
    L --> N[upsert Neo4j]
    N --> O[communities]
```

`pagemap` y `classify` son etapas nuevas. `cost_gate` se atraviesa **antes** de cualquier llamada facturable.

### Entidades del grafo

```mermaid
erDiagram
    Document ||--o{ Chunk : "PART_OF"
    Chunk ||--o{ Concept : "DEFINED_IN"
    Chunk ||--o{ Formula : "DEFINED_IN"
    Chunk ||--o{ Model : "DEFINED_IN"
    Concept }o--|| RiskType : "MEASURES"
    Model }o--|| RiskType : "APPLIES_TO"
    RiskType ||--o{ RiskType : "AMPLIFIES / TRANSMITS_TO"
    Formula }o--|| Concept : "COMPUTES"
    Concept }o--o{ Concept : "INPUT_TO"
    Model }o--o{ Concept : "ASSUMES"
    Concept }o--|| Regulation : "GOVERNED_BY"
    Community ||--o{ Concept : "IN_COMMUNITY"
```

Las aristas `RiskType→RiskType` son **semilla curada**, bidireccionales entre `market` y `liquidity` (AD-9). Todas las demás las produce la extracción y llevan `chunk_id`.

### Recuperación

```mermaid
flowchart TD
    Q[Consulta] --> R{Router}
    R -->|local| L[Vector + expansión k-hop]
    R -->|global| G[Resúmenes de comunidad]
    R -->|cruzada| X[Recorrido de aristas, ambos sentidos]
    L --> RF[RiskFilter]
    G --> RF
    X -.renuncia explícita.-> RF
    RF --> Ctx[Contexto con procedencia]
```

`RiskFilter` está en el camino de **todos** los modos. En la Consulta Cruzada se le pasa una renuncia explícita; nunca se lo salta.

---

## Mapa capacidad → arquitectura

| FR | Dónde vive | AD que lo gobierna |
|---|---|---|
| FR-1, FR-2 | `adapters/anthropic/extractor.py` | AD-9, AD-10, AD-11 |
| FR-3, FR-24 | `pipeline/cost_gate.py` | AD-10, AD-11 |
| FR-4 | `adapters/cache/sqlite.py` | AD-7 |
| FR-5, FR-8 | `adapters/neo4j/upsert.py` | AD-8 |
| FR-6, FR-7 | `domain/ontology.py` + `seeds/risk_edges.yaml` | AD-9 |
| FR-9, FR-10 | `pipeline/communities.py` | AD-15 |
| FR-11, FR-23 | `domain/risk_filter.py` | **AD-4** |
| FR-12..FR-14 | `retrieval/` | AD-4, AD-13 |
| FR-15 | `domain/ontology.py` (`aliases`) | convención de nombres |
| FR-16, FR-17 | `webapp/` | AD-1 |
| FR-18..FR-20 | `eval/` | AD-12, AD-13 |
| FR-21 | `pipeline/pagemap.py` | **AD-6** |
| FR-22 | `pipeline/classify.py` + `seeds/risk_prototypes.yaml` | **AD-5, AD-16** |

---

## Diferido

Decisiones que este spine **no** toma, y por qué puede no tomarlas:

- **Umbral de confianza de FR-17.** Se calibra contra el Conjunto de Oro; no hay divergencia posible entre unidades.
- **Los prototipos y el umbral de `classify` (AD-16).** El *método* está fijado (zero-shot bge-m3); los textos prototipo de los ocho tipos y el umbral de similitud se calibran contra el Conjunto de Oro. Viven en `seeds/risk_prototypes.yaml`, versionado.
- **Profundidad `k` de la expansión del grafo.** Parámetro, no invariante.
- **Qué etiquetas de nodo se proyectan al grafo de Leiden (FR-9).** `Concept` seguro; `Model`, `Method`, `Formula`, `Instrument`, `Event` a decidir. Es un parámetro de la proyección de GDS, no una decisión de estructura — pero cámbialo y cambian las comunidades, así que **fíjalo antes de la primera detección y anótalo**. Por defecto: `Concept` + `Model` + `Method` (las entidades con relaciones ricas entre sí); `Formula`, `Instrument`, `Event` se excluyen del clustering pero siguen en el grafo.
- **Recuperación híbrida densa + dispersa.** Fuera del MVP. Cuando entre, obliga a recrear la colección de Qdrant con vectores nombrados; es una migración, no una decisión de spine.
- **Resolución de contradicciones entre documentos** (pregunta abierta 5 del PRD). No hay respuesta y no se inventa una.

## Preguntas abiertas

1. **El shape exacto de `content_list.json` de MinerU no está verificado en ejecución.** AD-6 depende de él. Se valida con Merton (22 páginas) antes de tocar el corpus.
2. **¿Sobrevive el par Neo4j 2026.05 + GDS 2026.05.0 a `docker compose up`?** AD-15 lo comprueba y aborta si no. El fallback es 5.26 + GDS 2.13.
3. **¿El reparto real de `math_intensity`?** No es una decisión de arquitectura, pero determina si el techo de coste del PRD aguanta.
