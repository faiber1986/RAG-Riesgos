# RiskRAG — GraphRAG para gestión de riesgos financieros

**Idioma:** [English](README.md) · **Español**

Un sistema de Generación Aumentada por Recuperación (RAG) sobre un corpus curado
de literatura de riesgos financieros (libros de texto, regulación, documentos
técnicos y papers). Combina **búsqueda vectorial densa** (Qdrant) con un **grafo
de conocimiento** (Neo4j) para que un analista pregunte en lenguaje natural y
reciba una respuesta **fundada en el corpus, con procedencia de documento y
página** — nunca improvisada.

Su rasgo distintivo es el **aislamiento estricto por tipo de riesgo**: por defecto,
una pregunta sobre riesgo de mercado se responde *solo* con material de riesgo de
mercado. El aislamiento se suelta únicamente cuando el usuario pide de forma
explícita una consulta **cruzada**, que entonces recorre aristas causales con
nombre en el grafo (p. ej. cómo las pérdidas de mercado desencadenan un *margin
spiral* hacia el riesgo de liquidez).

<p align="center">
  <img src="docs/screenshots/01-home.png" alt="Inicio de RiskRAG" width="820">
</p>

---

## Tabla de contenidos

- [Qué hace](#qué-hace)
- [Capturas](#capturas)
- [Arquitectura](#arquitectura)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Cómo funciona la ingesta](#cómo-funciona-la-ingesta)
- [Cómo funciona la consulta](#cómo-funciona-la-consulta)
- [Decisiones de diseño del agente](#decisiones-de-diseño-del-agente)
- [La ontología cerrada](#la-ontología-cerrada)
- [LLM multi-proveedor y modelo de coste](#llm-multi-proveedor-y-modelo-de-coste)
- [Almacenes de datos](#almacenes-de-datos)
- [Cómo ejecutarlo](#cómo-ejecutarlo)
- [Pruebas](#pruebas)
- [Principios de diseño](#principios-de-diseño)

---

## Qué hace

- **Ingiere** PDFs financieros (libros, regulación de Basilea, documentos técnicos
  de JP Morgan, papers académicos) con fidelidad a la matemática — las fórmulas se
  preservan como LaTeX, las tablas como HTML — mediante modelos de visión en GPU, y
  luego valida la extracción con un segundo modelo óptico.
- **Segmenta** cada documento en fragmentos que respetan los límites conceptuales
  (sin partir nunca una ecuación ni una tabla), etiquetando cada fragmento con su
  `math_intensity` y uno o más de los **8 tipos de riesgo**.
- **Embebe** cada fragmento con `BAAI/bge-m3` y guarda los vectores en **Qdrant**,
  filtrables por tipo de riesgo.
- **Extrae un grafo de conocimiento** de cada fragmento con un LLM restringido a
  una **ontología cerrada** (la taxonomía la fija el proyecto, no la inventa el
  modelo), y guarda entidades y relaciones en **Neo4j** con procedencia obligatoria
  hacia el fragmento y la página de origen.
- **Responde preguntas** en tres modos — *local*, *cruzado* y *global* —
  sintetizando una respuesta escrita que cita solo los fragmentos recuperados.

El corpus en vivo son **13 libros → 10.584 fragmentos, ~29.500 entidades, ~101.600
relaciones, 53 comunidades temáticas**.

---

## Capturas

**Búsqueda local** — la pregunta se clasifica (aquí: `market`), la recuperación se
aísla a ese tipo de riesgo, y la respuesta sintetizada cita cada fuente con
documento y página:

<p align="center">
  <img src="docs/screenshots/02-market-answer.png" alt="Respuesta de riesgo de mercado" width="820">
</p>

**Procedencia** — al desplegar *Fuentes* se ven los fragmentos exactos con los que
se construyó la respuesta, cada uno etiquetado con su documento, rango de páginas y
tipo de riesgo:

<p align="center">
  <img src="docs/screenshots/03-market-sources.png" alt="Respuesta con fuentes desplegadas" width="480">
</p>

**Consulta cruzada** — el usuario renuncia al aislamiento para preguntar cómo un
riesgo alimenta a otro. El sistema muestra los **mecanismos causales con nombre**
que halló como aristas del grafo (`margin_spiral`, `loss_spiral`, `fire_sale`)
junto a fragmentos de ambos lados del corpus:

<p align="center">
  <img src="docs/screenshots/05-cross-risk-dark.png" alt="Consulta cruzada, modo oscuro" width="480">
</p>

---

## Arquitectura

El código sigue un diseño **hexagonal (puertos y adaptadores)**. El núcleo
`domain` contiene la lógica pura y la ontología cerrada y **no importa ningún SDK
de proveedor**; todo lo que habla con el exterior (proveedores de LLM, Qdrant,
Neo4j, SQLite) es un adaptador detrás de un puerto. Esto es lo que permite que el
mismo pipeline cambie Anthropic por DeepSeek/Llama sin tocar la lógica de negocio.

```mermaid
flowchart TB
    subgraph Ingesta["Pipeline de ingesta (pipeline/)"]
        PDF[PDF] --> MinerU["MinerU (GPU)<br/>Markdown + LaTeX"]
        MinerU --> OLM["olmOCR validación cruzada<br/>detector de divergencia"]
        OLM --> CHUNK["chunking<br/>math_intensity por fragmento"]
        CHUNK --> EMB["embedding bge-m3<br/>+ clasificación zero-shot"]
        EMB --> GATE["compuerta de coste<br/>(proyección cache-aware)"]
        GATE --> GRAPH["extracción de grafo (LLM)<br/>ontología cerrada"]
    end

    EMB --> QD[(Qdrant<br/>vectores)]
    GRAPH --> NEO[(Neo4j<br/>grafo de conocimiento)]
    GRAPH --> CACHE[(SQLite<br/>caché de extracción)]

    subgraph Consulta["Agente (agent/) + Recuperación (retrieval/) + Web app (webapp/)"]
        Q[Pregunta] --> PLAN["planificador<br/>descompone solo si es separable"]
        PLAN --> ACT["bucle del agente (ReAct)<br/>elige la siguiente herramienta"]
        ACT --> TOOLS{{"herramientas"}}
        TOOLS --> LOCAL["local_search<br/>(aislado)"]
        TOOLS --> CROSS["cross_risk_traverse<br/>(recorrido del grafo)"]
        TOOLS --> GLOBAL["global_summary<br/>(resúmenes de comunidad)"]
        LOCAL --> CHECK["comprobación de confianza"]
        CROSS --> CHECK
        GLOBAL --> CHECK
        CHECK -->|"insuficiente<br/>+ queda presupuesto"| ACT
        CHECK -->|"suficiente / agotado"| SYNTH["sintetizador<br/>respuesta fundada + procedencia"]
    end

    QD --> LOCAL
    QD --> CROSS
    NEO --> CROSS
    NEO --> GLOBAL
```

**Capas:**

| Capa | Paquete | Responsabilidad |
|---|---|---|
| **Dominio** | `domain/` | Núcleo puro: config, ontología cerrada, contratos, puertos, filtro de riesgo, regla de confianza, clave de caché. Sin imports de SDK. |
| **Adaptadores** | `adapters/` | Hablan con el exterior: proveedores de LLM, Qdrant, Neo4j, caché SQLite. |
| **Pipeline** | `pipeline/` | Etapas de ingesta, cada una un paso puro y testeable. |
| **Recuperación** | `retrieval/` | Los tres modos de consulta + el router (siguen usándose por separado). |
| **Agente** | `agent/` | Máquina de estados LangGraph que decide *cuántas* recuperaciones necesita una pregunta. Único paquete autorizado a importar LangGraph. |
| **Web app** | `webapp/` | UI de consulta y UI de ingesta (FastAPI). |

La flecha va `agent/ → retrieval/ → domain/` y nunca al revés: `retrieval/`
funciona sin agente y `domain/` no sabe que el agente existe. Dos tests de
arquitectura hacen fallar el build si se rompe cualquiera de las dos reglas.

---

## Estructura del repositorio

```
rag_risk_pipeline/
├── domain/                     # Núcleo hexagonal — sin imports de SDK de proveedor
│   ├── config.py               # Settings + registro PROVIDERS (LLM multi-proveedor)
│   ├── ontology.py             # Taxonomía cerrada: 8 tipos de riesgo, tipos de nodo/arista, semillas
│   ├── contracts.py            # Chunk, Fragment, Entity, Edge, RetrievalResult…
│   ├── ports.py                # Interfaces que implementan los adaptadores
│   ├── risk_filter.py          # RiskFilter — la primitiva de aislamiento
│   └── cache_key.py            # Clave de caché = sha256(texto‖modelo‖ontología)
│
├── adapters/                   # Implementaciones detrás de los puertos
│   ├── llm/
│   │   ├── chat.py             # Clientes de chat Anthropic-nativo + compatible-OpenAI
│   │   ├── extractor.py        # Extractor en paralelo (proveedores protocolo OpenAI)
│   │   ├── synthesizer.py      # Síntesis de la respuesta (la "generación" del RAG)
│   │   ├── factory.py          # Cablea el proveedor activo (único sitio que nombra un vendor)
│   │   ├── prompt.py           # Prompt de sistema (ontología + few-shots + esquema)
│   │   └── few_shots.md        # Ejemplos few-shot para la extracción de grafo
│   ├── anthropic/extractor.py  # Extractor por Batch API (50% dto. + caché de prefijo)
│   ├── qdrant/store.py         # Almacén vectorial (upsert + búsqueda filtrada)
│   ├── neo4j/                  # upsert.py (MERGE idempotente) + bootstrap.py (GDS)
│   └── cache/sqlite.py         # Caché de extracción por contenido (reanudable)
│
├── pipeline/                   # Etapas de ingesta
│   ├── run_mineru.py           # PDF → Markdown (fórmulas LaTeX, tablas HTML) — GPU
│   ├── validate_olmocr.py      # Validación cruzada vs olmOCR; enruta divergencias a revisión
│   ├── pagemap.py              # content_list.json → índice de páginas
│   ├── chunking.py             # Chunking por bloques atómicos; math_intensity por fragmento
│   ├── classify.py             # Clasificador de riesgo zero-shot (coseno vs prototipos)
│   ├── ingest_qdrant.py        # Embeddings bge-m3 + upsert a Qdrant
│   ├── cost_gate.py            # Proyección de coste cache-aware + compuerta de confirmación
│   ├── graph_extract.py        # Extracción de grafo restringida por ontología (cacheada, reanudable)
│   ├── communities.py          # Clustering Leiden + resúmenes de comunidad (modo global)
│   ├── orchestrate.py          # Orquestación end-to-end de un documento
│   └── run_all.py              # Ingesta de un documento con la compuerta de coste (entrada principal)
│
├── retrieval/                  # Los tres modos de consulta
│   ├── router.py               # Infiere el tipo de riesgo y los candidatos; sigue enrutando solo
│   ├── local.py                # Búsqueda densa aislada con procedencia
│   ├── cross_risk.py           # Recorrido bidireccional del grafo entre dos tipos de riesgo
│   └── global_.py              # Respuestas temáticas desde resúmenes de comunidad
│
├── agent/                      # Agente de recuperación — la única isla de LangGraph
│   ├── tools.py                # Los tres modos envueltos como herramientas con contrato
│   ├── graph.py                # StateGraph de LangGraph: plan → act → check → synthesize
│   ├── state.py                # Estado compartido y acumulación de evidencia (sin framework)
│   ├── planner.py              # Descomposición condicional (compuerta barata, luego LLM)
│   ├── policy/
│   │   ├── heuristic.py        # Escalera determinista (tests + red de seguridad)
│   │   └── llm.py              # Decisión ReAct por LLM, saneada y acotada
│   ├── runner.py               # Fachada RiskAgent — lo que llama la webapp
│   ├── serialize.py            # Estado → la forma JSON que la UI ya renderiza
│   ├── trace.py                # Trazado JSONL de la ruta de decisión (puerto Tracer)
│   └── factory.py              # Cablea política + planificador + herramientas + tracer
│
├── webapp/                     # FastAPI
│   ├── query.py                # UI de consulta + /api/query (la app principal)
│   ├── app.py                  # UI de ingesta (subir PDF → base vectorial)
│   └── runner.py               # Reutiliza los módulos del pipeline para la UI de ingesta
│
├── schema/                     # JSON Schemas (contratos estrictos, additionalProperties:false)
│   ├── chunk_metadata.schema.json
│   ├── graph_node.schema.json
│   └── graph_edge.schema.json
├── seeds/                      # Semillas curadas: risk_prototypes.yaml, risk_edges.yaml
└── tests/                      # Suite de pytest (la mayoría sin GPU)
```

Otras carpetas de nivel superior: `docs/` (arquitectura, PRD, capturas), `specs/`
(specs de features y contratos), `artifacts/` (salidas de ingesta por documento —
los `prepared.jsonl` guardan los embeddings), más `docker-compose.yml` para Qdrant
y Neo4j.

---

## Cómo funciona la ingesta

Cada documento se convierte en artefactos y luego se ingiere con
`pipeline/run_all.py`. El paso pesado de visión (OCR) corre en una **GPU gratuita
(Google Colab / Kaggle)** porque MinerU y olmOCR requieren CUDA; los embeddings y
la extracción de grafo pueden correr localmente.

1. **PDF → Markdown** (`run_mineru.py`, GPU): MinerU convierte el PDF forzando
   LaTeX para las fórmulas y HTML para las tablas. Un guardarraíl avisa si un
   documento matemático sale sin LaTeX.
2. **Validación cruzada** (`validate_olmocr.py`): un segundo modelo de visión
   (olmOCR) re-lee las páginas. Es un *detector de divergencia*, no un juez —
   donde ambos discrepan, el documento se marca para revisión humana en vez de
   "corregirse" en silencio.
3. **Chunking** (`pagemap.py` + `chunking.py`): se construye el mapa de páginas y
   el texto se segmenta en bloques atómicos que nunca parten una ecuación ni una
   tabla. Cada fragmento hereda su `section_path` y recibe un `math_intensity` de
   `high | medium | low` según su densidad de LaTeX.
4. **Embedding + clasificación** (`run_all.prepare_chunks`): cada fragmento se
   embebe una vez con `bge-m3`; el mismo vector alimenta un **clasificador de
   riesgo zero-shot** (similitud coseno contra prototipos curados, selección por
   margen relativo) que le asigna sus tipos de riesgo. Los vectores se persisten a
   `prepared.jsonl`, de modo que la corrida es **reanudable**.
5. **Compuerta de coste** (`cost_gate.py`): antes de gastar, el pipeline proyecta
   el coste de la extracción de grafo — **cache-aware**, así que solo cobra lo que
   aún no está extraído — y pide confirmación. Un `--dry-run` cuesta \$0.
6. **Extracción de grafo** (`graph_extract.py`): cada fragmento se envía a un LLM
   cuya salida se restringe a la ontología cerrada. Los resultados se validan
   contra JSON Schema (segundo cinturón), se escriben en una **caché SQLite por
   contenido** (así re-ejecutar nunca re-paga), y se convierten en entidades y
   relaciones con **procedencia obligatoria** (cada entidad se ancla a su fragmento
   vía `DEFINED_IN`).
7. **Upsert**: los vectores van a **Qdrant** (colección `riskrag`, con índice de
   payload por tipo de riesgo); las entidades y relaciones van a **Neo4j** vía
   `MERGE` idempotente.
8. **Comunidades** (`communities.py`): el clustering Leiden sobre el grafo más los
   resúmenes por comunidad alimentan el modo de consulta *global*.

Como tanto los embeddings (`prepared.jsonl`) como la extracción (caché SQLite) son
por contenido y reanudables, una ingesta interrumpida continúa exactamente donde
paró y nunca re-paga trabajo ya hecho.

---

## Cómo funciona la consulta

`agent/runner.py::RiskAgent.answer` es el punto de entrada. Los tres modos de
recuperación son ahora **herramientas** que el agente puede llamar, en vez de
ramas dentro de un router:

| Herramienta | Cuándo | Qué hace |
|---|---|---|
| **`local_search(risk_type)`** | por defecto | Búsqueda densa en Qdrant **aislada** a un tipo de riesgo; devuelve fragmentos con procedencia. El aislamiento se re-verifica sobre el propio resultado (defensa en profundidad). |
| **`cross_risk_traverse(a, b)`** | el usuario lo pide | Recorre aristas `AMPLIFIES` / `TRANSMITS_TO` **en ambos sentidos** entre dos tipos de riesgo, devolviendo los mecanismos con nombre más fragmentos de cada lado (cada uno bajo su propio aislamiento). Si no hay arista directa, busca un camino transitivo antes de declarar "sin relación". |
| **`global_summary(risk_type)`** | preguntas temáticas | Responde desde los **resúmenes de comunidad** de un tipo de riesgo. |

El bucle que las rodea:

1. **Planificador** — una compuerta léxica gratuita pregunta «¿esta pregunta
   tiene partes genuinamente separables?». Para la inmensa mayoría la respuesta
   es no y **no se llama a ningún modelo**. Solo si la compuerta se abre decide
   un LLM si descomponer, con la instrucción de responder «no separable» ante la
   duda.
2. **Bucle del agente (ReAct)** — una política elige la siguiente herramienta a
   partir de la pregunta *y de todas las observaciones anteriores*. El router
   sigue corriendo, pero solo para inferir el tipo de riesgo y los candidatos: ya
   no cierra la decisión.
3. **Comprobación de confianza** — la evidencia se puntúa por **calidad**
   (similitud en el tramo útil `[umbral, 1]`) y **cobertura** (cuántos fragmentos
   distintos la sostienen). Por debajo del suelo el agente vuelve a intentarlo con
   otra estrategia; por encima, para. La evidencia acumulada se puntúa *junta*, de
   modo que dos recuperaciones mediocres pero complementarias pueden superar un
   listón que ninguna supera sola — algo que el router de un solo disparo no podía
   hacer por construcción.
4. **Síntesis** — sin cambios. El mismo sintetizador fundamentado, ahora
   alimentado por varias recuperaciones en vez de exactamente una.

Si nada supera el umbral, el sistema sigue respondiendo **«No encontré esto en el
corpus»** en vez de improvisar, y cuando el agente agota el presupuesto la UI lo
dice explícitamente en lugar de presentar evidencia parcial como una respuesta
sólida.

Cada consulta escribe una línea JSON en `.cache/agent_traces.jsonl`: qué
herramientas se llamaron, con qué argumentos, por qué, cuántos fragmentos
devolvieron, con qué confianza y latencia. Cualquier consulta pasada se
reconstruye desde ahí.

```bash
# las 5 consultas más lentas, con su número de saltos
jq -s 'sort_by(-.total_latency_ms)[:5]
       | .[] | {question, iterations, confidence, total_latency_ms}' \
   .cache/agent_traces.jsonl
```

Dos roles de LLM separados mantienen los costes honestos: la **extracción**
(`LLM_PROVIDER`) se paga una vez por documento y se cachea; la **síntesis**
(`LLM_SYNTH_PROVIDER`) se paga por consulta y va al proveedor más barato por
defecto. El razonamiento del agente reutiliza el proveedor de síntesis y comparte
su caché: no añade ni una clave ni un proveedor nuevos.

Perillas de calibración (variables de entorno, sin tocar código):
`AGENT_MAX_ITERATIONS` (3 por defecto), `AGENT_MAX_TOTAL_ITERATIONS` (6),
`AGENT_CONFIDENCE_FLOOR` (0.55) y `AGENT_TRACE=0` para desactivar el trazado.
Enviar `{"agent": false}` a `/api/query` fuerza el camino antiguo de un solo
disparo: así se mide el antes/después de latencia sin desplegar dos versiones.

---

## Decisiones de diseño del agente

**Por qué ReAct en el bucle de recuperación.** Cuántos saltos necesita una
pregunta depende de lo que devolvió el salto anterior: no se puede saber de
antemano. El router antiguo decidía *una vez* y no revisaba, lo que producía dos
fallos concretos: sub-recuperación en preguntas que cruzan varios tipos de riesgo,
y preguntas multi-parte respondidas como una sola recuperación mezclada. ReAct es
el patrón que encaja con «depende de lo que encuentres».

**Por qué Plan-and-Execute solo para descomponer, y solo condicionalmente.** La
mayoría de preguntas son de un solo tema. Hacerlas pasar todas por un paso de
planificación compraría latencia y tokens a cambio de nada, así que la
descomposición vive detrás de una compuerta léxica gratuita y se mantiene fuera
del camino caliente (`RNF-03`).

**Por qué la decisión es un puerto y no un prompt.** `AgentPolicy` es un
`Protocol` en `domain/ports.py` con dos implementaciones: `LlmPolicy` razona en
producción y `HeuristicPolicy` es determinista y corre en los tests — así el flujo
de control del agente se prueba sin red, sin claves y sin intermitencias. La
heurística además está detrás del LLM como red: si el proveedor cae o se queda sin
saldo, las consultas degradan a iteración por reglas en vez de fallar.

**Lo que el agente *no* puede hacer.** Ganó libertad para recuperar con más
insistencia, no para improvisar. Tres límites se imponen por estructura, no por
instrucciones en un prompt:

- **El aislamiento sigue exigiendo el opt-in del usuario.** Sin `cross_risk=True`,
  `cross_risk_traverse` no está en el catálogo que ve la política: no es una regla
  que el agente pueda razonar y saltarse, es una herramienta que no existe para
  él. Y más sutil: en modo aislado el agente puede cambiar de *herramienta*
  (local ↔ global) pero nunca de *tipo de riesgo*. Recuperar bajo un segundo tipo
  porque la primera búsqueda no convenció sería cruzar tipos por la puerta de
  atrás y mezclar dominios que el usuario nunca autorizó. Un test comprueba que
  todas las llamadas al store siguen aisladas incluso al iterar.
- **Las decisiones del LLM se sanean.** La herramienta debe existir en el catálogo
  permitido y los tipos deben pertenecer a la ontología cerrada; bajo aislamiento
  el tipo de riesgo se *sobrescribe* con el inferido, pida lo que pida el modelo.
  Una decisión ilegal o repetida cae a la heurística.
- **El bucle siempre termina.** Presupuesto por sub-pregunta más un techo global
  duro, y las llamadas repetidas se descartan en vez de gastarse.

**Por qué LangGraph está en cuarentena.** Vive solo en `agent/`; `domain/`,
`retrieval/` y `pipeline/` ni lo importan ni lo necesitan. `test_architecture.py`
hace fallar el build si `langgraph`, `langchain_core` o `langsmith` aparecen en
cualquier otro sitio, y un segundo test prohíbe que `retrieval/` y `domain/`
importen `agent/`. El proyecto tiene un agente; no es una aplicación de LangGraph.

---

## La ontología cerrada

La taxonomía la fija el proyecto (`domain/ontology.py`), no la inventa el modelo.
El LLM elige *dentro* de este vocabulario; nunca lo amplía.

- **8 tipos de riesgo:** `market`, `credit`, `liquidity`, `operational`, `alm`,
  `counterparty`, `legal`, `generic_rm` (clase residual explícita).
- **7 tipos de entidad:** `Concept`, `Model`, `Method`, `Regulation`,
  `Instrument`, `Event`, `Formula`.
- **Aristas extraídas:** `MEASURES`, `APPLIES_TO`, `COMPUTES`, `INPUT_TO`,
  `ASSUMES`, `GOVERNED_BY`, `DEFINED_IN`.
- **Aristas cruzadas (solo semilla curada):** `AMPLIFIES`, `TRANSMITS_TO` — el
  modelo nunca inventa relaciones *entre tipos de riesgo*; esas vienen de
  `seeds/risk_edges.yaml`.

La huella (fingerprint) de la ontología es parte de la clave de caché, así que
refinar la taxonomía invalida solo los fragmentos afectados — no todo el corpus.

---

## LLM multi-proveedor y modelo de coste

El registro `PROVIDERS` (`domain/config.py`) describe cada proveedor soportado como
dato puro — enrutado por *intensidad matemática*, precios y palancas de coste
(Batch API, caché de prefijo) — sin importar ningún SDK. Soportados hoy:
**Anthropic** (Batch API, 50% de descuento, caché de prefijo explícita), y vía el
protocolo OpenAI **DeepSeek, OpenAI, Gemini, Groq y OpenRouter** (incl. GLM y
Llama).

- `LLM_PROVIDER` elige el proveedor de extracción; `LLM_MODEL_HIGH/MEDIUM/LOW`
  sobrescriben el enrutado por intensidad sin tocar código.
- `LLM_SYNTH_PROVIDER` elige el proveedor de síntesis (típicamente más barato).
- La **compuerta de coste** proyecta el gasto antes de cada ingesta y se niega a
  gastar en silencio; los proveedores con precios sin verificar disparan un aviso
  en voz alta.

> El corpus de este repo se ingirió con un reparto deliberado: el libro más denso
> en matemática vía Anthropic (Opus/Sonnet/Haiku, Batch API), y el resto vía
> Llama-3.3-70B por OpenRouter — una ruta ~10× más barata para el grueso.

---

## Almacenes de datos

| Almacén | Guarda | Notas |
|---|---|---|
| **Qdrant** | Vectores de fragmentos (`bge-m3`, 1024-dim) + payload | Colección `riskrag`, con índice de payload en `risk_types` para filtrado `MatchAny`. Los upserts van en lotes (256/petición). |
| **Neo4j** | Entidades, relaciones, comunidades | `MERGE` idempotente; cada arista lleva procedencia `chunk_id` + `doc_id`. |
| **SQLite** | Caché de extracción | Por contenido (`sha256(texto‖modelo‖ontología)`); hace la ingesta reanudable y las re-ejecuciones gratis. |

Qdrant y Neo4j corren localmente vía `docker-compose.yml`.

---

## Cómo ejecutarlo

**Requisitos:** Python 3.12, Docker Desktop, y un `.env` con las API keys del/los
proveedor(es) de LLM que uses (ver `domain/config.py` para las variables).

```bash
# 1. Levantar la base vectorial y la base de grafo
docker compose up -d               # Qdrant :6333, Neo4j :7687/:7474

# 2. Instalar dependencias
pip install -r requirements-local.txt

# 3. Ingerir un documento (dry-run offline primero — cuesta $0)
cd rag_risk_pipeline
python -m pipeline.run_all --doc ../artifacts/<doc_id> --dry-run
python -m pipeline.run_all --doc ../artifacts/<doc_id> --yes

# 4. Levantar la web de consulta
python -m uvicorn webapp.query:app --host 127.0.0.1 --port 8000
# abrir http://127.0.0.1:8000
```

Las etapas de OCR (MinerU + olmOCR) requieren una GPU NVIDIA y están pensadas para
correr en Colab/Kaggle — ver `rag_risk_pipeline/notebooks/`. Los embeddings
(`bge-m3`) corren en CPU, solo más lento.

También hay una **web de ingesta** (`webapp/app.py`) — una página para subir un
PDF, elegir su tipo de riesgo y ver el progreso — que ejecuta el mismo pipeline por
debajo.

---

## Pruebas

```bash
cd rag_risk_pipeline
python -m pytest -q          # la mayoría no necesita GPU ni servicios vivos
```

La suite cubre el chunking, el `math_intensity`, la conformidad con JSON Schema, el
clasificador zero-shot, los modos de recuperación, la compuerta de coste, el
cableado multi-proveedor y el agente (herramientas, bucle ReAct, planificador
condicional, guardarraíles de la política LLM y trazado). Los tests del agente
usan dobles de principio a fin —sin red, sin LLM, sin stores vivos—, así que
`tests/test_agent.py` corre en aproximadamente un segundo:

```bash
python -m pytest tests/test_agent.py tests/test_architecture.py -q
```

`test_architecture.py` es la compuerta de gobernanza: hace fallar el build si
`domain/` importa infraestructura, si `langgraph` se escapa de `agent/`, o si
`retrieval/` empieza a depender del agente.

---

## Principios de diseño

1. **Aislamiento por defecto.** El aislamiento por tipo de riesgo está activo salvo
   que el usuario pida explícitamente una consulta cruzada. Se aplica en la
   consulta *y* se re-verifica sobre el resultado, así que no se cuela por la
   puerta de atrás.
2. **Procedencia obligatoria.** Cada entidad y relación se ancla al fragmento y
   documento del que salió; la UI cita documento y página, nunca un id de fragmento.
3. **Ontología cerrada.** La taxonomía es del proyecto, no del modelo. El LLM
   rellena un esquema fijo; un segundo cinturón (validación JSON Schema) descarta
   lo malformado.
4. **Nada de gasto silencioso.** La compuerta de coste proyecta y confirma antes de
   cualquier llamada de pago, y es cache-aware para no re-cobrar trabajo cacheado.
5. **Honestidad antes que fluidez.** Cuando el corpus no tiene la respuesta, el
   sistema lo dice en vez de improvisar.

---

*Las notas a nivel de componente están en
[`rag_risk_pipeline/README.md`](rag_risk_pipeline/README.md); la arquitectura y los
documentos de producto están en [`docs/`](docs/).*
