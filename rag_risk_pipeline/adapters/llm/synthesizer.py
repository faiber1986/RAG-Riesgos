"""Síntesis de respuesta fundamentada (generación del RAG), agnóstica de proveedor.

Genera la respuesta usando EXCLUSIVAMENTE los fragmentos recuperados del
GraphRAG, con el modelo más barato del proveedor activo. Reglas alineadas con la
constitución: fundamentación estricta (nada de conocimiento externo — SM-2
faithfulness), cita de procedencia (documento + página), honestidad ante la
ausencia (SM-C3), y respuesta en el idioma de la pregunta.

Dos palancas de coste, porque este es el gasto que se paga *cada día* (la
extracción se paga una vez):

  - **Caché por contenido**: la clave es sha256(prompt ‖ modelo). La misma
    pregunta sobre los mismos fragmentos no se vuelve a facturar nunca.
  - **Contexto recortado**: se mandan a lo sumo `MAX_FRAGMENTS` fragmentos,
    truncados a `MAX_FRAGMENT_CHARS`. Los fragmentos llegan ya ordenados por
    relevancia, así que la cola larga costaba tokens sin cambiar la respuesta.

Degrada con elegancia: si la llamada falla (p.ej. sin saldo), devuelve None y la
UI muestra solo los fragmentos.
"""
from __future__ import annotations

_LANG_NAME = {"es": "ESPAÑOL", "en": "ENGLISH"}

# Recorte del contexto (ahorro directo de tokens de entrada por consulta).
MAX_FRAGMENTS = 6
MAX_FRAGMENT_CHARS = 900


def detect_lang(text: str) -> str:
    """Detecta el idioma de la consulta (es/en) por marcadores léxicos. Los
    fragmentos están en inglés, pero la respuesta va en el idioma de la PREGUNTA."""
    if any(c in text for c in "ñ¿¡áéíóúüÁÉÍÓÚÑ"):
        return "es"
    t = " " + text.lower() + " "
    es = (" que ", " qué ", " como ", " cómo ", " cual ", " cuál ", " cuáles ", " del ",
          " los ", " las ", " una ", " con ", " para ", " por ", " se ", " según ",
          " entre ", " sobre ", " es ", " y ", " el ", " la ", " en ")
    en = (" the ", " how ", " what ", " which ", " does ", " do ", " is ", " are ",
          " of ", " in ", " to ", " and ", " between ", " why ", " when ", " a ",
          " for ", " on ", " with ")
    se = sum(t.count(w) for w in es)
    en_ = sum(t.count(w) for w in en)
    return "en" if en_ > se else "es"


def _instructions(lang: str) -> str:
    name = _LANG_NAME[lang]
    return (
        "Eres un asistente de análisis de riesgo financiero. Responde la PREGUNTA "
        "del usuario usando EXCLUSIVAMENTE los FRAGMENTOS y MECANISMOS que se dan "
        "abajo (extraídos de un corpus de libros de riesgo). Reglas estrictas:\n"
        "- Funda cada afirmación solo en los fragmentos; NO uses conocimiento externo "
        "ni inventes datos.\n"
        "- Cita la fuente entre paréntesis con documento y página, p.ej. (Jorion, "
        "pág. 356).\n"
        "- Si los fragmentos no contienen la respuesta, dilo claramente en una frase.\n"
        "- Sé claro y conciso (3 a 6 frases). No repitas los fragmentos literalmente.\n"
        "- Escribe en PROSA plana: nada de markdown (sin #, sin **, sin viñetas).\n"
        f"- IDIOMA OBLIGATORIO DE LA RESPUESTA: **{name}**. Aunque los fragmentos y "
        f"estas instrucciones estén en otro idioma, TODA tu respuesta debe estar en "
        f"{name}.\n"
    )


def _truncate(text: str, limit: int = MAX_FRAGMENT_CHARS) -> str:
    """Corta en el último punto antes del límite: una frase partida a la mitad
    confunde al modelo más de lo que ahorra."""
    t = text.strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    dot = cut.rfind(". ")
    return (cut[:dot + 1] if dot > limit // 2 else cut) + " […]"


def build_context(fragments: list[dict], mechanisms: list[dict] | None = None,
                  max_fragments: int = MAX_FRAGMENTS) -> str:
    lines: list[str] = []
    if mechanisms:
        lines.append("MECANISMOS (relaciones del grafo entre tipos de riesgo):")
        for m in mechanisms:
            lines.append(f"- {m['source']} → {m['target']}: {m.get('mechanism','')}")
        lines.append("")
    lines.append("FRAGMENTOS:")
    # Los fragmentos vienen ordenados por relevancia: la cola cuesta tokens y
    # rara vez cambia la respuesta.
    for i, f in enumerate(fragments[:max_fragments], 1):
        src = f.get("document_title", "?")
        pg = f.get("pages", "")
        lines.append(f"[{i}] {src} ({pg}): {_truncate(f.get('text', ''))}")
    return "\n".join(lines)


class AnswerSynthesizer:
    """Genera la respuesta con el modelo barato del proveedor activo.

    `chat` es cualquier cliente de `adapters.llm.chat` (Anthropic u OpenAI-compat).
    `cache` es opcional: si se pasa, la misma pregunta sobre los mismos fragmentos
    no se vuelve a facturar.
    """

    def __init__(self, chat, model: str, max_tokens: int = 600, cache=None) -> None:
        self._chat = chat
        self._model = model
        self._max_tokens = max_tokens
        self._cache = cache

    def synthesize(self, query: str, fragments: list[dict],
                   mechanisms: list[dict] | None = None) -> str | None:
        if not fragments and not mechanisms:
            return None
        lang = detect_lang(query)
        system = _instructions(lang)
        user = (f"PREGUNTA: {query}\n\n"
                f"{build_context(fragments, mechanisms)}\n\n"
                f"Recuerda: responde íntegramente en {_LANG_NAME[lang]}.")

        key = None
        if self._cache is not None:
            from domain.cache_key import cache_key

            # El namespace 'synthesis' separa estas entradas de las de extracción
            # dentro de la misma caché de contenido.
            key = cache_key(user, self._model, "synthesis")
            hit = self._cache.get(key)
            if hit is not None and hit.get("answer"):
                return hit["answer"]

        try:
            answer = self._chat.complete(
                system=system, user=user, model=self._model,
                max_tokens=self._max_tokens).strip()
        except Exception:
            # Degradación elegante: sin respuesta sintetizada, solo fragmentos.
            return None

        if answer and key is not None:
            self._cache.put(key, {"answer": answer})
        return answer or None
