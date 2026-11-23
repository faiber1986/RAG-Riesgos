# Checklist de calidad de requisitos: compuertas de la constitución

**Propósito**: validar que la especificación y el plan están escritos con la
claridad, completitud y consistencia suficientes para implementar sin ambigüedad
en las seis áreas de mayor riesgo. Son *unit tests del inglés/español*: prueban lo
que está **escrito** en spec/plan/architecture, no lo que hará el código.

**Creado**: 2026-07-11 · **Feature**: [spec.md](../spec.md) · **Profundidad**: compuerta formal pre-implementación

## Principio I — Aislamiento por contenido, en un solo punto

- [ ] CHK001 ¿Está definido de forma inequívoca *dónde* se aplica el aislamiento (un único `RiskFilter`) y prohibido que un adaptador construya su propio filtro? [Claridad, Constitución §I / AD-4]
- [ ] CHK002 ¿Especifica el requisito que el aislamiento debe cubrir **también** los chunks alcanzados por expansión k-hop, no solo la recuperación inicial? [Completitud, Spec §FR-23]
- [ ] CHK003 ¿Está cuantificado el criterio de éxito del aislamiento como aserción objetiva («ni un solo chunk de otro tipo»), no como inspección subjetiva? [Medibilidad, Spec §US1 Test / SM-?]
- [ ] CHK004 ¿Define el requisito cómo se **infieren** los `risk_types` de un chunk (contenido vía bge-m3) frente a cómo se prohíbe (propagar el argumento de carpeta)? [Claridad, Spec §FR-22 / AD-16]
- [ ] CHK005 ¿Está especificado el comportamiento de renuncia al aislamiento (`cross_risk=True` explícito) y que nunca ocurre por omisión? [Completitud, Spec §FR-11]
- [ ] CHK006 ¿El umbral de similitud que decide la pertenencia a un `risk_type` está definido o explícitamente diferido a calibración con trazabilidad? [Ambigüedad, seeds/risk_prototypes.yaml]

## Principio II — Procedencia obligatoria

- [ ] CHK007 ¿Está escrito que **toda** arista lleva `chunk_id` y `doc_id` no nulos, sin excepciones enumeradas? [Completitud, Spec §FR-5 / Constitución §II]
- [ ] CHK008 ¿Define el requisito la clave de identidad de una arista (`tipo, origen, destino, chunk_id`) de modo que la misma relación en dos chunks sean dos aristas? [Claridad, data-model.md §Aristas]
- [ ] CHK009 ¿Está especificada la procedencia **sentinela** de las aristas semilla (`doc_id="seed"`, `chunk_id=uuid5(seed::…)`) de forma determinista, no ad hoc? [Consistencia, Constitución §II / AD-8]
- [ ] CHK010 ¿Se define cómo se presenta la procedencia de una arista sentinela al usuario (fuente bibliográfica, no página) frente a una arista extraída (Documento+páginas)? [Cobertura, contracts/retriever.md §2]
- [ ] CHK011 ¿Es medible la métrica de procedencia (100% de aristas, cero excepciones) mediante una aserción que recorre el grafo? [Medibilidad, Spec §SM-5]

## Principio III — Taxonomía cerrada y determinista

- [ ] CHK012 ¿Especifica el requisito que el enum de los 8 `RiskType` se restringe **en la llamada** a la API (`output_config.format`), no en un post-proceso saltable? [Claridad, Constitución §III / AD-9]
- [ ] CHK013 ¿Está documentado que el LLM nunca crea/renombra/elimina un `RiskType` ni propone aristas `RiskType→RiskType`? [Completitud, Spec §FR-6, FR-7]
- [ ] CHK014 ¿El schema de extracción excluye explícitamente las aristas `RiskType→RiskType` de la salida válida del LLM (son semilla)? [Consistencia, contracts/graph_extraction.schema.json]
- [ ] CHK015 ¿Se define la validación posterior contra `graph_node/edge.schema.json` (`additionalProperties:false`) como **segundo** cinturón, distinto del primero? [Claridad, Constitución §III]
- [ ] CHK016 ¿Están enumerados de forma cerrada los 7 tipos de Entidad y los tipos de arista extraíbles, sin categorías «otras» ambiguas? [Completitud, spec §Key Entities / contracts]

