# Constitución — GraphRAG de Riesgos Financieros

Esta constitución fija los invariantes no negociables del proyecto. Se deriva de
`docs/architecture.md` (decisiones de arquitectura AD-1…AD-16), `docs/prd.md`
(requisitos FR-1…FR-24) y `docs/prd-addendum.md`. Todo spec, plan, tarea y código
producido después se revisa contra ella. Un principio en conflicto con estos
documentos fuente es una enmienda que hay que sustanciar, no un olvido que se
corrige en silencio.

## Principios núcleo

### I. Aislamiento por contenido, en un solo punto (NON-NEGOTIABLE)

El aislamiento entre tipos de riesgo es **semántico** —por el contenido del
Chunk— nunca por la carpeta de origen ni por el autor del libro. Sus tres reglas:

- **Un único punto de aplicación.** Existe un solo tipo `RiskFilter` en `domain/`
  que traduce una intención de aislamiento a un filtro de Qdrant y a una cláusula
  Cypher. Ningún adaptador construye su propio filtro sobre `risk_types`.
- **Sobrevive a la expansión del grafo.** Bajo aislamiento, la expansión k-hop
  solo recorre aristas cuya procedencia satisface el filtro. El aislamiento no se
  cuela por la puerta de atrás de la recuperación local.
- **Los tipos se infieren, no se copian.** Los `risk_types` de un Chunk se
  derivan de su contenido (similitud coseno bge-m3 zero-shot, AD-16), nunca de un
  argumento de línea de comandos propagado a todos los chunks del libro.

*Deriva de AD-4, AD-5, AD-16. Valida FR-11, FR-22, FR-23.*
*Verificación: una consulta sin renuncia explícita sobre un `RiskType` no devuelve
ni un solo Chunk —directo o alcanzado por expansión— que no lo incluya en sus
`risk_types`. Aserción automatizada, no inspección visual.*

### II. Procedencia obligatoria, sin excepciones (NON-NEGOTIABLE)

Toda Arista del Grafo lleva `chunk_id` y `doc_id` no nulos. No hay relación sin
la porción de Documento que la justifica.

- La misma relación afirmada por dos Chunks distintos son **dos Aristas**: la
  procedencia forma parte de la identidad (clave de `MERGE`: `(tipo, origen,
  destino, chunk_id)`).
- Las Aristas semilla curadas (`RiskType→RiskType`) llevan **procedencia
  sentinela determinista** (`doc_id="seed"`, `chunk_id=uuid5(seed::…)`), jamás un
  `chunk_id` inventado ad hoc.

*Deriva de AD-8. Valida FR-5.*
*Verificación: una aserción recorre el Grafo completo y falla si encuentra una
sola Arista sin procedencia. Cero excepciones.*

### III. Taxonomía cerrada y determinista en el borde de la API (NON-NEGOTIABLE)

La taxonomía la fija el proyecto, no el modelo.

- Los ocho `RiskType` y las Aristas `RiskType→RiskType` son **semilla
  determinista** sembrada a mano. El LLM nunca crea, renombra ni elimina un tipo
  de riesgo, ni propone aristas entre tipos de riesgo.
- La extracción se restringe con un JSON Schema pasado a `output_config.format`
  **en la llamada** a la API, no en un post-proceso que alguien pueda saltarse.
- La validación posterior contra `graph_node.schema.json` /
  `graph_edge.schema.json` (`additionalProperties: false`) es un **segundo
  cinturón**, no el primero.

*Deriva de AD-9. Valida FR-1, FR-6, FR-7.*

### IV. Fidelidad de datos: ningún valor por defecto silencioso (NON-NEGOTIABLE)

Un dato ausente se aborta en voz alta; nunca se sustituye por un default que
falle en silencio.

- **Paginación derivada.** Las páginas se derivan del `content_list.json` de
  MinerU. Si falta o no cubre el Documento, la ingesta **aborta con error**;
  jamás cae a `page = 1`. Menos del 5% de los Chunks de cualquier Documento pueden
  declarar `page_start = 1`.
- **Contrato progresivo.** El payload del Chunk se valida contra dos schemas:
  `chunk_partial.schema.json` (sin `risk_types`, tras `chunking`) y
  `chunk_metadata.schema.json` (con ellos, tras `classify`). La validación se
  cumple en cada borde, sin fingir que un chunk sin clasificar ya tiene tipo.
- **Fidelidad matemática.** Ninguna ecuación LaTeX se parte entre dos Chunks.

*Deriva de AD-3, AD-6. Valida FR-21, FR-8.*

### V. Compuerta de coste antes de gastar (NON-NEGOTIABLE)

Ningún lote se envía a la Batch API sin proyectar su coste y obtener confirmación.

- Antes de cada lote, `count_tokens` publica una proyección por modelo. Sin
  confirmación explícita (interactiva o `--yes`), el lote no se envía.
- El modo `--dry-run` **no puede** incurrir en gasto facturable. Es una aserción,
  no una intención.
- El prompt caching usa **TTL de 1 hora** (obligatorio en batch; el de 5 min
  expira en lotes largos). `custom_id == chunk_id`. Los resultados se persisten al
  llegar; un lote interrumpido se reanuda sin re-facturar.
- Tras el primer Documento la ejecución **se detiene** y presenta coste real vs
  proyectado antes de gastar el resto.

*Deriva de AD-10, AD-11. Valida FR-3, FR-24.*

## Restricciones de arquitectura

- **Hexagonal.** `domain/` no importa nada de infraestructura (`qdrant_client`,
  `neo4j`, `anthropic`, `langchain`). Un test de arquitectura recorre los imports
  y **falla el build** si se viola (AD-1).
