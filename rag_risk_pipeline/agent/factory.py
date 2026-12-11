"""Cableado del agente en producción. Un solo sitio donde se decide qué política.

Igual que `adapters/llm/factory.py` es el único que sabe «quién habla», este es
el único que sabe «quién decide». La webapp pide un agente y recibe algo con
`.answer()`.

La política LLM se usa si hay un chat disponible, y siempre con `HeuristicPolicy`
detrás como red: si el proveedor está caído o sin saldo, el agente sigue
funcionando con reglas en vez de devolver un error al analista.
"""
from __future__ import annotations

import os

from domain.confidence import CONFIDENCE_FLOOR, QUALITY_REFERENCE

from .graph import MAX_ITERATIONS, MAX_TOTAL_ITERATIONS
from .planner import QuestionPlanner
from .policy import HeuristicPolicy, LlmPolicy
from .runner import RiskAgent
from .tools import CrossRiskTool, GlobalSummaryTool, LocalSearchTool, Toolbox
from .trace import build_tracer


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def build_toolbox(local_retriever, cross_retriever=None, global_retriever=None,
                  quality_reference: float = QUALITY_REFERENCE) -> Toolbox:
    """Envuelve los recuperadores existentes como herramientas (Fase 1).

    `quality_reference` NO filtra nada —de eso se encarga `EVIDENCE_FLOOR` dentro
    de cada recuperador—: es el tramo sobre el que se reescala la confianza que
    lee la política. Se llamaba `threshold` y los dos números eran 0.30, lo que
    invitaba a subir uno creyendo que se subía el otro.
    """
    return Toolbox(
        LocalSearchTool(local_retriever, quality_reference=quality_reference),
        CrossRiskTool(cross_retriever, quality_reference=quality_reference) if cross_retriever else None,
        GlobalSummaryTool(global_retriever, quality_reference=quality_reference) if global_retriever else None,
    )


def build_agent(router, local_retriever, cross_retriever=None, global_retriever=None,
                synthesizer=None, *, chat=None, model: str = "", cache=None,
                use_llm_policy: bool = True, tracer=None) -> RiskAgent:
    """Construye el agente completo.

    `AGENT_MAX_ITERATIONS` y `AGENT_CONFIDENCE_FLOOR` permiten calibrar sin tocar
    código: son las dos perillas que cambian latencia y coste por consulta.
    """
    toolbox = build_toolbox(local_retriever, cross_retriever, global_retriever)
    heuristic = HeuristicPolicy()

    floor = float(os.getenv("AGENT_CONFIDENCE_FLOOR", "") or CONFIDENCE_FLOOR)
    max_iter = _int_env("AGENT_MAX_ITERATIONS", MAX_ITERATIONS)
    max_total = _int_env("AGENT_MAX_TOTAL_ITERATIONS", MAX_TOTAL_ITERATIONS)

    if chat is not None and use_llm_policy:
        policy = LlmPolicy(chat, model, toolbox, floor=floor, fallback=heuristic,
                           cache=cache)
        planner = QuestionPlanner(chat, model, cache=cache)
    else:
        # Sin chat no hay razonamiento ni descomposición: el agente sigue
        # iterando por la escalera determinista, que ya supera al router.
        policy, planner = heuristic, QuestionPlanner()

    return RiskAgent(router, toolbox, policy, planner, synthesizer,
                     tracer=tracer or build_tracer(), floor=floor,
                     max_iterations=max_iter, max_total_iterations=max_total)