## Principio IV — Ningún default silencioso

- [ ] CHK017 ¿Especifica el requisito que un `content_list.json` ausente o incompleto **aborta la ingesta**, y prohíbe explícitamente caer a `page=1`? [Claridad, Spec §FR-21 / AD-6]
- [ ] CHK018 ¿Está cuantificado el criterio de paginación correcta (<5% de chunks con `page_start=1`)? [Medibilidad, Spec §SM-7]
- [ ] CHK019 ¿Define el contrato progresivo los dos schemas distintos (`chunk_partial` sin `risk_types` tras chunking; `chunk_metadata` con ellos tras classify) y en qué borde se valida cada uno? [Consistencia, Constitución §IV / AD-3]
- [ ] CHK020 ¿Está especificado que ninguna ecuación LaTeX se parte entre dos chunks, y es esto verificable? [Completitud, Constitución §IV / L1 en tasks.md T020]
- [ ] CHK021 ¿Se define el comportamiento cuando una fórmula no parsea (forma canónica textual + marca), garantizando que nunca se descarta? [Cobertura, Spec §Edge Cases / FR-8]
- [ ] CHK022 ¿El shape real de `content_list.json` (incógnita U1) está marcado como verificación empírica previa, no asumido? [Suposición, research.md U1 / tasks.md T019]

## Principio V — Compuerta de coste antes de gastar

- [ ] CHK023 ¿Especifica el requisito que ningún lote se envía sin `count_tokens` + confirmación explícita (interactiva o `--yes`)? [Claridad, Spec §FR-3 / AD-10]
- [ ] CHK024 ¿Está definido que `--dry-run` **no puede** incurrir en gasto facturable, como aserción y no como intención? [Medibilidad, Constitución §V]
- [ ] CHK025 ¿Se especifica el TTL de caché de 1 hora (obligatorio en batch) y el porqué (el de 5 min expira en lotes largos)? [Completitud, Constitución §V / AD-10]
- [ ] CHK026 ¿Define el requisito que `custom_id == chunk_id` y que un lote interrumpido se reanuda sin re-facturar el trabajo ya pagado? [Consistencia, Spec §FR-24 / AD-11]
- [ ] CHK027 ¿Está especificada la compuerta tras el primer libro (Jorion): detener, presentar coste real vs proyectado y reparto medido de `math_intensity`? [Completitud, Spec §US3 / AD-11]
- [ ] CHK028 ¿La caché por contenido usa un hash semántico de la porción de ontología, no un `ontology_version` monótono? [Claridad, Constitución §V / AD-7 / FR-4]

## Consistencia transversal y trazabilidad

- [ ] CHK029 ¿Cada FR-1..FR-24 traza al menos a una tarea verificable de tasks.md? [Trazabilidad, tasks.md]
- [ ] CHK030 ¿Cada SM-1..SM-8 tiene una tarea que la mide o asevera (incluida SM-8 tras remediación)? [Cobertura, tasks.md T021/T039]
- [ ] CHK031 ¿Los identificadores FR-* y SM-* son idénticos entre prd.md, spec.md y tasks.md sin deriva? [Consistencia, spec.md §Requirements]
- [ ] CHK032 ¿Está definida la frontera de reutilización (qué se reutiliza sin tocar vs qué se **adapta**: `chunking.py`) sin ambigüedad? [Claridad, plan.md §Reutilización]
- [ ] CHK033 ¿La restricción de anticorrupción (langchain/ragas solo en `eval/`) está especificada de forma verificable por el test de arquitectura? [Medibilidad, Constitución §Restricciones / AD-1, AD-12]
- [ ] CHK034 ¿Las tres incógnitas empíricas (U1 shape, U2 Neo4j+GDS, U3 math_intensity) están marcadas como verificaciones pendientes, no como hechos asumidos? [Suposición, research.md]
- [ ] CHK035 ¿Está documentado que la clave de API nunca se registra en logs ni se serializa, como requisito y no como buena intención? [Completitud, Constitución §Restricciones / AD-14]
