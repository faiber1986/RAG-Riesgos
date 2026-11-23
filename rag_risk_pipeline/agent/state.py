"""Estado compartido del agente y sus utilidades puras (SPEC agentic §6).

Este módulo NO importa LangGraph a propósito: el estado es un `TypedDict` de la
librería estándar y las funciones que lo leen son puras. Así se puede razonar
—y testear— la acumulación de evidencia sin arrancar un grafo. `graph.py` es el
único que conoce el framework.

La pieza crítica del SPEC: `retrieved_fragments` **acumula entre iteraciones**.
Cada nodo lee el historial COMPLETO, no la salida del nodo anterior. Por eso la
deduplicación vive aquí y no dentro de un nodo: dos herramientas distintas
pueden devolver la misma página, y esa página no debe contar dos veces ni para
la confianza ni para la síntesis.
"""
from __future__ import annotations

from typing import TypedDict

from domain.confidence import score_evidence
from domain.contracts import Fragment, ToolObservation


class AgentState(TypedDict, total=False):
    """Lo que viaja entre nodos del grafo."""

    # --- Entrada ---
    original_question: str
    cross_risk_allowed: bool          # opt-in explícito del usuario (principio I)
    inferred_risk_type: str | None
    candidate_types: tuple[str, ...]

    # --- Planificación (solo si se disparó la descomposición, RF-02) ---
    sub_questions: list[str]
    cursor: int                       # sub-pregunta en curso
    decomposed: bool

    # --- Bucle ReAct ---
    observations: list[ToolObservation]
    retrieved_fragments: list[Fragment]
    iteration_count: int              # llamadas a herramienta en TODA la consulta
    sub_iteration: int                # llamadas para la sub-pregunta en curso
    confidence_score: float | None

    # --- Salida ---
    answerable: bool
    answer: str | None
    mode_used: str
    exhausted: bool                   # se agotó el presupuesto sin superar el umbral


def _key(f: Fragment) -> tuple:
    """Identidad de un fragmento a efectos de duplicado: misma página del mismo
    documento y mismo arranque de texto. No se usa el objeto entero porque el
    `score` puede diferir entre dos recuperaciones del mismo pasaje."""
    return (f.document_title, f.page_start, f.page_end, f.text[:160])


def dedupe(fragments) -> list[Fragment]:
    """Une fragmentos conservando el orden de llegada y el MEJOR score.

    Conservar el mejor score importa: si la primera herramienta rozó un pasaje y
    la segunda lo trajo con fuerza, la confianza debe reflejar la segunda.
    """
    best: dict[tuple, Fragment] = {}
    for f in fragments:
        k = _key(f)
        prev = best.get(k)
        if prev is None:
            best[k] = f
        elif (f.score or 0.0) > (prev.score or 0.0):
            best[k] = f
    return list(best.values())


def current_question(state: AgentState) -> str:
    """La pregunta que el agente está resolviendo ahora mismo.

    Sin descomposición es la original; con descomposición, la sub-pregunta bajo
    el cursor. Es también la clave con la que se agrupan las observaciones.
    """
    subs = state.get("sub_questions") or []
    if not subs:
        return state.get("original_question", "")
    return subs[min(state.get("cursor", 0), len(subs) - 1)]


def observations_for(state: AgentState, question: str) -> list[ToolObservation]:
    """Observaciones de UNA sub-pregunta. La agrupación es por el texto de la
    consulta que se le pasó a la herramienta, así que no hace falta un campo
    extra que mantener sincronizado."""
    return [o for o in state.get("observations", []) if o.call.query == question]


def fragments_for(state: AgentState, question: str) -> list[Fragment]:
    """Evidencia acumulada para UNA sub-pregunta, ya deduplicada."""
    frags = [f for o in observations_for(state, question) for f in o.fragments]
    return dedupe(frags)


def confidence_for(state: AgentState, question: str) -> float:
    """Confianza sobre la evidencia ACUMULADA de una sub-pregunta.

    No es el máximo de las confianzas por herramienta: dos recuperaciones
    mediocres pero complementarias pueden sumar cobertura y superar el umbral
    juntas. Eso es exactamente lo que el router de un solo disparo no podía ver.
    """
    frags = fragments_for(state, question)
    return score_evidence(tuple(frags), answerable=bool(frags))


def overall_confidence(state: AgentState) -> float:
    """Confianza de la consulta completa.

    Con descomposición se toma el MÍNIMO entre sub-preguntas: una respuesta de
    dos partes vale lo que vale su parte peor documentada. Reportar el promedio
    escondería que una mitad no se encontró.
    """
    subs = state.get("sub_questions") or [state.get("original_question", "")]
    scores = [confidence_for(state, q) for q in subs]
    return round(min(scores), 4) if scores else 0.0


def all_fragments(state: AgentState) -> list[Fragment]:
    """Toda la evidencia de la consulta, deduplicada y ordenada por score."""
    frags = dedupe([f for o in state.get("observations", []) for f in o.fragments])
    return sorted(frags, key=lambda f: -(f.score or 0.0))


def all_edges(state: AgentState) -> list:
    """Mecanismos del grafo recorridos, sin repetir (transparencia FR-14)."""
    seen, out = set(), []
    for o in state.get("observations", []):
        for e in o.edges_traversed:
            k = (e.type, e.source, e.target)
            if k not in seen:
                seen.add(k)
                out.append(e)
    return out


def risk_types_touched(state: AgentState) -> tuple[str, ...]:
    return tuple(sorted({rt for o in state.get("observations", [])
                         for rt in o.risk_types_touched}))


def modes_used(state: AgentState) -> tuple[str, ...]:
    """Herramientas efectivamente invocadas, en orden de primera aparición."""
    out: list[str] = []
    for o in state.get("observations", []):
        if o.call.tool not in out:
            out.append(o.call.tool)
    return tuple(out)
