"""Verifica que el entorno local puede hablar con la API de Claude.

Corre esto antes de construir nada encima. Una clave invalida descubierta aqui
cuesta dos centimos; descubierta despues de montar el pipeline de extraccion,
cuesta una tarde.

    python scripts/check_env.py
"""

from __future__ import annotations

import os
import sys

import anthropic
from dotenv import load_dotenv

# El modelo mas barato: esto valida credenciales, no capacidad.
SMOKE_MODEL = "claude-haiku-4-5"

# Los tres modelos entre los que graph_extract.py enruta por math_intensity.
ROUTED_MODELS = ("claude-haiku-4-5", "claude-sonnet-5", "claude-opus-4-8")


def main() -> int:
    load_dotenv()

    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        print("FALLO: ANTHROPIC_API_KEY no esta definida.", file=sys.stderr)
        print("       Revisa que .env exista y que el nombre de la variable", file=sys.stderr)
        print("       sea exactamente ANTHROPIC_API_KEY.", file=sys.stderr)
        return 1

    print(f"ANTHROPIC_API_KEY presente ({len(key)} caracteres)")

    client = anthropic.Anthropic()

    try:
        resp = client.messages.create(
            model=SMOKE_MODEL,
            max_tokens=16,
            messages=[{"role": "user", "content": "Responde solo: ok"}],
        )
    except anthropic.AuthenticationError:
        print("FALLO: la clave existe pero la API la rechaza (401).", file=sys.stderr)
        print("       Puede estar truncada, revocada, o ser de otra organizacion.", file=sys.stderr)
        return 1
    except anthropic.APIConnectionError as e:
        print(f"FALLO: no se pudo alcanzar la API -> {e}", file=sys.stderr)
        return 1

    text = next((b.text for b in resp.content if b.type == "text"), "")
    print(f"Llamada a {SMOKE_MODEL} OK -> {text.strip()!r}")
    print(f"  tokens: {resp.usage.input_tokens} in / {resp.usage.output_tokens} out")

    # El enrutado por math_intensity depende de tener acceso a los tres modelos.
    # Un 404 aqui significa que la organizacion no tiene ese modelo habilitado.
    print("\nAcceso a los modelos del enrutado:")
    missing = []
    for model in ROUTED_MODELS:
        try:
            info = client.models.retrieve(model)
            print(f"  {model:20} OK  ({info.max_input_tokens:,} tokens de contexto)")
        except anthropic.NotFoundError:
            print(f"  {model:20} NO DISPONIBLE")
            missing.append(model)

    if missing:
        print(f"\nADVERTENCIA: sin acceso a {', '.join(missing)}.", file=sys.stderr)
        print("graph_extract.py enruta por math_intensity y los necesita todos.", file=sys.stderr)
        return 1

    print("\nEntorno listo.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
