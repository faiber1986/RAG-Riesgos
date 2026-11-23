---
title: GraphRAG de Riesgos Financieros
status: draft
created: 2026-07-10
updated: 2026-07-10
revision: 2
---

# PRD: GraphRAG de Riesgos Financieros

> **Revisión 2.** Este documento pasó una compuerta de revisión con tres revisores (rúbrica, adversarial, casos límite). El revisor adversarial encontró **dos defectos críticos en el código existente** sobre el que la revisión 1 afirmaba propiedades que no tiene. Ambos están verificados contra el fuente y corregidos aquí: la paginación (FR-21) y la granularidad de `risk_type` (FR-22). Los hallazgos completos viven en `_bmad-output/planning-artifacts/prds/prd-graphrag-riesgos-2026-07-10/review-*.md`.

## 0. Propósito del documento

Este PRD es para el arquitecto y el desarrollador que van a construir la capa de grafo sobre el pipeline RAG existente, y para Andrés como responsable del producto. Está anclado en un glosario: los requisitos funcionales, los user journeys y las métricas usan esos términos literalmente, sin sinónimos. Las features agrupan FRs numerados globalmente (FR-1 … FR-20) para que la arquitectura y las historias puedan referenciarlos aunque las features se reorganicen. Donde inferí sin confirmar, hay una etiqueta `[ASSUMPTION]` inline, indexada en §9.

Construye sobre dos documentos que no duplica:

- **`docs/research-brief.md`** — investigación técnica del analyst. Contiene una corrección factual al diseño previo (§4.2, FR-7) y cierra la disponibilidad de `gds.leiden`.
- **`rag_risk_pipeline/schema/chunk_metadata.schema.json`** — el contrato de chunk existente. Su enum `risk_type` es la fuente de verdad de la taxonomía.

Las decisiones de tecnología (Neo4j, Qdrant, Claude API) están fijadas fuera de este documento; el PRD habla de capacidades, no de implementación. El razonamiento técnico vive en `addendum.md`.

---

## 1. Visión

Hay 5.150 páginas de conocimiento sobre riesgo financiero repartidas en trece libros, y hoy solo se pueden consultar de una forma: buscando texto parecido. Un analista que pregunta «¿qué es el Expected Shortfall?» obtiene los párrafos de Jorion que hablan de eso. Funciona.

Lo que no funciona es la pregunta que de verdad importa en gestión de riesgos: **«¿cómo se conectan?»** El riesgo de mercado y el de liquidez se retroalimentan en espirales de márgenes y ventas forzadas. El riesgo de crédito y el de contraparte se enredan por *wrong-way risk*. Esas relaciones están escritas en los libros — Brunnermeier en un lado, Basilea en el otro — pero ningún sistema de búsqueda por similitud las va a unir, porque los textos que las describen no se parecen entre sí. Se parecen sus *conceptos*.

Este producto construye un grafo de conocimiento sobre el corpus: conceptos, modelos, fórmulas y regulaciones como nodos; sus relaciones como aristas tipadas y trazables hasta la página que las justifica. Conserva el aislamiento por tipo de riesgo que el sistema actual garantiza, y añade lo que le falta: la capacidad de cruzarlo deliberadamente, cuando la pregunta lo pide. Un analista de riesgos podrá preguntar cómo el riesgo de mercado amplifica el de liquidez y recibir una respuesta que cita a Jorion *y* a Matz & Neu, recorriendo el camino que los une.

---

## 2. Usuario objetivo

### 2.1 Jobs To Be Done

- **Funcional:** entender un concepto de riesgo con su definición formal, su fórmula y la fuente exacta donde se define.
- **Funcional:** descubrir cómo un tipo de riesgo afecta a otro, con el mecanismo nombrado y la evidencia bibliográfica detrás.
- **Funcional:** localizar qué modelos aplican a un tipo de riesgo, qué supuestos hacen, y qué regulación los gobierna.
- **Social:** citar una fuente concreta (libro, página) al defender una posición ante un comité de riesgos, sin haber leído las 5.150 páginas.
- **Emocional:** confiar en que la respuesta no está inventada. Un analista que no puede verificar una cita, no la usa.
- **Contextual:** trabajar en español sobre una literatura escrita íntegramente en inglés.

### 2.2 No-usuarios (v1)

- Cualquiera que necesite acceso concurrente o autenticado. El MVP es monousuario y sin sesión.
- Consumidores de una API pública. El retriever es una librería interna, no un servicio expuesto.
- Usuarios que necesiten cargar sus propios documentos por la interfaz. La ingesta es un proceso operado desde línea de comandos.

### 2.3 User Journeys clave

- **UJ-1. Elena verifica una definición antes del comité.**
  Elena es analista de riesgo de crédito, no escribe código, y en dos horas tiene que defender un número de LGD ante el comité. Abre la interfaz de consulta sin autenticarse, escribe en español «¿cómo se define Loss Given Default y qué modelos la estiman?». El sistema responde con la definición, y debajo muestra los tres fragmentos que la respaldan: *Lando, Credit Risk Modeling, p. 112*, con el texto exacto resaltado. Ve también que el nodo `Loss Given Default` está conectado por `INPUT_TO` a `Expected Loss`. Copia la cita con la página. **Climax:** puede señalar la página en el comité. **Resolución:** cierra la pestaña; no necesitó abrir el PDF. **Edge case:** si ningún fragmento supera el umbral de confianza, el sistema dice «no encontré esto en el corpus» en vez de improvisar una respuesta.

