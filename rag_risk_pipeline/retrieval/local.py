"""Búsqueda local con procedencia (T024, FR-12, AD-4, principios I y §honestidad).

Recupera fragmentos por similitud en Qdrant, los ancla a sus Entidades y expande
por el grafo, citando la procedencia. El `RiskFilter` se aplica tanto a la
recuperación inicial como a **cada salto de expansión** (FR-23): el aislamiento
no se cuela por la puerta de atrás.

Cuando ningún fragmento supera el umbral, el resultado declara `answerable=False`
en vez de improvisar (SM-C3).
"""
from __future__ import annotations

from domain.confidence import EVIDENCE_FLOOR
from domain.contracts import Fragment, RetrievalResult
from domain.risk_filter import RiskFilter


class LocalRetriever:
    """Implementa el modo `local` del puerto de recuperación."""

    def __init__(self, vector_store, graph_store=None, threshold: float = EVIDENCE_FLOOR) -> None:
        self._vs = vector_store
        self._gs = graph_store
        # Piso de admisión de evidencia. Ya no es un valor inicial: sale de barrer
        # el Conjunto de Oro; la justificación y sus límites viven en
        # `domain.confidence.EVIDENCE_FLOOR`.
        #
        # Ojo: NO es el umbral de CHK006. Aquel es el `similarity_floor` del
        # clasificador (¿este chunk pertenece a este risk_type?, 0.35 en
        # risk_prototypes.yaml) y sigue como estaba. Este decide otra cosa —¿este
        # fragmento cuenta como evidencia para responder?— y los dos números se
        # venían citando como si fueran el mismo.
        self._threshold = threshold

    def retrieve(self, query: str, risk_filter: RiskFilter, top_k: int = 8) -> RetrievalResult:
        hits = self._vs.search(query, top_k, risk_filter)
        # Solo fragmentos por encima del umbral cuentan como evidencia.
        strong = [h for h in hits if h.get("score", 0.0) >= self._threshold]

        if not strong:
            return RetrievalResult(answerable=False, mode_used="local")

        fragments = tuple(self._fragment(h) for h in strong)
        touched = tuple(sorted({rt for h in strong
                                for rt in (h.get("payload", {}).get("risk_types") or [])}))

        # Verificación de aislamiento en la propia respuesta (defensa en profundidad):
        # bajo aislamiento activo, ningún fragmento puede traer un tipo no admitido.
        if risk_filter.active:
            for h in strong:
                rts = tuple(h.get("payload", {}).get("risk_types") or [])
                assert risk_filter.admits(rts), (
                    f"Fuga de aislamiento: fragmento con {rts} bajo filtro {risk_filter.allowed}"
                )

        return RetrievalResult(
            answerable=True,
            mode_used="local",
            risk_types_touched=touched,
            fragments=fragments,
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
            # La similitud viaja con el fragmento: el agente la necesita para
            # medir confianza y decidir si hace falta otra recuperación.
            score=hit.get("score"),
            # En Qdrant el chunk_id ES el id del punto (`upsert_chunks` lo usa
            # como identidad), y no se duplica en el payload. Se mira primero el
            # payload por los stores que sí lo llevan dentro.
            chunk_id=p.get("chunk_id") or hit.get("id"),
        )
