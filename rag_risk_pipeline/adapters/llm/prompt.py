"""Prompt de extracción compartido por todos los proveedores (AD-9, AD-10).

Funciones puras: no importan ningún SDK y se testean sin cliente. El adaptador
de Anthropic las envuelve en bloques con `cache_control`; el de protocolo OpenAI
las manda como un `system` de texto plano (allí la caché de prefijo es
automática y del lado del proveedor, sin marcadores).
"""
from __future__ import annotations

import json
from pathlib import Path

_FEW_SHOTS_PATH = Path(__file__).resolve().parent / "few_shots.md"


def load_default_few_shots() -> str:
    """Few-shots de extracción empaquetados (superan el mínimo cacheable)."""
    return _FEW_SHOTS_PATH.read_text(encoding="utf-8") if _FEW_SHOTS_PATH.exists() else ""


def estimate_tokens(text: str) -> int:
    """Estimación offline de tokens (~4 chars/token). Para el dry-run sin API."""
    return max(1, len(text) // 4)


# Prefijo mínimo cacheable de Anthropic: 4.096 tokens en Opus 4.8 y Haiku 4.5
# (2.048 en Sonnet 5). Si la ontología + few-shots quedan por debajo, el caching
# FALLA EN SILENCIO (cache_creation_input_tokens=0). La compuerta de coste debe
# confirmar que se supera antes de gastar. Los proveedores OpenAI-compatibles no
# tienen este mínimo (Provider.min_cacheable_tokens = 0).
MIN_CACHEABLE_TOKENS = 4096

_EXTRACTION_INSTRUCTIONS = (
    "Eres un extractor de grafos de conocimiento sobre riesgo financiero. "
    "Extrae Entidades y Aristas del fragmento usando EXCLUSIVAMENTE el "
    "vocabulario cerrado que sigue. No inventes tipos de nodo ni de arista. "
    "No propongas aristas entre tipos de riesgo (RiskType→RiskType): esas son "
    "semilla curada, no salida tuya. Nombres canónicos en inglés; incluye "
    "alias en español cuando el término aparezca traducido. Devuelve solo el "
    "JSON que exige el esquema de salida."
)


def build_stable_prefix(ontology_vocabulary: dict, few_shots: str = "") -> str:
    """Prefijo de sistema estable (instrucciones + vocabulario + ejemplos).

    Es *estable* a propósito: va delante de todo y no contiene nada que varíe por
    petición, que es la condición para que la caché de prefijo funcione (el texto
    del chunk va después, en el turno de usuario).
    """
    vocab_text = json.dumps(ontology_vocabulary, ensure_ascii=False, indent=2)
    prefix = (
        f"{_EXTRACTION_INSTRUCTIONS}\n\n"
        f"# Vocabulario cerrado\n{vocab_text}\n"
    )
    if few_shots:
        prefix += f"\n# Ejemplos\n{few_shots}\n"
    return prefix


# Keywords de validación que la salida estructurada NO admite (verificado contra
# la API de Anthropic 2026-07: "For 'number' type, properties maximum, minimum
# are not supported"). Se quitan del schema-para-la-API; el rango/longitud lo
# sigue validando el segundo cinturón (graph_node/edge.schema.json), que
# controlamos nosotros.
_UNSUPPORTED_SCHEMA_KEYS = frozenset({
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "minLength", "maxLength", "pattern", "format",
    "minItems", "maxItems", "uniqueItems",
    "$schema", "$id",
})


def sanitize_schema(node):
    """Copia recursiva del schema sin keywords no soportados por la salida estructurada."""
    if isinstance(node, dict):
        return {k: sanitize_schema(v) for k, v in node.items()
                if k not in _UNSUPPORTED_SCHEMA_KEYS}
    if isinstance(node, list):
        return [sanitize_schema(v) for v in node]
    return node


def schema_in_prompt(output_schema: dict) -> str:
    """Bloque de esquema para proveedores que solo garantizan `json_object`.

    DeepSeek y Groq no validan contra JSON Schema: solo prometen que la salida es
    JSON parseable. El esquema viaja entonces en el prompt y quien lo hace cumplir
    es el segundo cinturón (`graph_extract.parse_extraction` descarta lo inválido
    en vez de tumbar el chunk, principio III).
    """
    return (
        "\n# Esquema de salida OBLIGATORIO\n"
        "Responde con un ÚNICO objeto JSON que valide contra este JSON Schema. "
        "Sin texto antes ni después, sin ```json.\n"
        + json.dumps(sanitize_schema(output_schema), ensure_ascii=False, indent=2)
        + "\n"
    )


def build_system_text(settings, output_schema: dict, few_shots: str | None = None) -> str:
    """Prefijo de sistema **exacto** que verá el proveedor activo.

    El dry-run lo necesita para contar tokens sin gastar ni pedir clave de API:
    en los proveedores que solo dan `json_object` el esquema va dentro del prompt,
    y eso son varios miles de tokens que la proyección de coste no puede ignorar.
    """
    from domain.ontology import ontology_vocabulary

    if few_shots is None:
        few_shots = load_default_few_shots()
    text = build_stable_prefix(ontology_vocabulary(), few_shots)
    if settings.provider.structured != "json_schema":
        text += schema_in_prompt(output_schema)
    return text
