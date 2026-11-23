# Addendum del PRD — profundidad técnica y alternativas descartadas

Complemento de `docs/prd.md`. Aquí vive el *cómo* y el *por qué no*; el PRD habla de capacidades. Entrada directa para `bmad-architecture`.

---

## Defectos verificados en el código existente

El pipeline `rag_risk_pipeline/` está bien construido, pero **dos propiedades que su README y su schema afirman no las proporciona el código.** Ambas verificadas leyendo el fuente. La arquitectura debe tratarlas como restricciones duras, no como mejoras opcionales.

### 1. La paginación nunca se pobló *(→ FR-21)*

```python
# chunking.py:53-60
_PAGE_MARK = re.compile(r"<!--\s*page[:=]\s*(\d+)\s*-->", re.IGNORECASE)
...
page = 1                    # <- por defecto
...
page = int(pm.group(1))     # <- solo si el marcador existe
```

`run_mineru.py:52` toma el `.md` que produce MinerU sin postprocesarlo, y ese Markdown **no contiene marcadores `<!-- page: N -->`**. Ningún componente los inserta.

Resultado: `page_start = page_end = 1` para los ~7.000 chunks. Sin excepción, sin error, sin log. `enrich()` copia esos valores al payload y el JSON Schema los acepta porque `minimum: 1` se cumple.

**La solución ya existe y nadie la conectó.** MinerU emite `content_list.json` con el índice de página de cada bloque, y el notebook `RiskRAG_Colab_todo_en_uno.ipynb` ya lo lee. La Fase C1 del plan ya lo emite como artefacto. Falta que `chunking.py` lo consuma en vez de buscar marcadores inexistentes.

### 2. `risk_type` es una propiedad del libro, no del chunk *(→ FR-22)*

```python
# orchestrate.py:77-88
doc_meta = { ..., "risk_type": args.risk_type, ... }   # <- argumento de CLI
payloads = [enrich(c, doc_meta) for c in chunks]        # <- copiado a los 7.000
```

Y el schema lo confirma: `"risk_type": {"type": "string", "enum": [...]}`. Un solo valor, no un array.

Lo que `chunk_metadata.schema.json` documenta como **«AISLAMIENTO PRIMARIO»** es, operativamente, un filtro por procedencia bibliográfica. El daño sobre este corpus es cuantificable:

| Documento | Carpeta | Etiqueta hoy | Cubre realmente | Páginas |
|---|---|---|---|---|
| Hull, *Risk Management and Financial Institutions* | `General/` | `generic_rm` | market, credit, operational, liquidity | 830 |
| McNeil, Frey & Embrechts, *QRM* | `General/` | `generic_rm` | market, credit, operational | 554 |

**1.384 páginas, el 27% del corpus**, invisibles a cualquier consulta filtrada. Y FR-11 pasaría su test de aislamiento mientras tanto, porque efectivamente no devuelve chunks de otro `risk_type`.

**Consecuencia para la arquitectura:** el contrato estricto de `chunk_metadata.schema.json` **debe migrarse** a `risk_types: string[]` + `primary_risk_type`. Esto revierte una restricción del plan original («el contrato estricto no se toca»). Se revierte a conciencia: sin la migración, el aislamiento es teatro.

Implica además reconstruir los índices de payload de Qdrant para soportar pertenencia a conjunto (`MatchAny`) en vez de igualdad (`MatchValue`).

### 3. El baseline de comparación estaba tullido *(→ FR-20)*

```python
# ingest_qdrant.py
def search(client, model, query, risk_type, ...):
    """Retrieval con aislamiento OBLIGATORIO por risk_type."""
    must = [FieldCondition(key="risk_type", match=MatchValue(value=risk_type))]
```

Esa obligación es correcta para el producto y **desastrosa como baseline**: un rival que no puede devolver chunks de dos tipos de riesgo no puede responder una pregunta cruzada. El baseline debe invocar recuperación vectorial *sin* el filtro forzado.

---

## Alternativas descartadas, con su razón

### Microsoft GraphRAG como paquete

