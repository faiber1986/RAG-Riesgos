# Especificación de Feature: GraphRAG de Riesgos Financieros

**Feature Branch**: `001-graphrag-riesgos-financieros`

**Created**: 2026-07-11

**Status**: Draft

**Input**: Capa de grafo de conocimiento sobre el pipeline RAG de riesgos financieros existente.

**Fuente autoritativa**: esta especificación destila `docs/prd.md` (revisión 2). Los identificadores `FR-*` y `SM-*` se conservan idénticos a ese documento para trazabilidad. Para las consecuencias verificables completas de cada requisito, consúltese el PRD; aquí se recogen a nivel de capacidad. La constitución (`.specify/memory/constitution.md`) fija los cinco principios no negociables.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Elena verifica una definición antes del comité (Priority: P1)

Elena, analista de riesgo de crédito que no escribe código, tiene que defender un número de LGD ante un comité en dos horas. Pregunta en español «¿cómo se define Loss Given Default y qué modelos la estiman?» y necesita una respuesta que pueda **citar por página**, no una que suene bien pero no pueda verificar.

**Why this priority**: es la propuesta de valor mínima. Un sistema que responde con procedencia legible y verificable ya es útil por sí solo, aunque no haga nada cruzado. Sin esto, nada de lo demás importa.

**Independent Test**: se prueba consultando un concepto conocido y comprobando que la respuesta cita el Documento y el rango de páginas correctos, resaltando el texto de origen. Entrega valor sin necesidad de comunidades ni consultas cruzadas.

**Acceptance Scenarios**:

1. **Given** el corpus ingerido, **When** Elena pregunta en español por un concepto definido en el corpus, **Then** el sistema responde con la definición y cita el Documento y el rango de páginas real de cada fragmento de apoyo.
2. **Given** una pregunta cuya respuesta no está en el corpus, **When** ningún fragmento supera el umbral de confianza, **Then** el sistema declara «no encontré esto en el corpus» en vez de improvisar.

---

### User Story 2 — Marco cruza dos tipos de riesgo (Priority: P1)

Marco lleva la mesa de tesorería y sospecha que el estrés de mercado del trimestre le drenó liquidez, pero no sabe articular el mecanismo. Pregunta «¿cómo el riesgo de mercado amplifica el riesgo de liquidez?» y espera ver **el bucle completo**, no una flecha.

**Why this priority**: es la razón de ser del grafo. Un RAG vectorial no une textos que no se parecen entre sí pero cuyos conceptos sí se conectan. Es P1 junto con la Historia 1 porque es lo único que el grafo añade sobre el sistema que ya existe.

**Independent Test**: se prueba con las preguntas cruzadas del Conjunto de Oro, verificando que la respuesta devuelve fragmentos de **ambos** lados del corpus y nombra los mecanismos (espiral de márgenes, espiral de pérdidas, *fire sale*).

**Acceptance Scenarios**:

1. **Given** el grafo con las aristas cruzadas sembradas, **When** Marco pregunta por la relación entre mercado y liquidez, **Then** el sistema recorre las aristas en **ambos sentidos** y devuelve fragmentos de los dos lados, con los mecanismos nombrados.
2. **Given** dos tipos de riesgo sin arista directa entre ellos pero con entidades conectadas transitivamente, **When** Marco pregunta por su relación, **Then** el sistema encuentra el camino entre entidades antes de declarar que no hay relación.
3. **Given** dos tipos de riesgo que el corpus no relaciona de ninguna forma, **When** Marco pregunta, **Then** el sistema declara la ausencia de relación; no fabrica una.

---

### User Story 3 — Andrés ingiere el corpus sin que se dispare el gasto (Priority: P2)

Andrés opera la ingesta desde la terminal. Lanza el procesamiento de los trece libros y necesita que el coste sea **un número medido, no una apuesta**.

**Why this priority**: es P2 porque es una historia de operador, no de consumidor final, pero es un prerrequisito duro: sin ingesta controlada no hay corpus que consultar. La compuerta de coste protege contra una factura sorpresa.