- **UJ-2. Marco cruza dos tipos de riesgo.**
  Marco lleva la mesa de tesorería y sospecha que el estrés de mercado del último trimestre le drenó liquidez, pero no sabe articular el mecanismo. Pregunta «¿cómo el riesgo de mercado amplifica el riesgo de liquidez?». El sistema **no** filtra por un solo tipo de riesgo: reconoce que la pregunta es cruzada, recorre las aristas `AMPLIFIES` entre los nodos `market` y `liquidity` **en ambos sentidos**, y devuelve tres mecanismos nombrados — espiral de márgenes, espiral de pérdidas, *fire sale* — cada uno con los fragmentos de *Jorion* (lado mercado) y de *Matz & Neu* / *Basel III LCR* (lado liquidez). **Climax:** ve que la relación es un bucle, no una flecha. **Resolución:** entiende por qué el drenaje se aceleró. **Edge case:** si pregunta por un cruce que el corpus no documenta, el sistema muestra los nodos aislados y declara que no hay arista entre ellos, en vez de fabricar una.

- **UJ-3. Andrés ingiere el corpus sin que se le dispare el gasto.**
  Andrés opera la ingesta desde la terminal. Lanza el procesamiento de los trece libros. El sistema proyecta el coste antes de enviar nada y pide confirmación. Tras terminar el primer libro se detiene solo y le muestra: entidades extraídas, aristas creadas, coste real gastado, coste proyectado del resto. Revisa una muestra de relaciones, ve que la ontología está capturando lo que debe, y aprueba. **Climax:** el gasto es un número medido, no una apuesta. **Resolución:** los doce libros restantes corren sin supervisión. **Edge case:** si la muestra revela relaciones ruidosas, ajusta la ontología y relanza; la caché conserva lo que no cambió y solo se re-extrae el delta.

---

## 3. Glosario

- **Chunk** — Fragmento de texto de un Documento, delimitado sin partir ecuaciones ni tablas. Tiene `chunk_id` determinista, rango de páginas real (ver FR-21) y `section_path`. Unidad mínima de procedencia.
- **Documento** — Uno de los trece libros del Corpus. Tiene `doc_id` estable.
- **Corpus** — Los trece Documentos, ~5.150 páginas, íntegramente en inglés.
- **Tipo de Riesgo (`RiskType`)** — Una de las ocho categorías canónicas: `market`, `credit`, `liquidity`, `operational`, `alm`, `counterparty`, `legal`, `generic_rm`. El *conjunto* está definido en `chunk_metadata.schema.json` y no se amplía. La *asignación* de Tipos de Riesgo a un Chunk sí se infiere (FR-22).
- **Tipos de Riesgo del Chunk (`risk_types`)** — Lista de Tipos de Riesgo que un Chunk cubre por su contenido. Un capítulo sobre VaR dentro de un libro general es `["market"]`, no `["generic_rm"]`. Cardinalidad 1..n. Uno de ellos es el `primary_risk_type`.
- **Carpeta de Origen** — La carpeta del Corpus donde vive un Documento. Aporta un *prior* para la clasificación, no la verdad.
- **Ontología** — El vocabulario cerrado de tipos de nodo y tipos de arista que la Extracción puede producir. Versionada.
- **Entidad** — Nodo del Grafo que no es estructural: `Concept`, `Model`, `Method`, `Regulation`, `Instrument`, `Event`, `Formula`.
- **Arista** — Relación tipada y dirigida entre dos nodos. Toda Arista lleva `chunk_id` y `doc_id`.
- **Procedencia** — El par (`chunk_id`, `doc_id`) que ancla una Arista o Entidad a la porción de Documento que la justifica. Sin Procedencia no hay Arista.
- **Grafo** — El conjunto de Entidades, nodos estructurales, `RiskType` y Aristas.
- **Comunidad** — Agrupación de Entidades detectada por Leiden sobre el Grafo, con un resumen generado y un `RiskType` dominante.
- **Extracción** — El proceso de derivar Entidades y Aristas de un Chunk, restringido por la Ontología.
- **Intensidad Matemática (`math_intensity`)** — Clasificación por Chunk en `high` / `medium` / `low`, calculada a partir de la densidad de LaTeX. Ya existe en el pipeline y sí es por Chunk.
- **Compuerta de Coste** — Punto de control obligatorio que proyecta el gasto de un lote de Extracción y exige confirmación antes de enviarlo.
- **Aislamiento** — Propiedad por la cual una consulta solo devuelve Chunks cuyos `risk_types` incluyen el Tipo de Riesgo declarado, salvo renuncia explícita. **El Aislamiento es semántico, por contenido del Chunk — no por Carpeta de Origen ni por autor.**
- **Consulta Cruzada** — Consulta que renuncia al Aislamiento de forma explícita para recorrer Aristas entre distintos `RiskType`.
- **Arista Cruzada Descubierta** — Arista entre dos Entidades cuyos `primary_risk_type` difieren, producida por la Extracción y no sembrada a mano. Es la unidad de medida del valor que aporta el LLM (SM-6).
- **Conjunto de Oro** — Colección de preguntas con respuesta y página conocidas, usada como verdad de referencia en la evaluación. Término único; no se dice «preguntas de oro».

