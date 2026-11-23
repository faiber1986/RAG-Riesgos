"""Descomposición condicional de preguntas multi-parte (RF-02, RNF-03).

El SPEC es explícito en que la descomposición NO debe ser el camino por defecto:
la mayoría de las preguntas son de un solo tema y hacerlas pasar por un paso de
planificación añadiría latencia y coste a cambio de nada.

De ahí la arquitectura de dos tiempos:

  1. **Compuerta léxica gratis** (`looks_separable`): detecta las marcas de una
     pregunta con partes genuinamente distintas —dos interrogaciones, un «además
     de», una enumeración con «y también»—. Si no hay marca, se devuelve `[]` y
     **no se llama a ningún modelo**. Este es el 90% de los casos y cuesta
     microsegundos.
  2. **Planificador real** solo si la compuerta se abre: el LLM decide si las
     partes son de verdad separables y las escribe como preguntas autónomas. Si
     dice que no lo son, se respeta y no se descompone.

La compuerta puede tener falsos positivos (una «y» en una pregunta de un solo
tema): es barato, porque el paso 2 puede devolver «no separable» y volver al
camino de un solo disparo. Lo que no puede permitirse son falsos negativos
caros, y por eso el léxico es amplio.
"""
from __future__ import annotations

import re

# Máximo de sub-preguntas. Tres partes ya es una pregunta mal formulada; más
# allá, el coste se dispara y la síntesis se vuelve un resumen inconexo.
MAX_SUB_QUESTIONS = 3

# Marcas de separabilidad. Ninguna es concluyente por sí sola: abren la puerta
# al planificador, no descomponen.
_SEPARATORS = (
    " además ", " ademas ", " aparte de eso ", " por otro lado ", " asimismo ",
    " y también ", " y tambien ", " y por otra parte ",
    " also ", " in addition ", " separately ", " on the other hand ",
    " and also ", " furthermore ",
)
# Enumeraciones explícitas de dos peticiones ("primero… segundo…").
_ENUMERATORS = (
    ("primero", "segundo"), ("first", "second"), ("1)", "2)"), ("1.", "2."),
    ("por un lado", "por otro"), ("tanto", "como"),
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "separable": {"type": "boolean"},
        "sub_questions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["separable"],
}

_SYSTEM = (
    "Analizas preguntas dirigidas a un sistema de consulta sobre riesgo "
    "financiero. Decides si una pregunta contiene DOS O MÁS temas genuinamente "
    "independientes que deban buscarse por separado.\n"
    "Criterio estricto:\n"
    "- 'separable' es TRUE solo si las partes se responden con evidencia "
    "distinta y no dependen una de otra.\n"
    "- Una pregunta sobre la RELACIÓN entre dos conceptos NO es separable: es un "
    "solo tema (la relación misma).\n"
    "- Una pregunta con varias cláusulas sobre el mismo concepto NO es separable.\n"
    "- Si dudas, responde FALSE.\n"
    "Si es separable, reescribe cada parte como una pregunta autónoma y completa "
    f"(máximo {MAX_SUB_QUESTIONS}), sin pronombres que apunten a la otra parte.\n"
    'Responde SOLO JSON: {"separable": true/false, "sub_questions": [...]}.'
)


def looks_separable(question: str) -> bool:
    """Compuerta barata: ¿merece la pena preguntarle al planificador?

    Es intencionadamente sintáctica. No entiende la pregunta, solo detecta las
    marcas tipográficas y léxicas de que hay más de una petición dentro.
    """
    q = (question or "").strip()
    if len(q.split()) < 8:
        # Una pregunta corta no tiene sitio para dos temas independientes.
        return False
    low = f" {q.lower()} "
    if low.count("?") + low.count("¿") >= 3:
        # Dos interrogaciones completas (¿…? ¿…?) suman al menos 3 signos en
        # español y 2 en inglés; el umbral 3 evita disparar con un solo "¿…?".
        return True
    if any(s in low for s in _SEPARATORS):
        return True
    if any(a in low and b in low for a, b in _ENUMERATORS):
        return True
    # Dos interrogaciones inglesas sin signo de apertura: "what is X? how does Y?"
    return low.count("?") >= 2


class QuestionPlanner:
    """Descompone solo cuando toca. Sin `chat`, nunca descompone (modo tests)."""

    def __init__(self, chat=None, model: str = "", *, max_tokens: int = 300,
                 cache=None) -> None:
        self._chat = chat
        self._model = model
        self._max_tokens = max_tokens
        self._cache = cache

    def plan(self, question: str) -> list[str]:
        """Sub-preguntas autónomas, o `[]` si la pregunta es de un solo tema.

        `[]` es el resultado normal y deseable: significa «sigue por el camino de
        un solo disparo», que es el que debe dominar las métricas (RNF-03).
        """
        if not looks_separable(question):
            return []                                  # sin llamada al modelo
        if self._chat is None:
            return []                                  # sin planificador cableado
        raw = self._ask(question)
        if raw is None:
            return []
        return self._parse(raw, question)

    def _ask(self, question: str) -> str | None:
        key = None
        if self._cache is not None:
            from domain.cache_key import cache_key

            key = cache_key(question, self._model, "agent_planner")
            hit = self._cache.get(key)
            if hit is not None and hit.get("raw"):
                return hit["raw"]
        try:
            raw = self._chat.complete(system=_SYSTEM, user=f"PREGUNTA: {question}",
                                      model=self._model, max_tokens=self._max_tokens,
                                      json_schema=_SCHEMA)
        except Exception:                              # noqa: BLE001 (degrada, no rompe)
            return None
        if raw and key is not None:
            self._cache.put(key, {"raw": raw})
        return raw

    @staticmethod
    def _parse(raw: str, question: str) -> list[str]:
        from adapters.llm.chat import parse_json_lenient

        try:
            data = parse_json_lenient(raw)
        except Exception:                              # noqa: BLE001
            return []
        if not isinstance(data, dict) or not data.get("separable"):
            return []
        subs = [str(s).strip() for s in (data.get("sub_questions") or []) if str(s).strip()]
        # Una sola sub-pregunta no es una descomposición: es la pregunta original
        # reescrita, y reescribirla sin necesidad solo introduce deriva.
        if len(subs) < 2:
            return []
        # Defensa contra una descomposición degenerada: si el planificador
        # devuelve trozos que apenas difieren de la original, no aporta nada.
        if all(_too_similar(s, question) for s in subs):
            return []
        return subs[:MAX_SUB_QUESTIONS]


def _too_similar(a: str, b: str) -> bool:
    """Solapamiento de palabras ≥ 0.9: la 'sub-pregunta' es la original."""
    wa = set(re.findall(r"\w+", a.lower()))
    wb = set(re.findall(r"\w+", b.lower()))
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.9
