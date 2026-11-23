"""Baseline vectorial puro (T040, AD-13, FR-20, SM-3).

El contrincante honesto del GraphRAG: mismo corpus, mismo embedder, mismo store,
mismo umbral y mismo presupuesto de fragmentos — pero **sin grafo**. Si el grafo
no le gana a esto, el grafo no está aportando nada y hay que decirlo.

Tres decisiones que definen lo que significa "honesto" aquí:

1. **Sin filtro en las cruzadas (FR-20).** El baseline se construye para poder
   ganar. Un baseline al que se le prohíbe mirar fuera de un tipo de riesgo
   perdería las cruzadas por construcción, y compararse contra un rival atado no
   demuestra nada. En modo cruzado la búsqueda va sin `RiskFilter`, con acceso a
   todo el corpus; el GraphRAG, en cambio, recupera cada lado por separado y los
   une. Ahí es donde debe demostrar que el grafo sirve.

2. **Sin reequilibrado.** Al no filtrar, la búsqueda densa puede devolver los
   ocho fragmentos de un solo lado del par. No se corrige: ese sesgo ES el
   resultado que SM-1 y SM-3 miden. Reequilibrar a mano sería reintroducir por
   la puerta de atrás el conocimiento del par que el baseline no tiene.

3. **Sin estado compartido (AD-13).** No recibe `graph_store`, no lo importa y
   no puede tocarlo. Su `edges_traversed` está siempre vacío, que es justamente
   lo que un sistema sin grafo puede ofrecer: cero mecanismos con nombre.

Sobre el modo global: un sistema sin grafo no tiene comunidades ni resúmenes, así
que lo mejor que puede hacer ante una pregunta temática es una búsqueda densa
amplia. Se implementa así, en vez de devolver `answerable=False`, porque
declararse incapaz sería regalarle el modo al GraphRAG en lugar de medirlo.
"""
from __future__ import annotations

from domain.confidence import EVIDENCE_FLOOR
from domain.contracts import Fragment, RetrievalResult
from domain.risk_filter import RiskFilter

# Presupuesto por modo, alineado con los retrievers del grafo para que la
# comparación no la decida el número de fragmentos: local usa top_k=8 y cruzada
# recupera per_side=4 por cada uno de los dos lados, también 8 en total.
_TOP_K_LOCAL = 8
_TOP_K_CROSS = 8
# El modo global del grafo devuelve resúmenes de comunidad, más densos que un
# chunk. Se le da al baseline un presupuesto mayor de fragmentos sueltos para
# que pueda cubrir un tema; es la ventaja que compensa no tener resúmenes.
_TOP_K_GLOBAL = 12


class VectorOnlyRetriever:
    """Recuperación densa sola, contra el mismo puerto que el GraphRAG.

    `retrieve` sigue la firma unificada de `contracts/retriever.md` porque el
    baseline sustituye al sistema entero (router incluido), no a una de sus
    piezas: la evaluación le pasa la misma pregunta y el mismo modo que le
    pasaría al agente.
    """

    def __init__(self, vector_store, threshold: float = EVIDENCE_FLOOR) -> None:
        self._vs = vector_store
        # Mismo umbral que LocalRetriever: si el baseline se rindiera con otro
        # criterio, las tasas de abstención no serían comparables.
        self._threshold = threshold

    def retrieve(self, query: str, mode: str = "local", risk_type: str | None = None,
                 cross_risk: bool = False, top_k: int | None = None) -> RetrievalResult:
        if cross_risk or mode == "cross_risk":
            return self._search(query, RiskFilter.crossing(),
                                top_k or _TOP_K_CROSS, "cross_risk")
        if mode == "global":
            # Sin tipo, el tema es todo el corpus: sigue siendo una búsqueda densa.
            rf = RiskFilter.isolated(risk_type) if risk_type else RiskFilter.crossing()
            return self._search(query, rf, top_k or _TOP_K_GLOBAL, "global")
        if not risk_type:
            # Local sin tipo no es aislamiento, es ausencia de filtro. Se dice en
            # voz alta en vez de silenciarlo (principio IV).
            return self._search(query, RiskFilter.crossing(), top_k or _TOP_K_LOCAL, "local")
        return self._search(query, RiskFilter.isolated(risk_type),
                            top_k or _TOP_K_LOCAL, "local")

    # --- interno ---------------------------------------------------------
    def _search(self, query: str, risk_filter: RiskFilter, top_k: int,
                mode_used: str) -> RetrievalResult:
        hits = self._vs.search(query, top_k, risk_filter)
        strong = [h for h in hits if h.get("score", 0.0) >= self._threshold]
        if not strong:
            # La honestidad ante la ausencia también rige para el baseline
            # (SM-C3): si no, su fidelidad saldría inflada por respuestas
            # construidas sobre ruido.
            return RetrievalResult(answerable=False, mode_used=mode_used)

        fragments = tuple(self._fragment(h) for h in strong)
        touched = tuple(sorted({rt for f in fragments for rt in f.risk_types}))
        return RetrievalResult(
            answerable=True,
            mode_used=mode_used,
            risk_types_touched=touched,
            fragments=fragments,
            # Sin grafo no hay aristas. Nunca se rellena: es el hueco que el
            # GraphRAG tiene que justificar (SM-6).
            edges_traversed=(),
        )

    @staticmethod
    def _fragment(hit: dict) -> Fragment:
        p = hit.get("payload", {})
        return Fragment(
            document_title=p.get("document_title") or p.get("source_file") or p.get("doc_id", "?"),
            page_start=int(p.get("page_start", 0) or 0),
            page_end=int(p.get("page_end", 0) or 0),
            text=p.get("text", ""),
            risk_types=tuple(p.get("risk_types") or []),
            score=hit.get("score"),
            # El id del punto de Qdrant es el chunk_id (ver local.py).
            chunk_id=p.get("chunk_id") or hit.get("id"),
        )