**Descartado.** Impone su propio chunking y persiste en Parquet. Adoptarlo significaría (a) que un chunker genérico partiera derivaciones de Merton por la mitad, y (b) perder el aislamiento por `risk_type` que hoy vive como índice de payload en Qdrant.

El argumento decisivo es otro: **MS GraphRAG exige reconstruir el grafo completo para incorporar datos nuevos.** Para un proyecto donde la ontología se va a refinar tras la compuerta del primer libro, eso es inaceptable.

Coste de indexación reportado: $20–40 por millón de tokens con GPT-4o → **$60–160** sobre este corpus. Nuestro diseño enrutado: ~$22.

**Sí se adoptan sus dos buenas ideas:** comunidades jerárquicas por Leiden, y la distinción entre búsqueda local y global.

### LightRAG como paquete

**Descartado por la misma razón estructural** (chunking y persistencia propios), pese a ser dramáticamente más barato (~$0,50 por millón de tokens).

Su propiedad valiosa —actualización incremental sin reconstruir— la obtenemos por otra vía: **la caché direccionada por contenido** (FR-4), con clave `sha256(chunk_text + ontology_version + model_id)`. Nos da el incremental de LightRAG sin adoptar LightRAG.

### `leidenalg` + `python-igraph` para detección de comunidades

**Descartado.** Era el fallback previsto por si `gds.leiden` no estaba en Community Edition. La documentación de Neo4j lo desmiente: Community *«includes all algorithms»*; sus límites son concurrencia a 4 núcleos y catálogo de 3 modelos, irrelevantes en un grafo de miles de nodos.

Se evita así introducir dependencias nativas en Windows.

### Traducir los nombres de entidad al español

**Descartado.** Rompe la trazabilidad: el chunk fuente dice `LGD` y el nodo diría «Pérdida dado el incumplimiento». Además, la traducción de terminología técnica es una fuente de deriva silenciosa entre ejecuciones.

**En su lugar:** `canonical_name` en inglés + campo `aliases[]` con la forma en español. La recuperación densa cruza idiomas por sí sola gracias al modelo multilingüe.

### Extracción abierta (schema-free)

**Descartado por evidencia, no por gusto.** En dominios profesionales —finanzas entre ellos— produce «tasas bajas de reconocimiento de entidades, semántica difusa y ruido excesivo». La ontología actúa como *contrato semántico*: gobierna qué entidades pueden producirse y cómo pueden relacionarse.

---

## Mecanismos y transporte

### Enrutado por `math_intensity` → modelo

| `math_intensity` | Modelo | Justificación |
|---|---|---|
| `high` | `claude-opus-4-8` | Cópulas de McNeil, derivación de Merton |
| `medium` | `claude-sonnet-5` | |
| `low` | `claude-haiku-4-5` | Prosa regulatoria, prólogos, casos de estudio |

El campo ya lo calcula `chunking.enrich()` por chunk. No hay trabajo nuevo de clasificación.

### Cuatro palancas de coste — descomposición corregida

> **Corregido en rev. 2.** La versión anterior atribuía el salto $122→$22 al enrutado por sí solo, y luego listaba caching y batch como palancas *adicionales*. Multiplicadas darían ~$6, no $22. El total es defendible; la atribución era incoherente. Aquí está el cálculo honesto.

Punto de partida y llegada, ambos **ya con Batch API aplicado** (la ingesta no es interactiva; no hay razón para pagar precio de tiempo real):

| Escenario | Coste |
|---|---|
| Todo Opus 4.8, batch, **sin** caching de ontología | **~$122** |
| Enrutado + caching de ontología, batch | **~$22** |

El factor ~5,5× que separa ambas cifras lo producen **el enrutado y el caching actuando juntos**, no cada uno por su cuenta:

| Palanca | Qué hace | Sobre qué actúa |
|---|---|---|
| **Batch API** (50%) | Aplicada en ambas cifras | Todo el gasto |
| **Enrutado por modelo** | Baja el precio unitario del 60% de los chunks | Tokens de contenido y de salida |
| **Prompt caching de la ontología** | Baja a 0,1× el prefijo repetido | Los ~31M tokens de prefijo idéntico |
| **Caché direccionada por contenido** | **No abarata la primera pasada** | Solo el re-trabajo |

