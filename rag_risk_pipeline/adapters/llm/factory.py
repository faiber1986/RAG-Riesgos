"""Cableado del proveedor activo. Único sitio donde se decide "quién habla".

El pipeline (`run_all`) y la webapp (`query`) piden aquí un extractor, una
síntesis o un contador de tokens, y reciben algo que satisface el puerto. Ningún
otro módulo nombra a Anthropic, DeepSeek, OpenAI, Gemini ni Groq.
"""
from __future__ import annotations

import time

from .chat import build_chat


def build_extractor(settings, output_schema: dict, chat=None):
    """Extractor del puerto `Extractor` para el proveedor activo.

    Anthropic va por Batch API (50% de descuento + `cache_control` de 1h); el
    resto, por llamadas paralelas (no tienen Batch). Devuelve `(extractor, chat)`
    porque quien llama necesita el chat para contar tokens en la compuerta.
    """
    chat = chat or build_chat(settings)

    if settings.provider.api == "anthropic":
        from adapters.anthropic.extractor import AnthropicBatchExtractor

        return AnthropicBatchExtractor(chat.client, settings, output_schema), chat

    from .extractor import OpenAICompatExtractor

    return OpenAICompatExtractor(chat, settings, output_schema), chat


def build_poll(settings, chat):
    """Espera a que termine el lote. Solo Anthropic tiene algo que esperar: en
    los demás proveedores `submit()` ya hizo el trabajo, así que no hay poll."""
    if settings.provider.api != "anthropic":
        return None

    import anthropic

    client = chat.client

    def poll(batch_id: str) -> None:
        while True:
            try:
                b = client.messages.batches.retrieve(batch_id)
                if b.processing_status == "ended":
                    return
            except (anthropic.APIConnectionError, anthropic.APITimeoutError) as e:
                # Blip de red transitorio: no crashea el poll, reintenta.
                print(f"[poll] {type(e).__name__} transitorio; reintento en 20s", flush=True)
            time.sleep(20)

    return poll


def build_synthesizer(settings, cache=None, chat=None):
    """Sintetizador de la webapp: modelo barato + caché de respuestas.

    Usa `LLM_SYNTH_PROVIDER`, que puede diferir del de la extracción: esta es la
    llamada que se paga en cada consulta, y no está atada a ninguna caché de
    extracción que proteger.
    """
    from .synthesizer import AnswerSynthesizer

    synth_settings = settings.for_synthesis()
    chat = chat or build_chat(synth_settings)
    return AnswerSynthesizer(chat, model=synth_settings.model_for_synthesis(), cache=cache)
