"""Clientes de chat, uno por protocolo (Anthropic nativo / protocolo OpenAI).

Ambos exponen la misma forma mínima — `complete(...) -> str` — para que la
síntesis y la extracción no sepan a quién le están hablando. Todo lo que difiere
entre proveedores (nombre del parámetro de tokens, cómo se pide JSON, dónde vive
el `system`) queda encapsulado aquí.

DeepSeek, Groq y Gemini hablan el protocolo de OpenAI, así que los cuatro se
sirven con el mismo SDK cambiando `base_url` (`Provider.base_url`).
"""
from __future__ import annotations

import json
import re


def parse_json_lenient(text: str) -> dict:
    """Parsea el JSON de una respuesta tolerando las rarezas habituales.

    Los proveedores en modo `json_object` (DeepSeek, Groq) a veces envuelven la
    salida en una valla ```json o dejan una coma colgante. Reparar eso aquí evita
    perder un chunk ya pagado; si sigue sin ser JSON, propaga el error y el
    chunk se contabiliza como fallo (no se inventa una extracción vacía).
    """
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        # Comas colgantes (`, }` / `, ]`), rareza ocasional de la salida estructurada.
        return json.loads(re.sub(r",\s*([}\]])", r"\1", s))


class AnthropicChat:
    """Chat contra la API de Claude. Recibe el cliente ya construido (DI)."""

    api = "anthropic"

    def __init__(self, client) -> None:
        # `client` queda expuesto: el extractor en Batch necesita el SDK crudo
        # (batches.create/results), que no cabe en la interfaz de chat.
        self.client = client
        self._client = client

    def complete(self, *, system: str, user: str, model: str, max_tokens: int,
                 json_schema: dict | None = None) -> str:
        params: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if json_schema is not None:
            params["output_config"] = {
                "format": {"type": "json_schema", "schema": json_schema}}
        if model.startswith("claude-sonnet"):
            # Sonnet 5 activaría adaptive thinking si se omite `thinking`; para
            # una tarea determinista y barata lo desactivamos explícitamente.
            params["thinking"] = {"type": "disabled"}
        r = self._client.messages.create(**params)
        return "".join(b.text for b in r.content if getattr(b, "type", None) == "text")

    def count_tokens(self, text: str, model: str) -> int:
        r = self._client.messages.count_tokens(
            model=model, messages=[{"role": "user", "content": text}])
        return r.input_tokens


class OpenAICompatChat:
    """Chat contra cualquier proveedor que hable el protocolo de OpenAI."""

    api = "openai"

    def __init__(self, client, structured: str = "json_schema",
                 extra_body: dict | None = None) -> None:
        self.client = client
        self._client = client
        self._structured = structured
        self._extra_body = extra_body or {}

    def complete(self, *, system: str, user: str, model: str, max_tokens: int,
                 json_schema: dict | None = None) -> str:
        params: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [
                # El `system` va primero y es idéntico entre peticiones: es la
                # condición para que la caché de prefijo automática del proveedor
                # acierte (no hay marcador que poner, a diferencia de Anthropic).
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if json_schema is not None:
            if self._structured == "json_schema":
                # El proveedor valida contra el esquema (OpenAI, Gemini).
                params["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "extraction", "schema": json_schema,
                                    "strict": False},
                }
            else:
                # DeepSeek y Groq solo prometen JSON parseable; el esquema viaja
                # en el prompt (prompt.schema_in_prompt) y lo hace cumplir el
                # segundo cinturón.
                params["response_format"] = {"type": "json_object"}
        if self._extra_body:
            params["extra_body"] = self._extra_body
        r = self._client.chat.completions.create(**params)
        msg = r.choices[0].message
        content = msg.content or ""
        if not content.strip():
            # Red de seguridad: los modelos de razonamiento (GLM y otros, vía
            # OpenRouter) pueden devolver la respuesta en `reasoning` y dejar
            # `content` vacío. Sin esto, la extracción daría cero entidades por
            # chunk sin lanzar ningún error — un fallo silencioso y caro.
            content = str(getattr(msg, "reasoning", "") or "")
        return content

    def count_tokens(self, text: str, model: str) -> int:
        """Sin endpoint gratuito de conteo: se estima offline (~4 chars/token).

        No es una llamada a la API a propósito — contar tokens cobrando sería
        absurdo en una compuerta cuyo objetivo es *no* gastar (principio V).
        """
        from .prompt import estimate_tokens

        return estimate_tokens(text)


def build_chat(settings):
    """Construye el cliente de chat del proveedor activo. Único punto que
    importa un SDK de proveedor: el resto del sistema recibe la interfaz."""
    prov = settings.provider
    key = settings.require_api_key()

    if prov.api == "anthropic":
        import anthropic

        # La red de este entorno es inestable: el SDK reintenta los transitorios
        # en vez de crashear el pipeline.
        return AnthropicChat(anthropic.Anthropic(api_key=key, max_retries=8, timeout=60.0))

    if prov.api == "openai":
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                f"El proveedor {prov.name!r} necesita el SDK de OpenAI. "
                "Instálalo con:  pip install 'openai>=1.40'"
            ) from exc

        return OpenAICompatChat(
            # Timeout/reintentos acotados: un chunk que no responde debe FALLAR
            # rápido (se cuenta como fallo y se recupera en un re-run cache-aware),
            # no colgar el lote entero varios minutos. Antes 8x90s podia atascar
            # un libro cerca del final por un solo chunk problematico.
            OpenAI(api_key=key, base_url=prov.base_url, max_retries=3, timeout=45.0),
            structured=prov.structured,
            extra_body=prov.extra_body,
        )

    raise ValueError(f"protocolo de proveedor desconocido: {prov.api!r}")