---

## 4. Features

### 4.1 Extracción del grafo restringida por ontología

**Descripción.** La Extracción convierte cada Chunk en Entidades y Aristas. No es libre: el modelo elige dentro del vocabulario de la Ontología y devuelve JSON conforme a un esquema. La evidencia lo respalda — la extracción sin esquema, en finanzas, produce ruido excesivo y semántica difusa (ver `research-brief.md` §2). Realiza UJ-3.

**Requisitos funcionales:**

#### FR-1: Extracción conforme a ontología cerrada

El sistema extrae Entidades y Aristas de un Chunk usando exclusivamente los tipos declarados en la Ontología.

**Consecuencias (verificables):**
- Toda Entidad producida tiene un tipo presente en `risk_ontology.yaml`. Una entidad de tipo desconocido es un fallo de validación, no un aviso.
- Toda Arista producida tiene un tipo presente en la Ontología, y su par (origen, destino) respeta los tipos de nodo permitidos para esa arista.
- La respuesta del modelo se valida contra un JSON Schema con `additionalProperties: false`. Una respuesta no conforme se descarta y se registra.

**Fuera de alcance:** descubrimiento de tipos de arista nuevos a partir del texto.

#### FR-2: Enrutado por intensidad matemática

El sistema selecciona el modelo de extracción según la `math_intensity` del Chunk.

**Consecuencias (verificables):**
- Un Chunk `high` se enruta al modelo de mayor capacidad; `medium` al intermedio; `low` al más económico.
- El modelo usado queda registrado en el resultado de extracción de cada Chunk, para auditoría y para la clave de caché.
- El reparto real de `math_intensity` sobre el Corpus se reporta tras el primer Documento.

#### FR-3: Compuerta de coste obligatoria

El sistema no envía ningún lote de Extracción sin proyectar su coste y obtener confirmación.

**Consecuencias (verificables):**
- Antes de cada lote, el sistema cuenta tokens y publica una proyección desglosada por modelo.
- Sin confirmación explícita (interactiva o `--yes`), el lote no se envía.
- Existe un modo `--dry-run` que produce la proyección completa de los trece Documentos sin realizar ninguna llamada facturable.
- Tras el primer Documento la ejecución se detiene y presenta: entidades, aristas, coste real, coste proyectado del resto. Realiza UJ-3.

#### FR-4: Caché direccionada por contenido

Re-ejecutar la Extracción solo cuesta el delta **real**.

> **Corregido en rev. 2.** La versión anterior metía un `ontology_version` monótono en la clave de todos los Chunks. Cualquier retoque de la Ontología —añadir un tipo de arista, corregir una descripción— habría invalidado el corpus entero, que es exactamente lo contrario de lo que FR-4 promete y UJ-3 enseña.

**Consecuencias (verificables):**
- La clave de caché de un Chunk deriva de su texto, del modelo usado, y de un **hash semántico de la porción de Ontología que ese Chunk realmente usó** (los tipos de nodo y arista que su extracción produjo).
- Añadir un tipo de arista nuevo a la Ontología **no** invalida los Chunks que no producen aristas de ese tipo.
- Cambiar la definición de un tipo existente invalida solo los Chunks cuya extracción previa lo utilizó.
- Un cambio puramente cosmético en la Ontología (comentarios, orden de claves) produce cero re-extracciones.
- Dos ejecuciones consecutivas sin cambios producen cero llamadas facturables. Es una aserción automatizada.

#### FR-5: Procedencia obligatoria

Ninguna Arista existe sin apuntar a la porción de Documento que la justifica.

**Consecuencias (verificables):**
- Toda Arista persistida tiene `chunk_id` y `doc_id` no nulos.
- Toda Entidad tiene al menos una Arista `DEFINED_IN` hacia un Chunk.
- Existe una aserción automatizada que recorre el Grafo completo y falla si encuentra una sola Arista sin Procedencia.

---

### 4.2 Ontología y taxonomía determinista

**Descripción.** La taxonomía de Tipos de Riesgo no la inventa el modelo: se siembra a mano desde el enum que ya existe. Las relaciones entre Tipos de Riesgo que están documentadas en la literatura fundacional también se siembran, con su mecanismo y su cita. El modelo enriquece el Grafo con conceptos, modelos y fórmulas; nunca redefine el mapa. Realiza UJ-2.

**Requisitos funcionales:**

#### FR-6: Semilla determinista de los Tipos de Riesgo

Los ocho `RiskType` se crean por código, no por Extracción.

**Consecuencias (verificables):**
- Los ocho nodos `RiskType` existen tras la inicialización, antes de procesar ningún Documento.
- Sus nombres coinciden exactamente con el enum de `chunk_metadata.schema.json`. Una divergencia es un fallo de arranque.
- Ninguna Extracción puede crear, renombrar ni eliminar un `RiskType`.

#### FR-7: Aristas cruzadas bidireccionales entre Tipos de Riesgo

Las relaciones entre Tipos de Riesgo se siembran con dirección, mecanismo y fuente bibliográfica, **incluyendo los bucles de retroalimentación**.

