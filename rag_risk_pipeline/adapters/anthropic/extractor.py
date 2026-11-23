"""Extracción de grafo con la Batch API de Claude (T017, AD-9, AD-10, AD-11).

Este adaptador es la ruta *Anthropic* del puerto `Extractor`; la ruta para
proveedores con protocolo OpenAI (DeepSeek, OpenAI, Gemini, Groq) vive en
`adapters/llm/extractor.py`. El **prompt es compartido** (`adapters/llm/prompt.py`):
lo único específico de Anthropic es cómo se envuelve y se envía.

Palancas de coste y corrección, todas obligatorias:
  - **Enrutado por modelo** según `math_intensity` (AD-2), definido en
    `domain.config.PROVIDERS`.
  - **Salida estructurada** vía `output_config.format` con el JSON Schema de
    extracción EN la llamada (AD-9, principio III), no en post-proceso.
  - **Prompt caching** de la ontología con **TTL de 1 hora** (obligatorio en
    batch; el de 5 min expira en lotes largos) (AD-10).
  - **Batch API**: 50% de descuento. Es la ventaja que Anthropic conserva sobre
    los proveedores baratos, y por eso sigue siendo una opción razonable aquí.
  - `custom_id == chunk_id`: los resultados llegan en cualquier orden y se
    indexan por id (AD-11).

Restricciones de la API verificadas (2026-07): `temperature`/`top_p`/`top_k`
devuelven 400 en Opus 4.8 y Sonnet 5 — no se usan. Sonnet 5 corre *adaptive
thinking* si se omite `thinking`; para extracción determinista y barata se pone
`thinking={"type":"disabled"}` explícito.

Los constructores de request son funciones puras (testeables sin cliente); la
clase `AnthropicBatchExtractor` los envía.
"""
from __future__ import annotations

import json

from adapters.llm.prompt import (  # noqa: F401  (reexports: API pública estable)
    MIN_CACHEABLE_TOKENS,
    build_stable_prefix,
    estimate_tokens,
    load_default_few_shots,
    sanitize_schema,
)

# La salida estructurada media por chunk ronda los 700 tokens; 4096 era holgura
# sin propósito. Bajarlo no abarata lo que ya se genera, pero acota una salida
# desbocada (bucle de repetición) a un coste conocido.
DEFAULT_MAX_TOKENS = 1500


def build_system_blocks(ontology_vocabulary: dict, few_shots: str = "") -> list[dict]:
    """Bloques de sistema con el prefijo estable cacheado a 1 hora (AD-10)."""
    return [
        {
            "type": "text",
            "text": build_stable_prefix(ontology_vocabulary, few_shots),
            # El caching se aplica al prefijo estable, no al texto del chunk.
            "cache_control": {"type": "ephemeral", "ttl": "1h"},
        }
    ]


def build_params(
    chunk_text: str,
    model: str,
    output_schema: dict,
    system_blocks: list[dict],
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> dict:
    """Params del mensaje. Sin temperature/top_p/top_k (400 en Opus/Sonnet)."""
    params: dict = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system_blocks,
        "messages": [{"role": "user", "content": chunk_text}],
        "output_config": {"format": {"type": "json_schema",
                                     "schema": sanitize_schema(output_schema)}},
    }
    if model.startswith("claude-sonnet"):
        # Sonnet 5 activaría adaptive thinking si se omite; lo desactivamos.
        params["thinking"] = {"type": "disabled"}
    return params


def build_batch_request(custom_id: str, params: dict) -> dict:
    """Un elemento de `batches.create(requests=[...])`. custom_id == chunk_id."""
    # custom_id admite ^[a-zA-Z0-9_-]{1,64}$; un UUID (36 chars) encaja.
    if not custom_id or len(custom_id) > 64:
        raise ValueError(f"custom_id inválido: {custom_id!r}")
    return {"custom_id": custom_id, "params": params}


class AnthropicBatchExtractor:
    """Implementa el puerto Extractor. Recibe cliente y Settings (DI)."""

    def __init__(self, client, settings, output_schema: dict, few_shots: str | None = None) -> None:
        from domain.ontology import ontology_vocabulary

        self._client = client
        self._settings = settings
        self._schema = output_schema
        # Por defecto usa los few-shots empaquetados (activan el caching, AD-10).
        if few_shots is None:
            few_shots = load_default_few_shots()
        self._system = build_system_blocks(ontology_vocabulary(), few_shots)
        self.system_text: str = self._system[0]["text"]

    def build_requests(self, chunks: list[dict]) -> list[dict]:
        """Construye los requests de un lote. `chunks`: dicts con chunk_id, text,
        math_intensity. Función pura sobre el estado del extractor."""
        out = []
        for c in chunks:
            model = self._settings.model_for(c["math_intensity"])
            params = build_params(c["text"], model, self._schema, self._system)
            out.append(build_batch_request(c["chunk_id"], params))
        return out

    def submit(self, requests: list[dict]) -> str:
        batch = self._client.messages.batches.create(requests=requests)
        return batch.id

    def collect(self, batch_id: str) -> dict:
        """Devuelve {custom_id: {status, output, error}} de un lote terminado.

        `entry.result` es una **unión etiquetada** (succeeded/errored/expired/
        canceled); se ramifica por `result.type` y se contabilizan los fallos en
        vez de asumir `.message` (hallazgo de revisión). Indexa por id, nunca por
        posición (AD-11).
        """
        results: dict = {}
        for entry in self._client.messages.batches.results(batch_id):
            r = entry.result
            status = getattr(r, "type", None)
            if status == "succeeded":
                # Un JSON malformado de UN resultado no debe tumbar el resto.
                try:
                    results[entry.custom_id] = {
                        "status": "succeeded", "output": _message_to_json(r.message),
                        "error": None,
                    }
                except (ValueError, json.JSONDecodeError) as exc:
                    results[entry.custom_id] = {
                        "status": "parse_error", "output": None,
                        "error": f"json invalido: {str(exc)[:60]}",
                    }
            else:
                err = getattr(getattr(r, "error", None), "type", status)
                results[entry.custom_id] = {"status": status, "output": None, "error": err}
        return results


def _message_to_json(message) -> dict:
    """Extrae el JSON estructurado del mensaje de un resultado de lote.

    Con `output_config.format=json_schema`, el contenido llega como texto JSON.
    """
    from adapters.llm.chat import parse_json_lenient

    content = getattr(message, "content", None)
    if content is None:
        raise ValueError("Mensaje de lote sin `content`")
    for block in content:
        text = getattr(block, "text", None)
        if text:
            return parse_json_lenient(text)
    raise ValueError("No se encontró bloque de texto JSON en el mensaje")