El caching no es una optimización, es **obligatorio**: sin él, la ontología + few-shots (~4.500 tokens) se re-facturan en cada uno de los ~7.000 chunks. Son ~31M tokens de prefijo idéntico, más que todo el contenido del corpus.

**Fragilidad.** El reparto 60/25/15 de `math_intensity` es totalmente portante. Con 20/30/50 —plausible para McNeil, Merton y Jorion— el coste rebasa el techo duro de $60 y la ingesta se detiene sola. La compuerta tras el primer documento existe para medir ese reparto antes de gastar el 90% restante.

### El fallo silencioso del prompt caching

El prefijo mínimo cacheable es de **4.096 tokens** en Opus 4.8 y Haiku 4.5, y **2.048** en Sonnet 5. Si la ontología queda por debajo:

- **no cachea**,
- **no da error**,
- solo aparece `cache_creation_input_tokens: 0`.

Debe verificarse contando tokens antes de la primera ejecución, y rellenarse con few-shots hasta superar el umbral. Es la trampa más cara de todo el diseño.

### Detalles de la API que muerden

- `temperature`, `top_p` y `top_k` devuelven **400** en Opus 4.8 y Sonnet 5. No usarlos; la variabilidad se dirige por prompt.
- **Sonnet 5 corre *adaptive thinking* si se omite el campo `thinking`.** Para extracción determinista y barata hay que declarar `thinking: {"type": "disabled"}` explícitamente. Omitirlo multiplica el gasto sin avisar.
- Los resultados de la Batch API **llegan en cualquier orden**. Indexar por `custom_id`, jamás por posición.
- Salida estructurada vía `output_config.format` con JSON Schema. Soportada en los tres modelos elegidos y compatible con Batch.

---

## Semilla determinista de aristas cruzadas

Cada arista lleva `mechanism` y `source`. **Nótese la bidireccionalidad entre `market` y `liquidity`** — es la corrección que trae el brief.

| Origen | Arista | Destino | `mechanism` | Fuente |
|---|---|---|---|---|
| `market` | `AMPLIFIES` | `liquidity` | `margin_spiral` | Brunnermeier & Pedersen, RFS 2009 |
| `market` | `AMPLIFIES` | `liquidity` | `loss_spiral` | Brunnermeier & Pedersen, RFS 2009 |
| `liquidity` | `AMPLIFIES` | `market` | `fire_sale` | Brunnermeier & Pedersen 2009; PLOS One 2016 |
| `credit` | `AMPLIFIES` | `counterparty` | `wrong_way_risk` | BIS, Counterparty credit risk in Basel III |
| `counterparty` | `TRANSMITS_TO` | `credit` | `default_contagion` | BIS |
| `operational` | `TRANSMITS_TO` | `legal` | `conduct_failure` | Basilea, principios de riesgo operativo |

Definición regulatoria anclada para `wrong_way_risk`: el caso «donde la exposición aumenta cuando la calidad crediticia de la contraparte se deteriora».

---

## Deuda de evaluación conocida

- `context_recall` de RAGAS **exige respuesta de referencia**. El conjunto de oro no es opcional si se quiere esa métrica.
- `faithfulness` es *reference-free* y puede correrse sobre tráfico real.
- RAGAS ofrece una variante **sin juez LLM** (similitud de cadenas contra contextos de referencia conocidos), útil como comprobación barata y determinista en CI.
- **Ninguna métrica de RAGAS responde si el grafo aporta valor.** Eso solo lo dice el baseline vectorial (FR-20).

---

## Sizing

| Magnitud | Valor | Confianza |
|---|---|---|
| Páginas del corpus | ~5.150 | medida (9 de 13 docs), estimada en el resto |
| Tokens de contenido | 3–4M | estimada |
| Chunks (objetivo 512 tokens) | ~7.000 | estimada |
| Reparto `math_intensity` | 60/25/15 | **hipótesis sin medir** |
| Coste de ingesta | ~$22 | derivado de la hipótesis anterior |

La compuerta tras el primer documento existe para convertir la fila «hipótesis sin medir» en un dato antes de gastar el 90% restante.