> **Esta es la corrección que trae `research-brief.md` §4.** El diseño previo modelaba `market → AMPLIFIES → liquidity` como una única arista dirigida. Brunnermeier & Pedersen (*Review of Financial Studies*, 2009) establecen que la liquidez de mercado y la de financiación son **mutuamente reforzantes**. Modelarlo unidireccional haría que UJ-2 devolviera media respuesta con apariencia de estar completa — el peor modo de fallo posible.

**Consecuencias (verificables):**
- Existe al menos una Arista `AMPLIFIES` de `market` a `liquidity` **y** al menos una de `liquidity` a `market`, cada una con una propiedad `mechanism` distinta.
- Los mecanismos sembrados incluyen, como mínimo: `margin_spiral`, `loss_spiral`, `fire_sale`, `wrong_way_risk`, `default_contagion`, `conduct_failure`.
- Cada Arista sembrada lleva una referencia bibliográfica verificable en una propiedad `source`.
- Una consulta que pregunte por la relación entre `market` y `liquidity` devuelve resultados de ambos sentidos. Realiza UJ-2.

**Fuera de alcance:** que el modelo proponga aristas nuevas *entre* `RiskType`. Puede proponer aristas entre Entidades; la topología entre Tipos de Riesgo es curada.

#### FR-8: Fórmulas como Entidades deduplicadas

Las expresiones LaTeX son nodos de primera clase, no texto suelto.

**Consecuencias (verificables):**
- Cada expresión LaTeX aislada del Chunk produce un nodo `Formula` cuya clave es su **forma canónica**, definida como: normalización de alias de comando (`\dfrac`→`\frac`, `\tfrac`→`\frac`), colapso de espacios, eliminación de llaves redundantes, y —cuando la expresión es parseable— su forma simbólica normalizada.
- `\frac{a}{b}` y `\dfrac{a}{b}` producen **un solo** nodo, no dos.
- Cuando la canonicalización simbólica falla (expresión no parseable), se recurre a la forma canónica textual y **se marca el nodo** como `canonicalization: "textual"`. Un fallo de parseo nunca descarta la fórmula.
- **Dos fórmulas distintas nunca colapsan en un nodo.** Una colisión de forma canónica entre expresiones no equivalentes es un fallo de test, no un empate aceptable.
- Un nodo `Formula` puede conectarse por `COMPUTES` a un `Concept`.

**Feature-specific NFR:** ninguna ecuación LaTeX se parte entre dos Chunks. Esta propiedad ya la garantiza `chunking.py` y no debe regresionar.

---

### 4.3 Comunidades y síntesis temática

**Descripción.** Sobre el subgrafo de Entidades se detectan Comunidades. Cada una recibe un resumen generado y un Tipo de Riesgo dominante, lo que habilita responder preguntas temáticas amplias que ningún Chunk individual contiene.

#### FR-9: Detección jerárquica de comunidades

El sistema particiona el Grafo en Comunidades a varios niveles.

**Consecuencias (verificables):**
- Cada Entidad recibe una propiedad de Comunidad y un nivel jerárquico.
- La detección es reproducible con una semilla fija.
- La operación corre sobre el propio motor de grafo, sin dependencias nativas de Python. Su disponibilidad en la edición Community está verificada documentalmente (`research-brief.md` §3); queda pendiente confirmarla en ejecución.
- Un Grafo desconectado produce varias Comunidades raíz, no un fallo. Las Entidades aisladas forman Comunidades unitarias y se excluyen del resumen (FR-10).

#### FR-10: Resumen por Comunidad

Cada Comunidad tiene una descripción legible y un Tipo de Riesgo dominante.

**Consecuencias (verificables):**
- Toda Comunidad de nivel ≥ 1 tiene un resumen no vacío.
- El Tipo de Riesgo dominante se deriva de las Entidades que la componen, no se pregunta al modelo.

---

### 4.4 Recuperación

**Descripción.** Tres modos de recuperación, con el Aislamiento activo por defecto. Es la parte donde el sistema puede traicionar silenciosamente su propia garantía, así que el comportamiento por defecto es el conservador.

#### FR-11: Aislamiento por Tipo de Riesgo, activo por defecto

Una consulta devuelve solo Chunks cuyos `risk_types` incluyen el Tipo de Riesgo declarado, salvo renuncia explícita.

**Consecuencias (verificables):**
- Una consulta sin renuncia explícita sobre `credit` no devuelve **ni un solo** Chunk que no tenga `credit` en sus `risk_types`. Es una aserción automatizada, no una inspección visual.
- Renunciar al Aislamiento requiere un parámetro explícito. Nunca ocurre por omisión ni por inferencia del sistema.
- El Aislamiento se evalúa sobre el contenido del Chunk, no sobre su Carpeta de Origen. Un capítulo de riesgo de mercado dentro de un libro general es visible desde una consulta a `market`. Depende de FR-22.

#### FR-12: Búsqueda local

Para preguntas sobre hechos concretos, el sistema recupera Chunks por similitud, los ancla a sus Entidades y expande por el Grafo.

**Consecuencias (verificables):**
- La respuesta cita los Chunks que la respaldan, con Documento y rango de páginas. Realiza UJ-1.
- La expansión por el Grafo está acotada a un número de saltos configurable.

#### FR-13: Búsqueda global

Para preguntas temáticas, el sistema responde a partir de resúmenes de Comunidad.

