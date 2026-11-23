# Quickstart — levantar y validar de extremo a extremo

Guía de validación, no de implementación. Prueba que la feature funciona sobre el
documento más pequeño (Merton, 22 páginas) antes de tocar el corpus completo.

## Prerrequisitos

- Docker corriendo (Neo4j + Qdrant).
- Venv en Python 3.12 con `requirements-local.txt` instalado (ya hecho en Fase 0).
- `.env` con `ANTHROPIC_API_KEY` (verificado con `scripts/check_env.py`).
- Artefactos de Colab para Merton: `document.md` + `content_list.json`. **La
  conversión PDF→Markdown corre en Colab (GPU), una sola vez.**

## 1. Levantar la infraestructura

```
docker compose up -d
```

Esperado: Neo4j en `:7474`/`:7687`, Qdrant en `:6333`. El arranque del sistema
ejecuta el bootstrap de AD-15 (`gds.version()` + `gds.leiden.stream` sobre 3
nodos) y crea los constraints de unicidad. **Si GDS no carga, aborta con el
mensaje de configuración exacto que falta** — no continúa en silencio (resuelve U2).

## 2. Sembrar la taxonomía determinista

```
python -m pipeline.seed
```

Esperado: 8 nodos `RiskType` y las 6 aristas cruzadas de `seeds/risk_edges.yaml`,
con procedencia sentinela (`doc_id="seed"`). Verificar en el navegador de Neo4j:
`MATCH (:RiskType)-[r:AMPLIFIES]->(:RiskType) RETURN r` devuelve el bucle
market↔liquidity en **ambos sentidos**.

## 3. Ingesta de un documento (Merton)

```
python -m pipeline.run_all --doc merton --dry-run     # proyección de coste, cero gasto
python -m pipeline.run_all --doc merton               # real, con confirmacion
```

Esperado, en orden:
- `pagemap` produce `page_index.json` desde `content_list.json` (resuelve U1). Si
  falta el mapeo, **aborta** (principio IV).
- `chunking` → `chunks.json` (valida contra `chunk_partial.schema.json`).
- `classify` → `chunks_classified.json` con `risk_types[]` inferidos por bge-m3,
  **sin llamadas a la API** (AD-16).
- `cost_gate` proyecta el coste con `count_tokens` y pide confirmación.
- `graph_extract` corre el Batch, con `cache_control ttl:1h` y `custom_id=chunk_id`.
- upsert idempotente a Neo4j; embed+upsert a Qdrant.

## 4. Verificaciones de aceptación

| Comprobación | Cómo | Principio / FR |
|---|---|---|
| Paginación real | `SM-7`: <5% de chunks con `page_start=1` | IV / FR-21 |
| Procedencia total | aserción: toda arista tiene `chunk_id`+`doc_id` | II / FR-5 |
| Merton → crédito | `MATCH (:Model {canonical_name:"Merton"})-[:APPLIES_TO]->(rt:RiskType) RETURN rt.name` → `credit` | — |
| Idempotencia | re-ingerir Merton deja el grafo idéntico (mismo conteo de nodos/aristas) | AD-8 |
| Aislamiento | consulta a `risk_type="credit"` sin `cross_risk` no devuelve chunks de otro tipo (aserción) | I / FR-11 |

## 5. Consulta cruzada (la prueba de valor)

```
python -m retrieval.query "¿Cómo el riesgo de mercado amplifica el de liquidez?" --cross-risk
```

Esperado: recorre `AMPLIFIES` en ambos sentidos y devuelve fragmentos de **ambos**
lados del corpus (mercado y liquidez), nombrando los mecanismos, con cita de
página. Si se hace sobre el corpus completo, no solo sobre Merton.

## 6. Evaluación

```
python -m eval.run_eval          # RAGAS + baseline vectorial
```

Esperado: reporte con `faithfulness` (SM-2), `context_recall` del grafo vs
baseline sin filtro en cruzadas (SM-3), y el % de aristas cruzadas descubiertas
por el LLM (SM-6). **Si SM-6 sale baja, el grafo no compra lo que la demo enseña**
— señal para revisar la ontología antes del corpus completo.

## Compuerta de coste (corpus completo)

`run_all --all` procesa los 13 libros pero **se detiene tras Jorion** (el primero)
y presenta coste real vs proyectado y el reparto medido de `math_intensity`
(resuelve U3) antes de gastar el resto.
