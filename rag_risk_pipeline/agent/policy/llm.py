"""Política ReAct con LLM: el modelo elige la siguiente herramienta.

Usa el mismo cliente barato que la síntesis (`adapters.llm.chat`), así que no
introduce ni un proveedor nuevo ni una clave nueva. El prompt le da tres cosas:
el catálogo de herramientas con sus contratos, la pregunta, y **el historial
completo de lo ya recuperado** — que es lo que convierte esto en ReAct y no en
un clasificador: la decisión depende de lo que las llamadas anteriores
devolvieron.

Tres cinturones, porque una política que alucina argumentos es peor que una
heurística:

  1. **Saneamiento**: la herramienta debe existir en el catálogo permitido y los
     tipos de riesgo deben pertenecer al enum cerrado (principio III). Bajo
     aislamiento, el `risk_type` se fuerza al inferido: el LLM no puede cambiar
     de tipo aunque lo pida (principio I).
  2. **Anti-bucle**: si propone una llamada ya hecha, se descarta.
  3. **Degradación**: ante cualquier excepción, JSON ilegible o decisión que no
     sobreviva al saneamiento, se delega en `HeuristicPolicy`. Nunca se rompe
     una consulta por un fallo del decisor.
"""
from __future__ import annotations

from domain.confidence import CONFIDENCE_FLOOR, is_sufficient
from domain.contracts import TOOL_CROSS, PolicyContext, ToolCall
from domain.ontology import RISK_TYPES

from .heuristic import HeuristicPolicy

_DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["call_tool", "answer"]},
        "tool": {"type": "string"},
        "risk_type": {"type": "string"},
        "type_a": {"type": "string"},
        "type_b": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["action"],
}

_SYSTEM = (
    "Eres el planificador de recuperación de un sistema GraphRAG sobre un corpus "
    "de libros de riesgo financiero. Tu ÚNICO trabajo es decidir la siguiente "
    "acción de búsqueda. No respondes la pregunta del usuario ni escribes prosa.\n"
    "Reglas:\n"
    "- Elige 'call_tool' solo si la evidencia ya recuperada es insuficiente para "
    "responder con solvencia.\n"
    "- Elige 'answer' en cuanto la evidencia baste: cada llamada extra cuesta "
    "tiempo y dinero.\n"
    "- No repitas una llamada que ya aparece en el historial.\n"
    "- Usa exclusivamente herramientas del catálogo y tipos de riesgo de la lista.\n"
    "- Responde SOLO con un objeto JSON: "
    '{"action":"call_tool","tool":"...","risk_type":"...","reason":"..."} '
    'o {"action":"answer","reason":"..."}.'
)


def _history(context: PolicyContext) -> str:
    if not context.observations:
        return "(ninguna todavía)"
    lines = []
    for i, o in enumerate(context.observations, 1):
        args = o.call.risk_type or f"{o.call.type_a}+{o.call.type_b}"
        if o.error:
            lines.append(f"{i}. {o.call.tool}({args}) -> ERROR: {o.error}")
        else:
            lines.append(
                f"{i}. {o.call.tool}({args}) -> {len(o.fragments)} fragmentos, "
                f"confianza {o.confidence:.2f}"
                + ("" if o.answerable else " (el corpus no tenía nada)")
            )
    return "\n".join(lines)


class LlmPolicy:
    """Implementa el puerto `AgentPolicy` delegando la decisión en el modelo."""

    def __init__(self, chat, model: str, toolbox, *, floor: float = CONFIDENCE_FLOOR,
                 max_tokens: int = 200, fallback=None, cache=None) -> None:
        self._chat = chat
        self._model = model
        self._toolbox = toolbox
        self._floor = floor
        self._max_tokens = max_tokens
        self._fallback = fallback or HeuristicPolicy(floor)
        self._cache = cache

    def decide(self, context: PolicyContext) -> ToolCall | None:
        # Las dos paradas duras se resuelven sin gastar una llamada: preguntarle
        # al modelo si debe parar cuando el presupuesto ya se agotó sería pagar
        # por una respuesta que no puede cambiar nada (RF-04).
        if context.iteration >= context.max_iterations:
            return None
        if is_sufficient(context.best_confidence, self._floor):
            return None

        raw = self._ask(context)
        if raw is None:
            return self._fallback.decide(context)

        call = self._parse(raw, context)
        if call == "answer":
            return None
        if call is None:
            # Decisión ilegible o ilegal: la heurística toma el relevo en vez de
            # perder la iteración.
            return self._fallback.decide(context)
        return call

    # --- LLM -------------------------------------------------------------
    def _ask(self, context: PolicyContext) -> str | None:
        user = (
            f"PREGUNTA: {context.question}\n\n"
            f"CATÁLOGO DE HERRAMIENTAS:\n{self._toolbox.catalog(context.cross_risk_allowed)}\n\n"
            f"TIPOS DE RIESGO PERMITIDOS: "
            f"{self._allowed_types(context)}\n\n"
            f"RECUPERACIONES YA HECHAS:\n{_history(context)}\n\n"
            f"Iteración {context.iteration + 1} de {context.max_iterations}. "
            f"Confianza actual: {context.best_confidence:.2f} "
            f"(umbral para responder: {self._floor:.2f}).\n"
            f"Decide la siguiente acción."
        )
        key = None
        if self._cache is not None:
            from domain.cache_key import cache_key

            key = cache_key(user, self._model, "agent_policy")
            hit = self._cache.get(key)
            if hit is not None and hit.get("raw"):
                return hit["raw"]
        try:
            raw = self._chat.complete(system=_SYSTEM, user=user, model=self._model,
                                      max_tokens=self._max_tokens,
                                      json_schema=_DECISION_SCHEMA)
        except Exception:                             # noqa: BLE001 (degrada, no rompe)
            return None
        if raw and key is not None:
            self._cache.put(key, {"raw": raw})
        return raw

    # --- Saneamiento -----------------------------------------------------
    @staticmethod
    def _allowed_types(context: PolicyContext) -> str:
        """Bajo aislamiento solo hay UN tipo legal: el inferido. Decírselo al
        modelo evita que proponga algo que luego habría que corregir."""
        if not context.cross_risk_allowed and context.inferred_risk_type:
            return context.inferred_risk_type
        return ", ".join(sorted(RISK_TYPES))

    def _parse(self, raw: str, context: PolicyContext):
        """Devuelve un `ToolCall`, el literal 'answer', o None si no es válido."""
        from adapters.llm.chat import parse_json_lenient

        try:
            data = parse_json_lenient(raw)
        except Exception:                             # noqa: BLE001
            return None
        if not isinstance(data, dict):
            return None
        if data.get("action") == "answer":
            return "answer"

        tool = str(data.get("tool") or "")
        allowed = self._toolbox.names(context.cross_risk_allowed)
        if tool not in allowed:
            return None

        reason = str(data.get("reason") or "")[:200]
        if tool == TOOL_CROSS:
            a, b = data.get("type_a"), data.get("type_b")
            if a not in RISK_TYPES or b not in RISK_TYPES or a == b:
                return None
            call = ToolCall(tool, context.question, type_a=a, type_b=b, reason=reason)
        else:
            rt = data.get("risk_type")
            if not context.cross_risk_allowed:
                # El aislamiento no se negocia con el modelo: se impone.
                rt = context.inferred_risk_type
            if rt not in RISK_TYPES:
                return None
            call = ToolCall(tool, context.question, risk_type=rt, reason=reason)

        if call.signature() in {o.call.signature() for o in context.observations}:
            return None                               # ya se hizo: no se repite
        return call