**Consecuencias (verificables):**
- La respuesta indica qué Comunidades la sustentan.
- El filtro por Tipo de Riesgo sigue aplicando sobre las Comunidades.

#### FR-14: Consulta Cruzada bidireccional

El sistema responde preguntas que atraviesan Tipos de Riesgo recorriendo Aristas en ambos sentidos.

**Consecuencias (verificables):**
- «¿Cómo el riesgo de mercado amplifica el riesgo de liquidez?» devuelve Chunks de **ambos** lados del Corpus y nombra los mecanismos. Realiza UJ-2.
- El sistema declara explícitamente qué Aristas recorrió y si eran sembradas o descubiertas.
- Cuando no existe Arista directa entre los Tipos de Riesgo consultados, el sistema **busca caminos a través de Entidades** antes de declarar que no hay relación. Si `margin call` y `haircut` conectan mercado con liquidez, esa es una respuesta válida aunque no exista arista `RiskType`→`RiskType`.
- Solo cuando no existe ni Arista directa ni camino entre Entidades el sistema declara la ausencia de relación. **No fabrica una.** Declarar «no hay relación» cuando existe un camino transitivo es un falso negativo, y es el modo de fallo más caro: ocurre precisamente en las preguntas que solo el Grafo puede responder.

#### FR-15: Consulta en español sobre Corpus en inglés

El analista pregunta en español; el Grafo conserva la nomenclatura canónica en inglés.

**Consecuencias (verificables):**
- Los nodos `Concept`, `Model` y `Regulation` conservan su `canonical_name` en inglés, tal como aparece en la literatura y en Basilea.
- Cada uno lleva un campo `aliases` que incluye su forma en español, de modo que la búsqueda por nombre funcione en ambos idiomas.
- Una consulta en español recupera Chunks en inglés sin degradación medible frente a la misma consulta en inglés. `[ASSUMPTION: el modelo de embeddings multilingüe hace esto sin trabajo adicional; debe medirse en el Conjunto de Oro]`

**Fuera de alcance:** traducir los nombres de entidad. `LGD` no se convierte en «Pérdida dado el incumplimiento» como nombre canónico — rompería la trazabilidad contra el Chunk fuente.

---

### 4.5 Interfaz de consulta

**Descripción.** Extiende la webapp que ya existe. Una página, sin autenticación, sin historial. Su única obligación no negociable es hacer visible la Procedencia: un analista que no puede verificar una cita, no la usa.

#### FR-16: Página de consulta

Un analista no técnico formula una pregunta en lenguaje natural y recibe una respuesta.

**Consecuencias (verificables):**
- No requiere instalar nada ni escribir código. Realiza UJ-1, UJ-2.
- Permite declarar el Tipo de Riesgo, o marcar la consulta como Cruzada.

#### FR-17: Procedencia legible

Cada respuesta muestra la evidencia que la sustenta en términos humanos.

**Consecuencias (verificables):**
- Cada fragmento citado muestra el título del Documento y el rango de páginas real, no un `chunk_id`. Depende de FR-21.
- En una Consulta Cruzada se muestran las Aristas recorridas con su mecanismo.
- Cuando ningún fragmento supera el **umbral de confianza** —un parámetro con valor por defecto declarado y configurable, no una constante enterrada— la interfaz declara que no encontró la respuesta en el Corpus. No improvisa. Realiza UJ-1 (edge case).
- El umbral por defecto se calibra contra el Conjunto de Oro, no se elige a ojo.

**Notas:** `[NOTE FOR PM]` La visualización interactiva del Grafo es tentadora y está explícitamente fuera del MVP. El navegador de Neo4j cubre la necesidad de inspección durante el desarrollo.

---

### 4.6 Evaluación

**Descripción.** Sin evaluación, «parece que responde bien» es todo lo que tendríamos. Tres piezas que se componen: el Conjunto de Oro aporta la verdad, RAGAS aporta el instrumento, y el baseline vectorial aporta la única prueba de que el Grafo justifica su existencia.

#### FR-18: Conjunto de Oro

Existe un conjunto de preguntas con respuesta y página conocidas.

**Consecuencias (verificables):**
- Contiene al menos 20 preguntas. `[ASSUMPTION: 20 es suficiente para detectar regresiones; puede quedarse corto para medir diferencias finas]`
- Incluye preguntas de los tres modos: local, global y Cruzada.
- Cada pregunta declara el Documento y la página donde vive su respuesta.

#### FR-19: Métricas automatizadas de calidad

El sistema mide fidelidad y calidad de recuperación de forma reproducible.

**Consecuencias (verificables):**
- Se mide `faithfulness` (¿la respuesta afirma cosas que el contexto no dice?), que no requiere respuesta de referencia.
- Se mide `context_recall` contra el Conjunto de Oro, que sí la requiere.
- Se mide `context_precision` como señal de ruido del recuperador.
- El coste de evaluación se reporta por ejecución. `[ASSUMPTION: el juez será un modelo intermedio para acotar el gasto]`

#### FR-20: Baseline honesto contra recuperación vectorial pura

El Grafo debe demostrar que aporta valor sobre el sistema que ya existe, compitiendo contra un rival **capaz de ganar**.

