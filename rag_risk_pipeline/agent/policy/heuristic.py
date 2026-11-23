"""Política determinista: una escalera de estrategias, sin llamadas a la API.

Es la política de referencia. Corre en los tests (sin red, sin coste, resultado
reproducible) y sirve de red de seguridad cuando la política LLM falla.

**El límite que no se cruza.** Sin `cross_risk=True` el agente puede probar más
estrategias, pero SIEMPRE dentro del tipo de riesgo inferido. Recuperar bajo un
segundo tipo «porque la primera búsqueda no convenció» sería cruzar tipos de
riesgo por la puerta de atrás: la respuesta acabaría mezclando dominios que el
usuario nunca autorizó a mezclar (principio I). Por eso la escalera aislada solo
alterna HERRAMIENTA (local ↔ global) sobre el mismo tipo, mientras que la
escalera cruzada —donde el usuario ya renunció al aislamiento— sí explora pares
de tipos distintos.
"""
from __future__ import annotations

from domain.confidence import CONFIDENCE_FLOOR, is_sufficient
from domain.contracts import (
    TOOL_CROSS,
    TOOL_GLOBAL,
    TOOL_LOCAL,
    PolicyContext,
    ToolCall,
)
from retrieval.router import GLOBAL_HINTS


def _wants_overview(question: str) -> bool:
    q = question.lower()
    return any(h in q for h in GLOBAL_HINTS)


class HeuristicPolicy:
    """Implementa el puerto `AgentPolicy` con reglas explícitas."""

    def __init__(self, floor: float = CONFIDENCE_FLOOR) -> None:
        self._floor = floor

    def decide(self, context: PolicyContext) -> ToolCall | None:
        # Parada 1: la evidencia acumulada ya basta (RNF-03: el caso común es
        # una sola llamada, y aquí es donde se corta tras esa primera).
        if is_sufficient(context.best_confidence, self._floor):
            return None
        # Parada 2: presupuesto agotado (RF-04).
        if context.iteration >= context.max_iterations:
            return None

        tried = {o.call.signature() for o in context.observations}
        for call in self._ladder(context):
            if call.signature() not in tried:
                return call
        # Parada 3: no queda ninguna estrategia sin probar. Insistir sería
        # repetir una recuperación ya hecha y gastar una iteración en nada.
        return None

    # --- Escaleras -------------------------------------------------------
    def _ladder(self, ctx: PolicyContext) -> list[ToolCall]:
        return (self._crossing_ladder(ctx) if ctx.cross_risk_allowed
                else self._isolated_ladder(ctx))

    def _isolated_ladder(self, ctx: PolicyContext) -> list[ToolCall]:
        """Aislamiento activo: se alterna la herramienta, nunca el tipo."""
        rt = ctx.inferred_risk_type or (ctx.candidate_types[0] if ctx.candidate_types else None)
        if rt is None:
            return []
        q = ctx.question
        concrete = ToolCall(TOOL_LOCAL, q, risk_type=rt,
                            reason=f"búsqueda acotada a «{rt}»")
        overview = ToolCall(TOOL_GLOBAL, q, risk_type=rt,
                            reason=f"resúmenes temáticos de «{rt}»: la búsqueda "
                                   f"concreta no reunió evidencia suficiente")
        # Una pregunta panorámica empieza por los resúmenes; el resto, por la
        # búsqueda concreta. En ambos casos la otra queda como segundo intento.
        return [overview, concrete] if _wants_overview(q) else [concrete, overview]

    def _crossing_ladder(self, ctx: PolicyContext) -> list[ToolCall]:
        """El usuario renunció al aislamiento: se pueden explorar pares de tipos.

        Aquí es donde el agente supera de verdad al router de un solo disparo. El
        router recorría UN par y se rendía; esta escalera prueba el par más
        probable, luego cada lado por separado (a menudo el mecanismo está
        descrito en un solo libro), y luego un par alternativo.
        """
        types = list(dict.fromkeys(ctx.candidate_types))          # sin repetidos, en orden
        if ctx.inferred_risk_type and ctx.inferred_risk_type not in types:
            types.insert(0, ctx.inferred_risk_type)
        if len(types) < 2:
            return self._isolated_ladder(ctx)

        q = ctx.question
        a, b = types[0], types[1]
        ladder = [
            ToolCall(TOOL_CROSS, q, type_a=a, type_b=b,
                     reason=f"par de tipos más probable: {a} ↔ {b}"),
            ToolCall(TOOL_LOCAL, q, risk_type=a,
                     reason=f"el recorrido no bastó; evidencia directa del lado «{a}»"),
            ToolCall(TOOL_LOCAL, q, risk_type=b,
                     reason=f"evidencia directa del lado «{b}»"),
        ]
        if len(types) >= 3:
            ladder.append(ToolCall(TOOL_CROSS, q, type_a=a, type_b=types[2],
                                   reason=f"par alternativo: {a} ↔ {types[2]}"))
        ladder.append(ToolCall(TOOL_GLOBAL, q, risk_type=a,
                               reason=f"último recurso: panorama temático de «{a}»"))
        return ladder
