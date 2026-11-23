# Brief de investigación técnica — GraphRAG sobre corpus de riesgo financiero

**Fecha:** 2026-07-10
**Autor:** Mary (BMad Business Analyst) para Andrés
**Tipo:** Investigación técnica
**Workflow:** `bmad-technical-research` v6.10.0

---

## Resumen ejecutivo

Las cuatro preguntas de investigación quedan resueltas, y una de ellas **corrige el diseño previo**:

1. **No adoptar Microsoft GraphRAG ni LightRAG como paquetes.** Ambos imponen su propio chunking y persistencia. Tomamos sus *ideas* (comunidades Leiden, búsqueda local vs global) y las construimos sobre el pipeline existente.
2. **La extracción restringida por ontología está respaldada por evidencia**, no solo por intuición. En dominios profesionales, la extracción sin esquema produce «tasas bajas de reconocimiento de entidades, semántica difusa y ruido excesivo».
3. **`gds.leiden` SÍ está en Neo4j GDS Community Edition.** El riesgo que el plan marcaba como «verificar» queda cerrado. No hacen falta dependencias nativas de Python en Windows.
4. **La espiral de liquidez es bidireccional y mutuamente reforzante.** El plan sembraba `market → AMPLIFIES → liquidity` como arista unidireccional. Eso contradice la literatura fundacional. **Corrección requerida.**

---

## 1. Análisis del stack: MS GraphRAG vs LightRAG vs ontología cerrada

### Coste de indexación

| Enfoque | Coste por 1M tokens | Sobre nuestro corpus (~3-4M tokens) |
|---|---|---|
| Microsoft GraphRAG | $20–40 (con GPT-4o) | **$60–160** |
| LightRAG | ~$0.50 | ~$2 |
| **Nuestro diseño** (Batch + caching + enrutado) | — | **~$22** |