**Independent Test**: se prueba lanzando el modo `--dry-run` (proyección de coste sin gasto) y verificando que la ejecución real se detiene tras el primer libro mostrando coste real vs proyectado.

**Acceptance Scenarios**:

1. **Given** el corpus preparado, **When** Andrés lanza la ingesta, **Then** el sistema proyecta el coste por modelo y no envía ningún lote sin confirmación explícita.
2. **Given** el primer libro procesado, **When** la ejecución alcanza la compuerta, **Then** se detiene y presenta entidades, aristas, coste real y coste proyectado del resto antes de continuar.
3. **Given** la ontología ajustada tras la compuerta, **When** Andrés relanza, **Then** solo se re-extraen los chunks cuya clave de caché cambió.

---

### Edge Cases

- **Corpus en inglés, consulta en español.** Los nombres de entidad se conservan en inglés (`canonical_name`); un campo de alias en español permite la búsqueda por nombre en ambos idiomas (FR-15).
- **Un chunk pertenece a varios tipos de riesgo.** La carpeta `Liquidez y ALM` produce chunks de `liquidity`, `alm` o ambos; el contrato admite cardinalidad ≥ 1 (FR-22).
- **Documentos que se contradicen.** El corpus abarca de Merton (1974) a Basilea III. La resolución de contradicciones queda **fuera del MVP** (pregunta abierta del PRD).
- **Fórmula que no parsea.** Se recurre a la forma canónica textual y se marca el nodo; un fallo de parseo nunca descarta la fórmula (FR-8).
- **Un libro aparece en dos carpetas.** El `doc_id` es el hash del PDF; sería el mismo Documento con priors de carpeta en conflicto. No contemplado en el MVP.

## Requirements *(mandatory)*

*IDs idénticos a `docs/prd.md`. A nivel de capacidad; consecuencias verificables completas en el PRD.*

### Extracción del grafo restringida por ontología

- **FR-1**: El sistema extrae Entidades y Aristas de un Chunk usando exclusivamente los tipos declarados en la Ontología cerrada.
- **FR-2**: El sistema selecciona el modelo de extracción según la intensidad matemática del Chunk.
- **FR-3**: El sistema no envía ningún lote de extracción sin proyectar su coste y obtener confirmación.
- **FR-4**: Re-ejecutar la extracción solo cuesta el delta real (caché por contenido).
- **FR-5**: Ninguna Arista existe sin procedencia (`chunk_id`, `doc_id`).

### Ontología y taxonomía determinista

- **FR-6**: Los ocho Tipos de Riesgo se crean por semilla, no por extracción.
- **FR-7**: Las Aristas cruzadas entre Tipos de Riesgo se siembran con dirección, mecanismo y fuente, **incluyendo los bucles bidireccionales** mercado↔liquidez.
- **FR-8**: Las fórmulas LaTeX son Entidades deduplicadas por forma canónica; dos fórmulas distintas nunca colapsan.

### Comunidades y síntesis

- **FR-9**: El sistema particiona el Grafo en Comunidades jerárquicas de forma reproducible.
- **FR-10**: Cada Comunidad tiene un resumen y un Tipo de Riesgo dominante.

### Recuperación

- **FR-11**: El aislamiento por Tipo de Riesgo está activo por defecto; renunciar a él requiere un parámetro explícito.
- **FR-12**: Búsqueda local: recupera fragmentos por similitud, los ancla a sus Entidades y expande por el Grafo, citando la procedencia.
- **FR-13**: Búsqueda global: responde preguntas temáticas a partir de resúmenes de Comunidad.
- **FR-14**: Consulta cruzada bidireccional que recorre aristas en ambos sentidos y busca caminos transitivos antes de declarar ausencia de relación.
- **FR-15**: Consulta en español sobre corpus en inglés, con nombres canónicos en inglés y alias en español.

### Interfaz de consulta

- **FR-16**: Un analista no técnico formula preguntas en lenguaje natural sin instalar nada ni escribir código.
- **FR-17**: Cada respuesta muestra su procedencia en términos legibles (Documento + páginas), y declara cuándo no encontró la respuesta.

### Evaluación

