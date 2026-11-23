"""Traducción del estado del agente a la forma JSON que ya consume la webapp.

Se mantiene EXACTAMENTE el contrato de `webapp/query.py` (`document_title`,
`pages`, `risk_types`, `text`) para que la UI y el sintetizador no cambien: el
agente sustituye a quien decide, no a quien presenta. Lo único que se añade es
el bloque `agent`, que es información nueva (la ruta de decisión) y no altera
nada de lo anterior.
"""
from __future__ import annotations

from domain.contracts import TOOL_CROSS, TOOL_GLOBAL, TOOL_LOCAL

from .state import AgentState, all_edges, modes_used, risk_types_touched

# Nombre de herramienta -> nombre de modo de siempre. La UI y los consumidores
# existentes del API hablan en modos (`local` | `cross_risk` | `global`); no se
# les cambia el vocabulario por dentro haber pasado a herramientas.
_TOOL_TO_MODE = {TOOL_LOCAL: "local", TOOL_CROSS: "cross_risk", TOOL_GLOBAL: "global"}


def _pages(f) -> str:
    return (f"pág. {f.page_start}" if f.page_start == f.page_end
            else f"págs. {f.page_start}–{f.page_end}")


def fragments_json(fragments) -> list[dict]:
    return [
        {
            "document_title": f.document_title,
            "pages": _pages(f),
            "page_start": f.page_start,
            "page_end": f.page_end,
            "risk_types": list(f.risk_types),
            "text": f.text,
            "score": f.score,
        }
        for f in fragments
    ]


def mechanisms_json(state: AgentState) -> list[dict]:
    return [
        {"source": e.source, "type": e.type, "target": e.target, "mechanism": e.mechanism}
        for e in all_edges(state)
    ]


def trace_json(state: AgentState) -> list[dict]:
    """La ruta de decisión, paso a paso (RF-05).

    Cada entrada responde a: qué se le preguntó a qué herramienta, por qué, qué
    devolvió y cuánto costó. Con esto se reconstruye cualquier consulta pasada.
    """
    steps = []
    for i, o in enumerate(state.get("observations", []), 1):
        steps.append({
            "step": i,
            "tool": o.call.tool,
            "query": o.call.query,
            "args": {k: v for k, v in (("risk_type", o.call.risk_type),
                                       ("type_a", o.call.type_a),
                                       ("type_b", o.call.type_b)) if v},
            "reason": o.call.reason,
            "answerable": o.answerable,
            "fragments": len(o.fragments),
            "edges": len(o.edges_traversed),
            "confidence": round(o.confidence, 4),
            "latency_ms": o.latency_ms,
            "error": o.error,
        })
    return steps


def agent_block(state: AgentState) -> dict:
    """Resumen de la decisión, para la UI y para la traza."""
    return {
        "iterations": state.get("iteration_count", 0),
        "confidence": state.get("confidence_score"),
        "decomposed": bool(state.get("decomposed")),
        "sub_questions": list(state.get("sub_questions") or []),
        "tools_used": list(modes_used(state)),
        # `exhausted` distingue «encontré evidencia sólida» de «se me acabó el
        # presupuesto y esto es lo mejor que tengo». La UI lo advierte al usuario
        # en vez de presentar ambas cosas como equivalentes.
        "exhausted": bool(state.get("exhausted")),
        "steps": trace_json(state),
    }


def to_response(state: AgentState) -> dict:
    """La respuesta completa de `/api/query`, compatible con la de hoy."""
    from .state import all_fragments

    fragments = state.get("retrieved_fragments") or all_fragments(state)
    modes = modes_used(state)
    resp = {
        "answerable": bool(state.get("answerable")),
        # `mode` conserva su significado de siempre (la primera estrategia, la
        # que el router habría elegido); `modes_used` es la lista completa
        # cuando hubo más de un salto — lo que el router no podía expresar.
        "mode": _TOOL_TO_MODE.get(modes[0], "local") if modes else "local",
        "modes_used": [_TOOL_TO_MODE.get(m, m) for m in modes],
        "inferred_risk_type": state.get("inferred_risk_type"),
        "risk_types_touched": list(risk_types_touched(state)),
        "fragments": fragments_json(fragments) if state.get("answerable") else [],
        "agent": agent_block(state),
    }
    mechs = mechanisms_json(state)
    if mechs:
        resp["mechanisms"] = mechs
    if state.get("answer"):
        resp["answer"] = state["answer"]
    if not resp["answerable"]:
        resp["message"] = "No encontré esto en el corpus."
    return resp
