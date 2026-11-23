"""Agente de recuperación multi-paso (SPEC agentic).

Este paquete es la ÚNICA frontera donde vive LangGraph (RNF-01). `domain/`,
`retrieval/` y `pipeline/` no lo importan ni lo conocen; el test de arquitectura
lo hace cumplir. Hacia dentro, el agente solo habla el vocabulario del dominio
(`ToolCall`, `ToolObservation`, `Fragment`) y consume los recuperadores
existentes a través de herramientas.

Lo que el agente gana respecto del router estático es libertad para **recuperar
más veces**, no libertad para improvisar: la síntesis sigue fundada solo en los
fragmentos, y el aislamiento por tipo de riesgo se sigue soltando únicamente con
el opt-in explícito del usuario (principio I).
"""
