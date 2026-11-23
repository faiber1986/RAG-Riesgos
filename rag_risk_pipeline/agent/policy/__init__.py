"""Políticas de decisión del bucle ReAct (puerto `domain.ports.AgentPolicy`).

`HeuristicPolicy` es determinista y gratis: es la que corre en los tests y la
red de seguridad en producción. `LlmPolicy` razona con el modelo barato ya
cableado y **degrada a la heurística** ante cualquier fallo o salida ilegible.

Ninguna de las dos puede soltar el aislamiento por su cuenta: el catálogo de
herramientas que reciben ya viene filtrado por el opt-in del usuario.
"""
from .heuristic import HeuristicPolicy
from .llm import LlmPolicy

__all__ = ["HeuristicPolicy", "LlmPolicy"]