> **Corregido en rev. 2.** La versión anterior comparaba el Grafo contra `ingest_qdrant.search()`, que **obliga** el filtro `risk_type`. Un rival estructuralmente incapaz de devolver Chunks de dos Tipos de Riesgo no puede responder una pregunta Cruzada. Compararse contra él garantizaba que el Grafo ganara sin demostrar nada.

**Consecuencias (verificables):**
- El baseline ejecuta recuperación vectorial **sin filtro obligatorio de `risk_type`** sobre las preguntas Cruzadas. Tiene acceso a todo el Corpus.
- Sobre las preguntas locales el baseline conserva el filtro, porque ahí el Aislamiento es parte de la tarea.
- Se reportan ambos resultados lado a lado, por modo de pregunta.
- El resultado puede ser negativo, y eso es información válida y publicable. Un baseline que empata en preguntas locales es el resultado esperado, no un fallo.

**Fuera de alcance:** justificar el Grafo por su rendimiento en preguntas locales. No es para eso.

---

### 4.7 Integridad de los datos de origen *(nuevo en rev. 2)*

**Descripción.** Dos propiedades que la revisión 1 daba por ciertas y el código no proporciona. No son mejoras: son la base sobre la que todo lo demás afirmaba descansar. Si no se corrigen, UJ-1 no funciona y FR-11 es teatro.

#### FR-21: Paginación real, derivada de la extracción

Cada Chunk conoce las páginas del PDF de las que proviene.

> **Defecto verificado.** `chunking.py:60` inicializa `page = 1` y solo lo actualiza al encontrar un marcador `<!-- page: N -->`. Ningún componente del pipeline inserta esos marcadores: `run_mineru.py:52` toma el Markdown de MinerU tal cual. Hoy **todos los Chunks tendrían `page_start = page_end = 1`**, sin error ni aviso. La cita de página que Elena lleva al comité sería siempre «p. 1».

**Consecuencias (verificables):**
- El mapeo Chunk→páginas se deriva de `content_list.json`, el artefacto que MinerU sí produce con índices de página por bloque.
- Un Documento cuyo mapeo no pueda construirse **falla en voz alta** durante la ingesta. No se ingiere con páginas por defecto.
- Existe una aserción que falla si más del 5% de los Chunks de un Documento declaran `page_start = 1`. Un libro de 624 páginas cuyos chunks digan todos «página 1» debe ser imposible de ingerir.
- El rango de páginas de un Chunk que abarca un salto de página refleja ambas. Realiza UJ-1.

#### FR-22: Tipos de Riesgo por Chunk, inferidos del contenido

Un Chunk declara los Tipos de Riesgo que su contenido cubre, no los de la carpeta donde vive su libro.

> **Defecto verificado.** `orchestrate.py:80` toma `args.risk_type` de la línea de comandos y `enrich()` lo copia a los ~7.000 Chunks. `risk_type` es una propiedad **del libro**. Sobre este Corpus el daño es concreto: Hull (*RMFI*, 830 pp.) y McNeil (*QRM*, 554 pp.) viven en `General/` y cubren mercado, crédito, liquidez y operativo. Son **1.384 páginas — el 27% del Corpus** — que quedarían etiquetadas `generic_rm` e invisibles a toda consulta filtrada. FR-11 pasaría su test mientras el sistema es inútil.

**Consecuencias (verificables):**
- El contrato de Chunk migra de `risk_type: string` a `risk_types: string[]` (cardinalidad ≥ 1) más `primary_risk_type: string`. Ambos con valores del enum canónico, que **no se amplía**.
- La Carpeta de Origen aporta el prior; el contenido decide. Un Chunk de `General/` que trata VaR paramétrico declara `["market"]`.
- Un Chunk puede pertenecer legítimamente a varios Tipos de Riesgo. La carpeta `Liquidez y ALM` produce Chunks con `["liquidity"]`, `["alm"]` o ambos.
- `generic_rm` deja de ser un cajón de sastre: se reserva para contenido que de verdad no es específico de un tipo (metodología general, gobernanza).
- Existe una aserción que falla si más del 40% de los Chunks del Corpus son `generic_rm`. `[ASSUMPTION: 40% es un umbral de alarma razonable; debe recalibrarse tras el primer Documento]`
- Los índices de payload del vector store se reconstruyen para soportar pertenencia a conjunto, no igualdad.

**Fuera de alcance:** ampliar el enum de ocho Tipos de Riesgo. Su composición sigue siendo determinista (FR-6).

#### FR-23: El Aislamiento sobrevive a la expansión por el Grafo

La búsqueda local no puede filtrarse por Tipo de Riesgo y luego colarse en otro por la puerta de atrás.

> Detectado por el cazador de casos límite. FR-12 expande desde los Chunks recuperados hacia sus Entidades y de ahí a Entidades vecinas. Nada impedía que la procedencia de esas vecinas viviera en Chunks de otro `risk_type`, violando FR-11 sin que ninguna consulta al vector store lo hiciera.

**Consecuencias (verificables):**
- Bajo Aislamiento, la expansión por el Grafo solo recorre Aristas cuya procedencia sea un Chunk que satisface el filtro.
- Una aserción automatizada ejecuta FR-12 bajo Aislamiento y comprueba que ningún Chunk devuelto —directo o alcanzado por expansión— viola el filtro.
- Bajo Consulta Cruzada la restricción se levanta, y el sistema declara qué Tipos de Riesgo atravesó.