- **Anticorrupción.** `langchain*` y `ragas` solo pueden importarse desde `eval/`.
  El resto del sistema llama a Claude por su SDK oficial (AD-12).
- **Configuración única.** Un solo objeto `Settings` en `domain/config.py` lee
  `.env`. Ningún otro módulo lee `os.environ` para credenciales o endpoints de
  proveedores/stores. La clave de API nunca se registra en logs ni se serializa,
  ni se copia jamás un `.env` dentro de una imagen Docker (AD-14).
- **Observabilidad desacoplada en bordes.** Los endpoints operativos HTTP
  (`/healthz`, `/readyz`, `/metrics`) viven exclusivamente en `webapp/` y la
  emisión de trazas JSON a `stdout` + métricas Prometheus vive detrás del puerto
  `Tracer` sin introducir SDKs de telemetría ni infraestructura en `domain/` (AD-1).
- **FinOps e Infraestructura Declarativa.** Todo recurso cloud en GCP se declara
  en Terraform modular con estado remoto bloqueado en GCS, autenticación OIDC sin
  llaves estáticas en GitHub, cómputo acotado a 1 clúster GKE Standard Zonal
  (`e2-standard-4` Spot, `max_node_count = 1`) e hidratación de datos por
  snapshots (sin re-ejecutar ingesta GPU/LLM en la nube), garantizando un techo
  duro facturable `< $20 USD` (`$0` bajo Free Trial) y destrucción reproducible
  (`terraform destroy`).
- **Escritura idempotente.** Toda escritura al grafo es `MERGE` sobre clave de
  negocio; ninguna unidad emite `CREATE` (AD-8). Reingerir un Documento deja el
  Grafo idéntico.
- **Baseline honesto.** El recuperador vectorial de comparación es un adaptador
  **separado** (`VectorOnlyRetriever`), no un flag del retriever del grafo, para
  no compartir estado y seguir siendo un rival capaz de ganar (AD-13).
- **Stack fijado** (verificado contra infra viva 2026-07-12): Python 3.12; Neo4j
  2026.05 Community + GDS 2026.05.0; Qdrant; `bge-m3` vía FlagEmbedding (CPU); modelos
  `claude-opus-4-8` / `claude-sonnet-5` / `claude-haiku-4-5` enrutados por
  `math_intensity`. MinerU + olmOCR solo en Colab (requieren CUDA).

## Flujo de desarrollo y compuertas de calidad

- **Verificar al arrancar, no al usar.** El grafo y sus procedimientos GDS se
  comprueban en el arranque (`gds.leiden` sobre un grafo de 3 nodos); si fallan,
  el proceso aborta con el mensaje de configuración exacto que falta (AD-15).
- **Una pasada con compuerta.** El corpus se procesa en una sola ejecución que se
  detiene tras el primer libro (Jorion) para convertir la estimación de coste en
  un número medido.
- **Evaluación de tres piezas.** El Conjunto de Oro es la verdad; RAGAS es el
  instrumento; el baseline vectorial **sin filtro** es la única prueba de que el
  Grafo aporta valor. SM-6 mide las Aristas Cruzadas *descubiertas por el LLM* —
  si sale baja, el Grafo no compra lo que la demo enseña.
- **Verificación de tecnología.** Toda tecnología, versión o comportamiento de API
  nombrado se verifica contra la web o contra el entorno antes de fijarlo. No se
  afirma de memoria. (Esta regla ya cazó dos defectos del código existente y una
  matriz de versiones de Neo4j incompatible.)

## Gobernanza

Esta constitución prevalece sobre cualquier práctica ad hoc. Sus principios
NON-NEGOTIABLE no se relajan para llegar antes: un principio que estorba es una
señal de que el diseño necesita revisión, no de que el principio sobra.

- Toda revisión de código o de spec verifica el cumplimiento de los cinco
  principios núcleo. Una violación es un bloqueo, no una nota.
- Una enmienda a esta constitución requiere: (a) el motivo escrito, (b) el AD o
  FR fuente que cambia, y (c) la propagación a los documentos dependientes
  (`docs/architecture.md`, `docs/prd.md`, specs y tareas derivadas). No se enmienda
  en silencio.
- La complejidad se justifica o se elimina. El diseño más simple que satisface los
  cinco principios gana.

**Versión**: 1.1.0 | **Ratificada**: 2026-07-11 | **Última enmienda**: 2026-12-10

> Enmienda 1.0.1 (2026-07-12): §Stack corrige Neo4j `2026.06`→`2026.05` (+ GDS
> `2026.05.0`). **Motivo:** el tag `2026.06` no existe en el registro; la última
> versión calendario publicada es `2026.05`. **Fuente:** verificación empírica
> de U2 (`docker compose up` + bootstrap AD-15, GDS operativo, `gds.leiden` en
> Community). **Propagación:** docs/architecture.md, plan.md, tasks.md, research.md.
>
> Enmienda 1.1.0 (2026-12-10): §Restricciones añade invariantes MLOps/Cloud para
> `002-gcp-mlops-deployment`: (1) prohibición de `.env` en capas Docker,
> (2) observabilidad (`/healthz`, `/readyz`, `/metrics`, logs JSON para Fluent Bit
> y métricas Prometheus) confinada a `webapp/` y adaptadores del puerto `Tracer`
> preservando `domain/` puro (AD-1), y (3) techo FinOps `< $20 USD` mediante
> Terraform modular con backend GCS, OIDC, GKE Zonal Spot e hidratación de
> snapshots offline (Principio V extendido a nube). **Propagación:**
> `specs/002-gcp-mlops-deployment/*`.
