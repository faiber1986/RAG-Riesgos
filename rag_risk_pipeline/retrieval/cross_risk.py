"""Consulta cruzada bidireccional (T031, FR-14, principio §honestidad).

Responde «¿cómo el riesgo de mercado amplifica el de liquidez?» recorriendo las
aristas `AMPLIFIES`/`TRANSMITS_TO` entre tipos de riesgo en **ambos sentidos** y
devolviendo fragmentos de **los dos lados** del corpus, con los mecanismos
nombrados. Si no hay arista directa, busca un camino transitivo entre entidades
antes de declarar ausencia. Solo declara «no hay relación» cuando no existe ni
arista ni camino (nunca la fabrica).

Es el único modo en que el aislamiento se suelta —y solo con `cross_risk=True`
explícito (principio I)—: los fragmentos de cada lado se recuperan aislados a su
propio tipo y luego se combinan.
"""
from __future__ import annotations

from domain.confidence import EVIDENCE_FLOOR
from domain.contracts import Fragment, RetrievalResult, TraversedEdge
from domain.risk_filter import RiskFilter


class CrossRiskRetriever:
    """Implementa el modo `cross_risk`. Recibe vector_store y graph_store."""

    def __init__(self, vector_store, graph_store, threshold: float = EVIDENCE_FLOOR,
                 per_side: int = 4) -> None:
        self._vs = vector_store
        self._gs = graph_store
        self._threshold = threshold
        self._per_side = per_side

    def retrieve(self, query: str, type_a: str, type_b: str) -> RetrievalResult:
        edges_raw = self._gs.cross_risk_edges(type_a, type_b)
        edges = tuple(
            TraversedEdge(type=e["type"], source=e["source"], target=e["target"],
                          mechanism=e.get("mechanism"),
                          # La marca la trae el grafo. Toda arista entre dos
                          # RiskType es semilla hoy, pero afirmarlo aquí a mano
                          # convertiría SM-6 en una tautología.
                          seeded=bool(e.get("seeded", True)))
            for e in edges_raw
        )

        # Camino transitivo entre entidades si no hay arista directa (FR-14).
        if not edges:
            edges = self._path_edges(type_a, type_b)
            if not edges:
                # Ni arista ni camino: se declara la ausencia, no se inventa.
                return RetrievalResult(answerable=False, mode_used="cross_risk",
                                       risk_types_touched=(type_a, type_b))

        # Fragmentos de AMBOS lados: cada uno aislado a su propio tipo, luego se unen.
        frags = self._side(query, type_a) + self._side(query, type_b)
        if not frags:
            return RetrievalResult(answerable=False, mode_used="cross_risk",
                                   risk_types_touched=(type_a, type_b),
                                   edges_traversed=edges)

        return RetrievalResult(
            answerable=True,
            mode_used="cross_risk",
            risk_types_touched=(type_a, type_b),
            fragments=tuple(frags),
            edges_traversed=edges,
        )

    def _path_edges(self, type_a: str, type_b: str) -> tuple[TraversedEdge, ...]:
        """Aristas del camino transitivo, si el store sabe darlas.

        Un store que solo implemente `entity_path` (nombres de nodos) sigue
        funcionando: la respuesta se sostiene igual, simplemente no aporta
        aristas auditables y por tanto no cuenta para SM-6. Se degrada en vez de
        romper porque el camino es un fallback de FR-14, no una promesa de
        instrumentación.
        """
        rich = getattr(self._gs, "entity_path_edges", None)
        if rich is not None:
            return tuple(
                TraversedEdge(type=e["type"], source=e["source"], target=e["target"],
                              mechanism=e.get("mechanism"),
                              seeded=bool(e.get("seeded", False)))
                for e in rich(type_a, type_b)
            )
        # Sin aristas: solo se comprueba que EXISTA camino, como antes.
        return (TraversedEdge(type="PATH", source=type_a, target=type_b, seeded=False),) \
            if self._gs.entity_path(type_a, type_b) else ()

    def _side(self, query: str, risk_type: str) -> list[Fragment]:
        hits = self._vs.search(query, self._per_side, RiskFilter.isolated(risk_type))
        out: list[Fragment] = []
        for h in hits:
            if h.get("score", 0.0) < self._threshold:
                continue
            p = h.get("payload", {})
            out.append(Fragment(
                document_title=p.get("document_title") or p.get("source_file") or p.get("doc_id", "?"),
                page_start=int(p.get("page_start", 0) or 0),
                page_end=int(p.get("page_end", 0) or 0),
                text=p.get("text", ""),
                risk_types=tuple(p.get("risk_types") or []),
                score=h.get("score"),
                # El id del punto de Qdrant es el chunk_id (ver local.py).
                chunk_id=p.get("chunk_id") or h.get("id"),
            ))
        return out