#### FR-24: Reanudación de lotes y persistencia parcial

Un fallo a mitad de un lote no pierde ni re-factura el trabajo ya pagado.

**Consecuencias (verificables):**
- Los resultados de Extracción se persisten en la caché a medida que llegan, no al final del lote.
- Un lote interrumpido se reanuda procesando solo los Chunks sin resultado. Cero re-facturación de lo ya obtenido.
- Si la proyección de coste se desvía del gasto real por encima de un factor declarado, la ejecución se detiene y lo reporta.
- **El techo duro de coste no puede des-facturar un lote ya enviado.** Por eso el techo se comprueba *antes* de enviar cada lote y se dimensionan los lotes para que ninguno pueda rebasarlo por sí solo.

---

## 5. NFRs transversales

- **Idempotencia.** Ingerir un Documento dos veces deja el Grafo idéntico. Los identificadores de Chunk son deterministas.
- **Reproducibilidad.** Con la misma Ontología, el mismo Corpus y la misma semilla, dos ejecuciones producen las mismas Comunidades.
- **Fidelidad matemática.** Ninguna ecuación LaTeX se parte entre Chunks. Regresionar esto invalida el corpus matemático.
- **Auditabilidad.** El modelo usado y la versión de Ontología se registran por Chunk extraído.
- **Operación en CPU.** Salvo la conversión inicial de PDF a Markdown, todo el sistema corre sin GPU.
- **Portabilidad de arranque.** El sistema completo se levanta con un `docker compose up` más un comando.

## 6. Restricciones y guardarraíles

### 6.1 Coste

- La ingesta completa del Corpus tiene un techo blando de **~$25** y un techo duro de **$60**, superado el cual la ejecución se detiene y exige intervención. `[ASSUMPTION: los techos derivan de la estimación de ~$22, que a su vez descansa en un reparto de math_intensity de 60/25/15 que NADIE ha medido. Ver aviso abajo.]`
- **El techo duro es frágil por construcción.** Un reparto real de 20/30/50 —enteramente plausible para McNeil, Merton y Jorion, que son libros cuantitativos— rebasaría los $60 y detendría la ingesta. La Compuerta tras el primer Documento existe para descubrir esto con un libro gastado, no con trece.
- El techo se comprueba **antes** de enviar cada lote, y los lotes se dimensionan de modo que ninguno pueda rebasarlo por sí solo. Un lote ya enviado no se puede des-facturar (FR-24).
- Ningún lote se envía sin Compuerta de Coste (FR-3).
- El modo `--dry-run` no puede incurrir en gasto facturable. Es una aserción, no una intención.

### 6.2 Seguridad

- La clave de API vive en `.env`, nunca en el repositorio ni en el historial de git.
- El sistema no envía Chunks a ningún servicio distinto del proveedor del modelo declarado.

### 6.3 Privacidad y licencias

- El Corpus está sujeto a derechos de autor. `[NOTE FOR PM]` El uso es de investigación personal. Los PDFs quedan excluidos del control de versiones; no se redistribuyen, ni sus Chunks se exponen fuera de la máquina local.

---

## 7. Métricas de éxito

**Primarias**

- **SM-1: Recuperación cruzada.** Sobre las preguntas Cruzadas del Conjunto de Oro, el sistema devuelve Chunks de ambos Tipos de Riesgo implicados en ≥ 90% de los casos. Valida FR-14, FR-7.
- **SM-2: Fidelidad.** `faithfulness` ≥ 0,90 sobre el Conjunto de Oro completo. Una respuesta que inventa es peor que una que se rinde. Valida FR-19, FR-17.
- **SM-3: Valor del Grafo.** Sobre las preguntas Cruzadas, `context_recall` del GraphRAG supera al baseline vectorial sin filtro (FR-20) en **≥ 0,15 en términos absolutos**. Por debajo de +0,05 se considera empate, y el Grafo no está justificado por esta vía. Valida FR-20.
  > El umbral es una apuesta explícita, no un hallazgo. Se fija antes de medir para que no se ajuste después al resultado.
- **SM-6: Valor específico de la Extracción.** Al menos el **30%** de las Aristas que participan en respuestas Cruzadas correctas son **Aristas Cruzadas Descubiertas** — producidas por el LLM entre Entidades— y no las seis sembradas a mano. Valida FR-1, FR-14.
  > Esta métrica existe porque un revisor adversarial señaló, con razón, que UJ-2 se puede responder con una tabla de seis filas y el vector store que ya existe. Si SM-6 sale baja, la Extracción de ~$22 no está comprando el valor que la demo enseña, y eso hay que saberlo antes de gastarlo en trece libros, no después.

**Secundarias**

- **SM-4: Coste de ingesta.** Coste real total del Corpus ≤ techo blando. Valida FR-2, FR-3, FR-4.
- **SM-5: Integridad de procedencia.** 100% de las Aristas tienen `chunk_id` y `doc_id`. Cero excepciones. Valida FR-5.
- **SM-7: Cobertura de páginas.** Menos del 5% de los Chunks de cualquier Documento declaran `page_start = 1`. Valida FR-21.
- **SM-8: Dispersión de la clasificación.** Menos del 40% de los Chunks del Corpus son `generic_rm`. Valida FR-22.

**Contra-métricas (no optimizar)**

