"""Las tres estrategias de recuperación, expuestas como herramientas (RF-01).

Fase 1 del SPEC: envolver —no reescribir— `LocalRetriever`, `CrossRiskRetriever`
y `GlobalRetriever`. Cada herramienta traduce un `ToolCall` del dominio a la
llamada que el recuperador ya sabía hacer, y devuelve un `ToolObservation` con
la confianza y la latencia medidas. El comportamiento de recuperación es
idéntico al del router de hoy; lo que cambia es **quién** decide llamarlas.

Ninguna herramienta lanza: un fallo vuelve como observación con `error`. Un
agente que se cae ante una excepción no puede probar otra estrategia (RF-04).

`describe()` no es documentación decorativa: es el texto que lee la política LLM
para elegir. Está escrito en imperativo y nombra los argumentos exactos.
"""
from __future__ import annotations

import time

from domain.confidence import score_evidence
from domain.contracts import (
    TOOL_CROSS,
    TOOL_GLOBAL,
    TOOL_LOCAL,
    ToolCall,
    ToolObservation,
)
from domain.confidence import QUALITY_REFERENCE
from domain.risk_filter import RiskFilter


def _observe(call: ToolCall, result, started: float, quality_reference: float) -> ToolObservation:
    """Traduce un `RetrievalResult` a observación, puntuando la evidencia."""
    return ToolObservation(
        call=call,
        answerable=result.answerable,
        confidence=score_evidence(result.fragments, answerable=result.answerable,
                                  threshold=quality_reference),
        fragments=result.fragments,
        edges_traversed=result.edges_traversed,
        risk_types_touched=result.risk_types_touched,
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
    )


def _failed(call: ToolCall, started: float, message: str) -> ToolObservation:
    return ToolObservation(
        call=call, answerable=False, confidence=0.0,
        latency_ms=round((time.perf_counter() - started) * 1000, 2), error=message,
    )


class LocalSearchTool:
    """Búsqueda densa aislada a UN tipo de riesgo (modo `local` de hoy)."""

    name = TOOL_LOCAL

    def __init__(self, retriever, quality_reference: float = QUALITY_REFERENCE, top_k: int = 8) -> None:
        self._r = retriever
        self._quality_reference = quality_reference
        self._top_k = top_k

    def describe(self) -> str:
        return (
            "local_search(risk_type): busca fragmentos concretos dentro de UN solo "
            "tipo de riesgo. Úsala para definiciones, métodos, fórmulas y preguntas "
            "acotadas a un dominio. Es la opción por defecto."
        )

    def invoke(self, call: ToolCall) -> ToolObservation:
        started = time.perf_counter()
        if not call.risk_type:
            return _failed(call, started, "local_search exige risk_type")
        try:
            result = self._r.retrieve(call.query, RiskFilter.isolated(call.risk_type),
                                      top_k=self._top_k)
        except Exception as exc:                      # noqa: BLE001 (se reporta, no se traga)
            return _failed(call, started, f"{type(exc).__name__}: {exc}")
        return _observe(call, result, started, self._quality_reference)


class CrossRiskTool:
    """Recorrido del grafo entre DOS tipos de riesgo (modo `cross_risk` de hoy).

    Es el único modo que suelta el aislamiento, y solo existe como herramienta
    disponible cuando el usuario marcó `cross_risk=True`: el agente no puede
    concederse ese permiso a sí mismo (principio I). Quien filtra el catálogo es
    `Toolbox.available_for`.
    """

    name = TOOL_CROSS

    def __init__(self, retriever, quality_reference: float = QUALITY_REFERENCE) -> None:
        self._r = retriever
        self._quality_reference = quality_reference

    def describe(self) -> str:
        return (
            "cross_risk_traverse(type_a, type_b): recorre las aristas del grafo "
            "entre DOS tipos de riesgo y devuelve fragmentos de ambos lados con el "
            "mecanismo nombrado. Úsala para contagio, amplificación o transmisión "
            "entre tipos distintos."
        )

    def invoke(self, call: ToolCall) -> ToolObservation:
        started = time.perf_counter()
        if not call.type_a or not call.type_b:
            return _failed(call, started, "cross_risk_traverse exige type_a y type_b")
        if call.type_a == call.type_b:
            return _failed(call, started, "cross_risk_traverse exige dos tipos distintos")
        try:
            result = self._r.retrieve(call.query, call.type_a, call.type_b)
        except Exception as exc:                      # noqa: BLE001
            return _failed(call, started, f"{type(exc).__name__}: {exc}")
        return _observe(call, result, started, self._quality_reference)


class GlobalSummaryTool:
    """Resúmenes de comunidad de un tipo de riesgo (modo `global` de hoy)."""

    name = TOOL_GLOBAL

    def __init__(self, retriever, quality_reference: float = QUALITY_REFERENCE) -> None:
        self._r = retriever
        self._quality_reference = quality_reference

    def describe(self) -> str:
        return (
            "global_summary(risk_type): devuelve los resúmenes temáticos de las "
            "comunidades del grafo para UN tipo de riesgo. Úsala para preguntas "
            "panorámicas ('qué dice el corpus sobre…', 'resume…'), no para datos "
            "concretos."
        )

    def invoke(self, call: ToolCall) -> ToolObservation:
        started = time.perf_counter()
        if not call.risk_type:
            return _failed(call, started, "global_summary exige risk_type")
        try:
            result = self._r.retrieve(call.query, RiskFilter.isolated(call.risk_type))
        except Exception as exc:                      # noqa: BLE001
            return _failed(call, started, f"{type(exc).__name__}: {exc}")
        return _observe(call, result, started, self._quality_reference)


class Toolbox:
    """Catálogo de herramientas por nombre.

    `available_for(cross_risk_allowed)` es el punto donde el aislamiento se
    sigue respetando: sin opt-in del usuario, `cross_risk_traverse` sencillamente
    NO está en el catálogo que ve la política. No es una regla que el agente
    pueda razonar y saltarse; es una herramienta que no existe para él.
    """

    def __init__(self, *tools) -> None:
        self._by_name = {t.name: t for t in tools if t is not None}

    def __contains__(self, name: str) -> bool:
        return name in self._by_name

    def names(self, cross_risk_allowed: bool = True) -> tuple[str, ...]:
        return tuple(t.name for t in self.available_for(cross_risk_allowed))

    def available_for(self, cross_risk_allowed: bool) -> tuple:
        return tuple(
            t for name, t in sorted(self._by_name.items())
            if cross_risk_allowed or name != TOOL_CROSS
        )

    def catalog(self, cross_risk_allowed: bool) -> str:
        """Las descripciones que lee la política LLM, ya formateadas."""
        return "\n".join(f"- {t.describe()}" for t in self.available_for(cross_risk_allowed))

    def invoke(self, call: ToolCall, cross_risk_allowed: bool = True) -> ToolObservation:
        started = time.perf_counter()
        tool = self._by_name.get(call.tool)
        if tool is None:
            return _failed(call, started, f"herramienta desconocida: {call.tool!r}")
        if not cross_risk_allowed and call.tool == TOOL_CROSS:
            # Cinturón redundante al filtro del catálogo: aunque una política mal
            # implementada la pida, el aislamiento no se suelta sin opt-in.
            return _failed(call, started,
                           "cross_risk_traverse exige opt-in explícito del usuario")
        return tool.invoke(call)
