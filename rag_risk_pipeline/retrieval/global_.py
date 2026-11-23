"""Búsqueda global (T032, FR-13, principio §honestidad).

Responde preguntas temáticas («¿qué dice el corpus sobre X?») a partir de los
resúmenes de Comunidad del nivel N, filtrados por el Tipo de Riesgo inferido —el
aislamiento sigue activo (principio I)—. Si no hay comunidades resumidas para
ese tipo, lo declara en vez de improvisar.
"""
from __future__ import annotations

from domain.contracts import Fragment, RetrievalResult
from domain.risk_filter import RiskFilter


class GlobalRetriever:
    """Implementa el modo `global`. Recibe un graph_store con resúmenes de comunidad."""

    def __init__(self, graph_store, level: int = 0) -> None:
        self._gs = graph_store
        self._level = level

    def retrieve(self, query: str, risk_filter: RiskFilter) -> RetrievalResult:
        # El tipo permitido por el filtro define el tema (aislamiento, principio I).
        if not risk_filter.active or not risk_filter.allowed:
            # Global sin tipo no está soportado: exige un tema (tipo de riesgo).
            return RetrievalResult(answerable=False, mode_used="global")
        risk_type = risk_filter.allowed[0]

        comms = self._gs.communities_by_risk_type(risk_type, self._level)
        if not comms:
            return RetrievalResult(answerable=False, mode_used="global",
                                   risk_types_touched=(risk_type,))

        # Cada resumen de comunidad es un "fragmento" temático; su procedencia es
        # la comunidad (no una página): document_title identifica la comunidad.
        frags = tuple(
            Fragment(
                document_title=f"Comunidad {c['community_id']} ({c.get('size','?')} conceptos)",
                page_start=0, page_end=0,
                text=c["summary"],
                risk_types=(c["dominant_risk_type"],),
            )
            for c in comms
        )
        return RetrievalResult(answerable=True, mode_used="global",
                               risk_types_touched=(risk_type,), fragments=frags)
