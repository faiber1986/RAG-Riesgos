"""El grafo de estados del agente (LangGraph). Único módulo que ve el framework.

    plan ──▶ act ──▶ check ──┬─(evidencia insuficiente y queda presupuesto)─▶ act
                             ├─(queda otra sub-pregunta)──────────────────────▶ act
                             └─(listo o agotado)──────────────────────▶ synthesize ──▶ END

Por qué ReAct en el bucle de recuperación: cuántos saltos hace falta depende de
lo que devuelva el salto anterior. No se puede decidir de antemano, que es
justo lo que hacía el router de un solo disparo.

Por qué el planificador va antes y es condicional: la descomposición es cara y
casi nunca hace falta; `plan` la salta con una compuerta léxica gratuita.

**Lo que el agente NO gana.** No gana permiso para improvisar. `synthesize`
sigue siendo el sintetizador fundamentado de siempre, alimentado solo por los
fragmentos recuperados; si no hay ninguno, la respuesta es «no lo encontré en el
corpus» (RF-06, principio §honestidad). Y `cross_risk_allowed` viaja en el
estado sin que ningún nodo pueda cambiarlo: el aislamiento solo lo suelta el
usuario (principio I).
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from domain.confidence import CONFIDENCE_FLOOR, is_sufficient
from domain.contracts import PolicyContext

from .state import (
    AgentState,
    all_fragments,
    confidence_for,
    current_question,
    dedupe,
    observations_for,
    overall_confidence,
)

# Presupuesto por sub-pregunta (RF-04 sugiere 3) y techo duro de la consulta
# completa. El techo existe porque con descomposición el presupuesto por parte
# se multiplica, y una pregunta de tres partes no puede convertirse en nueve
# recuperaciones sin que alguien lo haya decidido.
MAX_ITERATIONS = 3
MAX_TOTAL_ITERATIONS = 6


def build_agent_graph(toolbox, policy, planner=None, synthesizer=None, *,
                      floor: float = CONFIDENCE_FLOOR,
                      max_iterations: int = MAX_ITERATIONS,
                      max_total_iterations: int = MAX_TOTAL_ITERATIONS):
    """Compila el grafo. Todo lo inyectable es un puerto: el grafo no construye
    ninguna dependencia por su cuenta (higiene hexagonal)."""

    # --- Nodo: planificación condicional (RF-02) -------------------------
    def plan(state: AgentState) -> dict:
        question = state["original_question"]
        subs = planner.plan(question) if planner is not None else []
        return {
            "sub_questions": subs,
            "decomposed": bool(subs),
            "cursor": 0,
            "observations": [],
            "retrieved_fragments": [],
            "iteration_count": 0,
            "sub_iteration": 0,
            "confidence_score": None,
        }

    # --- Nodo: actuar (una llamada a herramienta) ------------------------
    def act(state: AgentState) -> dict:
        question = current_question(state)
        # La política recibe el historial COMPLETO de la sub-pregunta en curso:
        # ahí está la diferencia con un router que solo ve la pregunta.
        context = PolicyContext(
            question=question,
            inferred_risk_type=state.get("inferred_risk_type"),
            candidate_types=tuple(state.get("candidate_types") or ()),
            observations=tuple(observations_for(state, question)),
            iteration=state.get("sub_iteration", 0),
            max_iterations=max_iterations,
            best_confidence=confidence_for(state, question),
            cross_risk_allowed=bool(state.get("cross_risk_allowed")),
        )
        call = policy.decide(context)
        if call is None:
            # La política dice «basta con esta sub-pregunta». Se marca agotado el
            # presupuesto local para que `check` avance el cursor sin otra vuelta.
            return {"sub_iteration": max_iterations}

        observation = toolbox.invoke(call, cross_risk_allowed=context.cross_risk_allowed)
        observations = list(state.get("observations", [])) + [observation]
        return {
            "observations": observations,
            # Se recalcula sobre TODAS las observaciones, no se concatena a
            # ciegas: dos herramientas pueden traer la misma página.
            "retrieved_fragments": dedupe(
                [f for o in observations for f in o.fragments]),
            "iteration_count": state.get("iteration_count", 0) + 1,
            "sub_iteration": state.get("sub_iteration", 0) + 1,
        }

    # --- Nodo: comprobación de confianza ---------------------------------
    def check(state: AgentState) -> dict:
        return {"confidence_score": overall_confidence(state)}

    def _next(state: AgentState) -> str:
        """La arista condicional: ¿otra recuperación, otra parte, o responder?"""
        question = current_question(state)
        enough = is_sufficient(confidence_for(state, question), floor)
        local_budget_left = state.get("sub_iteration", 0) < max_iterations
        total_budget_left = state.get("iteration_count", 0) < max_total_iterations

        # 1. Insistir en la sub-pregunta actual: ni convence ni se agotó (RF-03).
        if not enough and local_budget_left and total_budget_left:
            return "act"
        # 2. Pasar a la siguiente sub-pregunta, si la hay y queda techo global.
        subs = state.get("sub_questions") or []
        if state.get("cursor", 0) + 1 < len(subs) and total_budget_left:
            return "advance"
        # 3. Responder con lo que haya (RF-04: nunca se itera sin fin).
        return "synthesize"

    # --- Nodo: avanzar de sub-pregunta -----------------------------------
    def advance(state: AgentState) -> dict:
        """Reinicia el presupuesto local. La evidencia NO se reinicia: sigue
        acumulándose para la síntesis final."""
        return {"cursor": state.get("cursor", 0) + 1, "sub_iteration": 0}

    # --- Nodo: síntesis fundamentada (RF-06, sin cambios de garantía) ----
    def synthesize(state: AgentState) -> dict:
        fragments = all_fragments(state)
        confidence = overall_confidence(state)
        exhausted = not is_sufficient(confidence, floor)

        if not fragments:
            # Honestidad: ninguna herramienta encontró nada admisible (SM-C3).
            return {"answerable": False, "answer": None, "exhausted": True,
                    "confidence_score": confidence, "retrieved_fragments": []}

        answer = None
        if synthesizer is not None:
            answer = _synthesize(state, fragments, synthesizer)
        return {"answerable": True, "answer": answer, "exhausted": exhausted,
                "confidence_score": confidence, "retrieved_fragments": fragments}

    graph = StateGraph(AgentState)
    graph.add_node("plan", plan)
    graph.add_node("act", act)
    graph.add_node("check", check)
    graph.add_node("advance", advance)
    graph.add_node("synthesize", synthesize)

    graph.add_edge(START, "plan")
    graph.add_edge("plan", "act")
    graph.add_edge("act", "check")
    graph.add_conditional_edges(
        "check", _next,
        {"act": "act", "advance": "advance", "synthesize": "synthesize"},
    )
    graph.add_edge("advance", "act")
    graph.add_edge("synthesize", END)
    return graph.compile()


def _synthesize(state: AgentState, fragments, synthesizer) -> str | None:
    """Llama al sintetizador existente con la forma dict que ya esperaba.

    Con descomposición se le entrega la pregunta original acompañada de sus
    partes: sin eso, el modelo ve evidencia de dos temas y no sabe que debe
    responder a ambos por separado. Es el único punto donde la descomposición
    toca la generación.
    """
    from .serialize import fragments_json, mechanisms_json

    question = state["original_question"]
    subs = state.get("sub_questions") or []
    if subs:
        partes = "\n".join(f"  {i}. {s}" for i, s in enumerate(subs, 1))
        question = (f"{question}\n\n(Esta pregunta tiene partes separables; "
                    f"responde a todas:\n{partes}\n)")
    return synthesizer.synthesize(question, fragments_json(fragments),
                                  mechanisms_json(state))
