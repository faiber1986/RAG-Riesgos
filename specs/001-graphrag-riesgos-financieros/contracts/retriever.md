# Contrato del retriever

Interfaz que `retrieval/` expone a la webapp y a la evaluación. Es el puerto que
tanto `GraphRetriever` como `VectorOnlyRetriever` (baseline, AD-13) implementan.

## Puerto

```
retrieve(query: str, mode: "local"|"global"|"cross_risk"|"auto",
         risk_type: str | None,
         cross_risk: bool = False) -> RetrievalResult
```

## Reglas del contrato (compuertas de la constitución)

1. **Aislamiento por defecto (principio I, FR-11).** Si `cross_risk` es `False`,
   el resultado solo contiene fragmentos cuyos `risk_types` incluyen `risk_type`.
   Esto se aplica **también** a los fragmentos alcanzados por expansión del grafo,
   no solo a la recuperación inicial (AD-4, FR-23). Renunciar al aislamiento exige
   `cross_risk=True` explícito; nunca ocurre por omisión.

2. **Procedencia legible (principio II, FR-17).** Cada fragmento del resultado
   trae `document_title` y `(page_start, page_end)` reales, no un `chunk_id`. Para
   una arista sentinela, la procedencia es su `source` bibliográfico, no una página.

3. **Consulta cruzada bidireccional (FR-14).** En modo `cross_risk`, el recorrido
   sigue aristas `AMPLIFIES`/`TRANSMITS_TO` en **ambos sentidos**. Si no hay arista
   directa, busca camino entre entidades antes de declarar ausencia de relación.
   Solo declara «no hay relación» cuando no existe ni arista ni camino.

4. **Honestidad ante la ausencia (principio, SM-C3, FR-17).** Cuando ningún
   fragmento supera el umbral de confianza, el resultado lo declara explícitamente
   (`answerable: false`). No se improvisa una respuesta.

## Forma del resultado

```
RetrievalResult:
  answerable: bool
  mode_used: "local"|"global"|"cross_risk"
  risk_types_touched: string[]          # qué tipos atravesó (para transparencia)
  fragments: [
    { document_title, page_start, page_end, text, risk_types }
  ]
  edges_traversed: [                     # vacío salvo en cross_risk
    { type, source, target, mechanism, seeded: bool }
  ]
```

## Baseline (AD-13)

`VectorOnlyRetriever` implementa el mismo puerto pero **no** usa el grafo. En
preguntas cruzadas se construye **sin** `RiskFilter` (para poder devolver ambos
lados); en locales, con él. No comparte estado con `GraphRetriever`. Es la única
prueba honesta de que el grafo aporta valor (SM-3).