- **FR-18**: Existe un Conjunto de Oro de ≥ 20 preguntas con respuesta y página conocidas, cubriendo los tres modos.
- **FR-19**: El sistema mide fidelidad y calidad de recuperación de forma reproducible.
- **FR-20**: El Grafo se compara contra un baseline vectorial **capaz de ganar** (sin filtro obligatorio en preguntas cruzadas).

### Integridad de los datos de origen

- **FR-21**: Cada Chunk conoce las páginas reales del PDF de las que proviene; un mapeo ausente aborta la ingesta.
- **FR-22**: Un Chunk declara los Tipos de Riesgo que su contenido cubre (`risk_types[]`), no los de la carpeta de su libro.
- **FR-23**: El aislamiento sobrevive a la expansión por el Grafo.
- **FR-24**: Un fallo a mitad de lote no pierde ni re-factura el trabajo ya pagado.

### Key Entities

- **Chunk**: fragmento de un Documento con identidad determinista, páginas reales y `risk_types[]`. Unidad mínima de procedencia.
- **Documento**: uno de los trece libros. Incluye un Documento sentinela (`seed`) para las aristas curadas.
- **Tipo de Riesgo**: una de las ocho categorías canónicas. Semilla determinista.
- **Entidad**: `Concept`, `Model`, `Method`, `Regulation`, `Instrument`, `Event`, `Formula`.
- **Arista**: relación tipada y dirigida entre nodos, con procedencia obligatoria.
- **Comunidad**: agrupación de Entidades con resumen y Tipo de Riesgo dominante.

## Success Criteria *(mandatory)*

*IDs idénticos a `docs/prd.md`. Tecnológicamente agnósticos y medibles.*

### Measurable Outcomes

- **SM-1** (primaria): sobre las preguntas cruzadas del Conjunto de Oro, el sistema devuelve fragmentos de ambos Tipos de Riesgo implicados en ≥ 90% de los casos.
- **SM-2** (primaria): fidelidad ≥ 0,90 sobre el Conjunto de Oro completo. Una respuesta que inventa es peor que una que se rinde.
- **SM-3** (primaria): en preguntas cruzadas, la calidad de recuperación del GraphRAG supera al baseline vectorial sin filtro en ≥ 0,15 absolutos.
- **SM-6** (primaria): al menos el 30% de las aristas que participan en respuestas cruzadas correctas son aristas **descubiertas por el LLM** entre entidades, no las sembradas a mano.
- **SM-4** (secundaria): coste real total de la ingesta ≤ techo blando (~$25).
- **SM-5** (secundaria): 100% de las Aristas tienen procedencia. Cero excepciones.
- **SM-7** (secundaria): menos del 5% de los Chunks de cualquier Documento declaran `page_start = 1`.
- **SM-8** (secundaria): menos del 40% de los Chunks del corpus son `generic_rm`.

### Contra-métricas (no optimizar)

- **SM-C1**: no perseguir precisión de recuperación a costa de exhaustividad — omitir el chunk que contenía la relación cruzada es fallar en lo único que el producto añade.
- **SM-C2**: un grafo más denso no es mejor; la extracción restringida existe para producir menos aristas y mejores.
- **SM-C3**: no optimizar la tasa de respuesta. «No encontré esto en el corpus» es una respuesta correcta y deseable.

## Assumptions

- Los usuarios finales son analistas de riesgo no técnicos; el operador de ingesta trabaja desde terminal (del PRD).
- El corpus está en inglés y las consultas en español; la recuperación densa cruza idiomas sin trabajo adicional. *Sin medir — se valida en el Conjunto de Oro (FR-15).*
- 20 preguntas de oro bastan para detectar regresiones; probablemente no para comparar configuraciones finas (FR-18).
- El techo de coste descansa sobre un reparto de intensidad matemática (60/25/15) no medido. La compuerta tras el primer libro lo convierte en dato (SM-4).
- El sistema construye sobre `rag_risk_pipeline` existente (chunking, embeddings bge-m3, Qdrant) y lo extiende; no lo reescribe.
- MVP monousuario, sin autenticación, sin historial; la ingesta no se opera desde la interfaz (del PRD, fuera de alcance).