La cifra de MS GraphRAG viene de comparativas publicadas ([CallSphere, 2026](https://callsphere.ai/blog/vw6g-microsoft-graphrag-knowledge-graph-2026)); las alternativas de 2026 «recortan los costes de indexación entre 50× y 6.000×». Nuestro diseño no es tan barato como LightRAG porque paga Opus 4.8 en los chunks matemáticamente densos — un gasto deliberado, no un descuido.

### Actualización incremental: el argumento decisivo

Es el hallazgo más consecuente sobre MS GraphRAG:

> «Para incorporar datos nuevos a índices de grafo existentes en GraphRAG, hay que reconstruir el KG completo también para los datos previos, lo cual es un enfoque ineficiente.» — [Towards AI](https://towardsai.com/p/machine-learning/lightrag-and-graphrag-the-new-area-of-rag-applications-2)

LightRAG, en cambio, «solo actualiza el grafo existente y no lo recrea desde cero».

Para un corpus donde la ontología se va a refinar tras la compuerta del primer libro, reconstruir todo en cada iteración es inaceptable. **La caché direccionada por contenido de nuestro diseño (`sha256(chunk + ontology_version + model_id)`) nos da la propiedad de LightRAG sin adoptar LightRAG.**

### Por qué ninguno de los dos, como paquete

Ambos frameworks imponen dos cosas que este proyecto ya resolvió mejor:

- **Chunking propio.** Nuestro `chunking.py` no parte ecuaciones ni tablas y hereda `section_path`. Un chunker genérico partiría una derivación de Merton por la mitad.
- **Persistencia propia.** MS GraphRAG persiste en Parquet. Perderíamos el aislamiento por `risk_type` que hoy vive como índice de payload en Qdrant.

**Decisión:** construir la capa de grafo *encima* del pipeline. Adoptar de MS GraphRAG las dos ideas que sí valen: **comunidades jerárquicas por Leiden** y la distinción **búsqueda local vs global**.

---

## 2. Extracción restringida por ontología: la evidencia

La pregunta era si un esquema cerrado reduce ruido frente a extracción abierta. La respuesta es sí, y es cuantificada.

**El problema con la extracción sin esquema**, precisamente en nuestros dominios:

> «La mayoría de los métodos existentes usan extracción "Schema-Free", que en campos profesionales como medicina o **finanzas** conduce a tasas bajas de reconocimiento de entidades, semántica difusa y ruido excesivo.» — [TextMine / OntoKG](https://arxiv.org/pdf/2604.02618)

**La ontología como contrato semántico**, no como sugerencia:

> «En lugar de tratar el modelo de lenguaje como un extractor sin restricciones, sistemas como OntoMetric usan ontologías como un *contrato semántico* que gobierna qué entidades pueden producirse, cómo pueden relacionarse, y qué restricciones estructurales deben satisfacerse.» — [OntoMetric](https://arxiv.org/pdf/2512.01289)

**La evidencia a escala** viene de Apple:

> ODKE+ «genera dinámicamente fragmentos de ontología adaptados a cada tipo de entidad para alinear las extracciones con las restricciones del esquema», procesando **más de 9 millones de páginas de Wikipedia** e ingiriendo **19 millones de hechos de alta confianza con 98,8% de precisión** sobre 195 predicados. — [Apple ML Research](https://machinelearning.apple.com/research/odke)

### Implicación para el diseño

Tres decisiones del plan quedan validadas:

1. **`schema/risk_ontology.yaml` con tipos de nodo y arista cerrados.** El LLM elige *dentro* del vocabulario, no lo inventa.
2. **`output_config.format` con JSON Schema** en cada llamada de extracción. El contrato se aplica en el borde de la API, no en post-proceso.
3. **La taxonomía de `RiskType` como semilla determinista.** Los 8 valores del enum de `chunk_metadata.schema.json` son la fuente de verdad. El LLM enriquece con `Concept`, `Model`, `Formula`; nunca añade tipos de riesgo.

---

## 3. Comunidades y búsqueda: `gds.leiden` en Community Edition

**Pregunta cerrada. Está disponible.** La documentación de Neo4j es inequívoca:

> Community Edition «**Includes all algorithms.**» Sus limitaciones son: «limita la concurrencia a un máximo de 4 núcleos de CPU» y «limita la capacidad del catálogo de modelos a 3 modelos». — [Neo4j GDS Introduction](https://neo4j.com/docs/graph-data-science/current/introduction/)

La [página del algoritmo Leiden](https://neo4j.com/docs/graph-data-science/current/algorithms/leiden/) no lleva ningún distintivo de edición, ni etiqueta alpha/beta. Expone los cuatro modos: `gds.leiden.stream`, `.stats`, `.mutate`, `.write`.

### Consecuencias

- **El fallback a `leidenalg` + `python-igraph` se descarta.** Cero dependencias nativas de Python en Windows.
- **El límite de 4 núcleos es irrelevante aquí.** Leiden sobre un grafo de conceptos de escala miles-de-nodos corre en segundos. Ese límite muerde en grafos de millones de aristas.
- **`gds.leiden.write` escribe `communityId` directamente como propiedad de nodo**, que es exactamente lo que la Fase C5 necesita.

**Corrección menor al plan:** el paso «verificar disponibilidad de `gds.leiden`; si no, fallback a `leidenalg`» puede eliminarse. Ya está verificado.

---

## 4. Interconexión de riesgos: **el plan estaba mal**

Aquí está el hallazgo que cambia el diseño.

### El plan sembraba una arista unidireccional

> «mercado→liquidez por espirales de financiación»

### La literatura dice que es un bucle

La referencia fundacional es **Brunnermeier & Pedersen, "Market Liquidity and Funding Liquidity"**, *Review of Financial Studies* 22(6), 2009 ([NBER WP 12939](https://www.nber.org/system/files/working_papers/w12939/w12939.pdf), [versión Princeton](https://www.princeton.edu/~markus/research/papers/liquidity.pdf)). Su tesis central:

> «La financiación de los traders afecta, y es afectada por, la liquidez de mercado de forma no trivial, haciendo que los shocks de liquidez de mercado y de financiación sean **mutuamente reforzantes** y capaces de conducir a espirales de liquidez.»

El BCE lo confirma: «la interacción entre liquidez de mercado y liquidez de financiación es clave, ya que estas dos dimensiones **pueden reforzarse mutuamente** de forma que generan espirales de liquidez» ([ECB Financial Stability Review, 2023](https://www.ecb.europa.eu/press/financial-stability-publications/fsr/special/html/ecb.fsrart202305_01~830184261b.en.html)).

Y el mecanismo tiene dos ramas nombradas — **espiral de márgenes** y **espiral de pérdidas** — más el canal de *fire sales*: «las ventas forzadas crean incentivos para acaparar liquidez, lo que puede inducir otra ola de ventas, activando una espiral de liquidez» ([PLOS One / Entangling Credit and Funding Shocks](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0161642)).

### Corrección requerida a la ontología

`AMPLIFIES` entre `market` y `liquidity` **debe sembrarse en ambas direcciones**, cada una con su propiedad `mechanism` distinta. Modelarlo como una sola arista `market → liquidity` es factualmente incorrecto y haría que la consulta de validación del plan devolviera media respuesta.

Semilla determinista propuesta:

| Origen | Arista | Destino | `mechanism` | Fuente |
|---|---|---|---|---|
| `market` | `AMPLIFIES` | `liquidity` | `margin_spiral` | Brunnermeier & Pedersen 2009 |
| `market` | `AMPLIFIES` | `liquidity` | `loss_spiral` | Brunnermeier & Pedersen 2009 |
| `liquidity` | `AMPLIFIES` | `market` | `fire_sale` | Brunnermeier & Pedersen 2009; PLOS One 2016 |
| `credit` | `AMPLIFIES` | `counterparty` | `wrong_way_risk` | BIS / Basel III |
| `counterparty` | `TRANSMITS_TO` | `credit` | `default_contagion` | BIS |
| `operational` | `TRANSMITS_TO` | `legal` | `conduct_failure` | Basilea, principios de riesgo operativo |

### Wrong-way risk, anclado

La definición regulatoria es precisa:

> Wrong-way risk es el caso «donde **la exposición aumenta cuando la calidad crediticia de la contraparte se deteriora**» — correlación positiva entre el default de la contraparte y la exposición. — [BIS, Counterparty credit risk in Basel III](https://www.bis.org/fsi/fsisummaries/ccr_in_b3.htm)

Dato útil para el nodo `Regulation`: el factor alfa de 1,4 de SA-CCR fue fijado por el Comité de Basilea en 2005 **para dar cuenta del wrong-way risk general** ([GARP](https://www.garp.org/hubfs/Whitepapers/a1Z1W0000054x9fUAA.pdf)).

Esto valida que el corpus contiene las dos mitades: *Basel III LCR* y *Matz & Neu* cubren liquidez; *Jorion* y *RiskMetrics* cubren mercado. La consulta cruzada de validación debe recorrer aristas en ambos sentidos.

---

## Decisiones que este brief cierra

| # | Decisión | Estado |
|---|---|---|
| 1 | No adoptar MS GraphRAG ni LightRAG como paquete; construir sobre el pipeline propio | **Confirmado** |
| 2 | Adoptar de ellos: comunidades Leiden + búsqueda local/global | **Confirmado** |
| 3 | Extracción restringida por ontología cerrada vía JSON Schema | **Confirmado por evidencia** |
| 4 | `RiskType` como semilla determinista | **Confirmado** |
| 5 | `gds.leiden` en GDS Community | **Verificado — sin fallback necesario** |
| 6 | Caché direccionada por contenido como sustituto del incremental de LightRAG | **Confirmado** |
| 7 | Aristas `AMPLIFIES` bidireccionales entre `market` y `liquidity` | **CORRECCIÓN al plan** |

## Riesgos abiertos que hereda la arquitectura

- **Umbral de caché de prompt.** Opus 4.8 y Haiku 4.5 exigen un prefijo de ≥4.096 tokens para cachear. Si la ontología queda por debajo, no cachea *y no da error*. Debe verificarse con `count_tokens`.
- **Reparto real de `math_intensity`.** La estimación de coste asume 60/25/15. Es una hipótesis, no una medición. La compuerta tras el primer libro existe para convertirla en dato.
- **Precisión de la extracción sobre matemática densa.** ODKE+ logra 98,8% sobre predicados de Wikipedia. Fórmulas de cópulas no son predicados de Wikipedia. Esperar peor rendimiento y medirlo.

---

## Fuentes

- [Neo4j GDS — Introduction (ediciones y límites)](https://neo4j.com/docs/graph-data-science/current/introduction/)
- [Neo4j GDS — Leiden algorithm](https://neo4j.com/docs/graph-data-science/current/algorithms/leiden/)
- [Brunnermeier & Pedersen — Market Liquidity and Funding Liquidity (NBER WP 12939)](https://www.nber.org/system/files/working_papers/w12939/w12939.pdf)
- [ECB Financial Stability Review — Gauging the interplay between market liquidity and funding liquidity](https://www.ecb.europa.eu/press/financial-stability-publications/fsr/special/html/ecb.fsrart202305_01~830184261b.en.html)
- [PLOS One — Entangling Credit and Funding Shocks in Interbank Markets](https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0161642)
- [BIS — Counterparty credit risk in Basel III (Executive Summary)](https://www.bis.org/fsi/fsisummaries/ccr_in_b3.htm)
- [GARP — Wrong-way Risk: Regulatory Aspects and Computational Methods](https://www.garp.org/hubfs/Whitepapers/a1Z1W0000054x9fUAA.pdf)
- [Apple ML Research — ODKE+: Ontology-Guided Open-Domain Knowledge Extraction with LLMs](https://machinelearning.apple.com/research/odke)
- [OntoMetric — An Ontology-Driven LLM-Assisted Framework (arXiv 2512.01289)](https://arxiv.org/pdf/2512.01289)
- [OntoKG — Ontology-Oriented Knowledge Graph Construction (arXiv 2604.02618)](https://arxiv.org/pdf/2604.02618)
- [Towards AI — LightRAG and GraphRAG: The New Area of RAG Applications](https://towardsai.com/p/machine-learning/lightrag-and-graphrag-the-new-area-of-rag-applications-2)
- [CallSphere — GraphRAG and LightRAG in 2026](https://callsphere.ai/blog/vw6g-microsoft-graphrag-knowledge-graph-2026)
