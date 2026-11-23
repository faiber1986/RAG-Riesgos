"""Fachada del agente: lo que llama la webapp (`RiskAgent.answer`).

Une las piezas y deja el grafo puro: la clasificación del tipo de riesgo se hace
UNA vez aquí, antes de entrar, porque es una llamada al embedder que no depende
de ninguna iteración y repetirla en cada vuelta sería gasto puro.

El agente conserva el router existente para una sola cosa —inferir el tipo de
riesgo y los tipos candidatos—, no para elegir el modo. Elegir el modo es ahora
trabajo de la política, y esa es exactamente la diferencia que introduce el
SPEC: el router clasificaba y cerraba la decisión; ahora clasifica y se la
entrega a alguien que puede revisarla.
"""
from __future__ import annotations

import time

from domain.confidence import CONFIDENCE_FLOOR

from .graph import MAX_ITERATIONS, MAX_TOTAL_ITERATIONS, build_agent_graph
from .serialize import to_response
from .trace import NullTracer, build_record, new_run_id

# Tipos candidatos que se le ofrecen a la política en modo cruzado. Tres permite
# un par alternativo cuando el primero no da nada; más allá, el clasificador ya
# está adivinando.
_CANDIDATES = 3


class RiskAgent:
    """Punto de entrada único. `answer()` devuelve el mismo dict que la webapp
    ya sabía renderizar, más un bloque `agent` con la ruta de decisión."""

    def __init__(self, router, toolbox, policy, planner=None, synthesizer=None,
                 tracer=None, *, floor: float = CONFIDENCE_FLOOR,
                 max_iterations: int = MAX_ITERATIONS,
                 max_total_iterations: int = MAX_TOTAL_ITERATIONS) -> None:
        self._router = router
        self._tracer = tracer or NullTracer()
        self._graph = build_agent_graph(
            toolbox, policy, planner, synthesizer, floor=floor,
            max_iterations=max_iterations, max_total_iterations=max_total_iterations)
        # El techo de recursión de LangGraph debe cubrir el peor camino posible:
        # cada iteración recorre act->check (2 pasos) más plan/advance/synthesize.
        # Se deriva del presupuesto en vez de dejarlo en el default (25), para
        # que subir `max_total_iterations` no reviente con un error del framework.
        self._config = {"recursion_limit": 2 * max_total_iterations + len(("plan", "synthesize")) + 8}

    def answer(self, question: str, cross_risk: bool = False) -> dict:
        started = time.perf_counter()
        if not question or not question.strip():
            return {"answerable": False, "message": "Escribe una pregunta.", "fragments": []}

        inferred, candidates, suggests_cross = self._classify(question, cross_risk)
        state = self._graph.invoke(
            {
                "original_question": question,
                "cross_risk_allowed": bool(cross_risk),
                "inferred_risk_type": inferred,
                "candidate_types": candidates,
            },
            config=self._config,
        )
        response = to_response(state)
        # La sugerencia de cruce sigue siendo cosa del router y de la UI: el
        # agente no puede concederse el permiso, solo el usuario (principio I).
        response["suggests_cross"] = suggests_cross and not cross_risk
        self._tracer.record(build_record(
            run_id=new_run_id(), question=question, cross_risk=bool(cross_risk),
            response=response, started=started))
        return response

    def _classify(self, question: str,
                  cross_risk: bool) -> tuple[str | None, tuple[str, ...], bool]:
        """Tipo inferido, candidatos y si la pregunta PARECE cruzada.

        Bajo aislamiento no se piden candidatos: la política no puede usarlos
        (no le está permitido cambiar de tipo), y pedirlos sería una llamada al
        embedder que nadie va a leer.
        """
        try:
            decision = self._router.route(question, cross_risk=cross_risk)
        except Exception:                              # noqa: BLE001
            return None, (), False
        inferred = decision.inferred_risk_type
        suggests = bool(getattr(decision, "suggests_cross", False))
        if not cross_risk:
            return inferred, ((inferred,) if inferred else ()), suggests
        # Un tercer candidato abre la puerta al par alternativo de la escalera.
        try:
            candidates = self._router.candidate_types(question, k=_CANDIDATES)
        except Exception:                              # noqa: BLE001
            candidates = tuple(decision.cross_types or ()) or ((inferred,) if inferred else ())
        return inferred, candidates, suggests