- **SM-C1: `context_precision`.** No perseguir precisión alta a costa de `context_recall`. Un recuperador que devuelve tres chunks perfectos y omite el cuarto que contenía la relación cruzada ha fallado en lo único que este producto añade. Contrapesa SM-3.
- **SM-C2: Número de Aristas.** Un grafo más denso no es un grafo mejor. La extracción restringida por Ontología existe precisamente para producir *menos* aristas y mejores. Contrapesa SM-1.
- **SM-C3: Tasa de respuesta.** No optimizar el porcentaje de preguntas respondidas. «No encontré esto en el Corpus» es una respuesta correcta y deseable. Contrapesa SM-2.

---

## 8. Preguntas abiertas

1. ¿Cuál es el reparto real de `math_intensity` sobre el Corpus? La estimación de coste asume 60/25/15 y es una hipótesis sin medir. La Compuerta tras el primer Documento la convierte en dato. **Es la pregunta abierta más cara del documento.**
2. ¿Supera la Ontología el umbral mínimo de tokens para que el caché de prompt se active? Por debajo de ese umbral, el caché falla **en silencio**, sin error, y el coste se multiplica. Debe verificarse midiendo tokens antes de la primera ejecución.
3. ¿Con qué precisión extrae el modelo relaciones de matemática densa? La evidencia disponible (98,8% de ODKE+) es sobre predicados de Wikipedia, no sobre derivaciones de cópulas. Hay que esperar peor y medirlo.
4. ¿Bastan 20 preguntas en el Conjunto de Oro? Para detectar regresiones, probablemente. Para comparar dos configuraciones de recuperación, casi seguro que no.
5. ¿Qué hace el sistema cuando dos Documentos se contradicen? El Corpus abarca de Merton (1974) a Basilea III. `[NOTE FOR PM]` No resuelto en el MVP.
6. **¿Quién clasifica los `risk_types` de un Chunk (FR-22), y cuánto cuesta?** Si lo hace el mismo LLM de la Extracción, es gratis en llamadas pero acopla dos responsabilidades. Si lo hace un clasificador aparte, añade una pasada sobre 7.000 chunks. Decisión de arquitectura, no de producto — pero el coste es de producto.
7. **¿Dos Conceptos distintos pueden compartir un alias en español?** `VaR` y `Value at Risk` son el mismo nodo; `duration` (bonos) y `duración` (tiempo) no lo son. FR-15 no define qué pasa en la colisión. `[NOTE FOR PM]`
8. **¿Qué ocurre si el mismo libro aparece en dos carpetas?** El `doc_id` es el sha256 del PDF, así que sería el mismo Documento con dos priors de Carpeta de Origen en conflicto. No contemplado.

---

## 9. Índice de supuestos

- **§4.4, FR-15** — El modelo de embeddings multilingüe recupera Chunks en inglés desde consultas en español sin degradación. No medido.
- **§4.6, FR-18** — 20 preguntas del Conjunto de Oro son suficientes para el MVP. Bastan para detectar regresiones; casi seguro que no para comparar dos configuraciones de recuperación.
- **§4.6, FR-19** — El juez de las métricas será un modelo intermedio, para acotar el gasto de evaluación.
- **§4.7, FR-22** — El 40% de `generic_rm` es un umbral de alarma razonable. Sin calibrar.
- **§6.1** — Los techos de coste ($25 blando / $60 duro) derivan de una estimación que descansa sobre un reparto de `math_intensity` no medido. **Es el supuesto más frágil del documento.**
- **§7, SM-3** — El umbral de +0,15 de `context_recall` es una apuesta fijada antes de medir, no un hallazgo.
- **§7, SM-6** — El 30% de Aristas Cruzadas Descubiertas es el listón que separa «el Grafo aporta» de «una tabla de seis filas bastaba». Sin calibrar.

*Resueltos en rev. 2:* el supuesto de FR-9 sobre `gds.leiden` pasó a hecho verificado documentalmente; el supuesto de FR-20 sobre el perfil esperado del Grafo pasó a umbral numérico en SM-3.

---

## Alcance del MVP

### En alcance

- Extracción del Grafo sobre los trece Documentos, con Ontología cerrada y Procedencia obligatoria.
- Semilla determinista de los ocho Tipos de Riesgo y de las Aristas cruzadas documentadas, en ambos sentidos.
- Comunidades con resumen.
- Los tres modos de recuperación, con Aislamiento por defecto.
- Página de consulta con Procedencia legible.
- Conjunto de Oro, métricas automatizadas y baseline vectorial.
- Compuerta de Coste y caché direccionada por contenido.

### Fuera de alcance del MVP

- **Autenticación, multiusuario, historial de consultas.** El MVP es una herramienta de un solo operador.
- **Visualización interactiva del Grafo.** El navegador de Neo4j cubre la inspección durante el desarrollo. `[NOTE FOR PM]` Es lo primero que se pedirá tras la primera demo.
- **Ingesta desde la interfaz.** Es un proceso de terminal, con Compuerta de Coste.
- **Recuperación híbrida densa + dispersa.** El modelo de embeddings la soporta, pero exige recrear la colección vectorial. Diferido a v2.
- **Resolución de contradicciones entre Documentos.** Ver pregunta abierta 5.
- **Extracción de Tipos de Riesgo nuevos.** Es una decisión de diseño permanente, no un diferimiento.
