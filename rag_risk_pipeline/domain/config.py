"""Configuración única (T009, AD-14, constitución §Config).

Un solo objeto `Settings` lee `.env`. Ningún otro módulo lee `os.environ`. La
clave de API NUNCA se registra en logs ni se serializa: `__repr__` la enmascara
y no hay `asdict` sobre el objeto completo.

**Multi-proveedor.** El registro `PROVIDERS` describe, como dato puro (sin
importar ningún SDK: AD-1), qué proveedores de LLM sabe usar el sistema, con qué
modelos enruta cada intensidad matemática (AD-2), cuánto cuestan y qué palancas
de coste ofrecen (Batch, caché de prefijo). `LLM_PROVIDER` en `.env` elige el
activo; todo lo demás (modelos, precios) se puede sobreescribir por entorno.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class _Secret:
    """Envoltorio de un secreto: no se imprime ni se serializa por accidente."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __bool__(self) -> bool:
        return bool(self._value)

    def __repr__(self) -> str:  # nunca revela el valor
        if not self._value:
            return "<Secret unset>"
        return f"<Secret len={len(self._value)} ****>"

    __str__ = __repr__


@dataclass(frozen=True)
class Provider:
    """Descripción de un proveedor de LLM. Dato puro: el dominio no importa SDKs.

    `api` decide qué adaptador lo habla:
      - "anthropic": SDK propio, con Batch API (50% dto.) y `cache_control` explícito.
      - "openai":    protocolo OpenAI (OpenAI, DeepSeek, Groq y Gemini vía su
                     endpoint compatible). Sin Batch: se paraleliza con hilos; la
                     caché de prefijo es automática y del lado del proveedor.

    `structured` distingue los dos niveles de salida estructurada que existen en
    la práctica: `json_schema` (el proveedor valida contra el esquema) frente a
    `json_object` (solo garantiza JSON; el esquema va en el prompt y lo valida el
    segundo cinturón, principio III).
    """

    name: str
    env_key: str
    api: str                                   # "anthropic" | "openai"
    routing: dict[str, str]                    # math_intensity -> model_id
    prices: dict[str, tuple[float, float]]     # model_id -> (USD/1M in, USD/1M out)
    base_url: str | None = None                # None => URL por defecto del SDK
    structured: str = "json_schema"            # "json_schema" | "json_object"
    batch: bool = False                        # ¿tiene Batch API con descuento?
    batch_mult: float = 1.0                    # multiplicador de precio en Batch
    cache_read_mult: float = 1.0               # precio de leer prefijo cacheado
    min_cacheable_tokens: int = 0              # 0 => sin mínimo (caché automática)
    prices_verified: str | None = None         # fecha; None => precios SIN verificar
    # Techo de salida por chunk. 1500 parecia holgado (la salida media ronda 700),
    # pero ahogaba a medio catalogo: los modelos de razonamiento (Gemini Pro,
    # deepseek-reasoner, GLM) gastan parte del presupuesto pensando y emiten JSON
    # truncado o vacio — y el fallo NO es un error, es un JSON invalido que se
    # contabiliza como chunk perdido. Subir el techo no encarece lo que no se
    # genera; quedarse corto pierde el chunk entero.
    max_output_tokens: int = 4000
    # Parámetros no estándar que hay que colar en el cuerpo de la petición.
    extra_body: dict = field(default_factory=dict)


# Enrutado por intensidad matemática (AD-2).
#
# ⚠ NO cambies este enrutado a la ligera: **la clave de caché incluye el modelo**
# (`domain.cache_key`). El corpus actual (2.820 chunks, 4 libros) ya está extraído
# con ESTE enrutado y re-ejecutar la ingesta cuesta $0. Bajar 'high' a Sonnet
# invalidaría 1.686 chunks y obligaría a re-extraerlos por ~$9: no es un ahorro,
# es tirar trabajo ya pagado.
#
# Para **documentos nuevos** sí conviene abaratar (la extracción es relleno de un
# esquema con vocabulario cerrado, no razonamiento abierto, y no necesita un
# modelo de frontera). Se hace sin tocar código, por .env y solo para esa ingesta:
#     LLM_MODEL_HIGH=claude-sonnet-5   (~3x más barato que Opus)
#     LLM_PROVIDER=deepseek            (~10x más barato)
_ANTHROPIC = Provider(
    name="anthropic",
    env_key="ANTHROPIC_API_KEY",
    api="anthropic",
    routing={"high": "claude-opus-4-8", "medium": "claude-sonnet-5",
             "low": "claude-haiku-4-5"},
    prices={"claude-opus-4-8": (5.0, 25.0), "claude-sonnet-5": (3.0, 15.0),
            "claude-haiku-4-5": (1.0, 5.0)},
    structured="json_schema",
    batch=True,
    batch_mult=0.5,          # Batch API: 50% de descuento (AD-10)
    cache_read_mult=0.1,     # lectura de prefijo cacheado: 10% del input
    min_cacheable_tokens=4096,
    prices_verified="2026-07",
)

# ⚠ TODO lo numérico de los proveedores de abajo (precios Y `cache_read_mult`)
# está SIN VERIFICAR: son valores de lista anotados de memoria, no consultados.
# La compuerta de coste AVISA en voz alta antes de gastar cuando el proveedor
# activo no tiene `prices_verified` (principio V). Confirma en la web del
# proveedor, anota la fecha aquí, o sobreescribe con LLM_PRICES_JSON en el .env.
#
# `cache_read_mult` importa tanto como el precio: el prefijo de sistema (ontología
# + few-shots + esquema) es de varios miles de tokens y se re-envía en CADA chunk.
# Suponerlo sin descuento (1.0) infla la proyección hasta hacer parecer caro a un
# proveedor barato; suponerlo con descuento y equivocarse es peor (subestima el
# gasto). Los valores de abajo son los descuentos de caché automática que anuncian
# los proveedores; Groq no tiene caché de prefijo, y por eso va a 1.0.
_DEEPSEEK = Provider(
    name="deepseek",
    env_key="DEEPSEEK_API_KEY",
    api="openai",
    base_url="https://api.deepseek.com/v1",
    # Todo a `deepseek-chat`, incluido 'high': `deepseek-reasoner` factura sus
    # tokens de razonamiento a precio de salida, y la extracción es relleno de un
    # esquema con vocabulario cerrado, no razonamiento abierto. Si la precisión en
    # chunks matemáticos densos flojea, LLM_MODEL_HIGH=deepseek-reasoner lo revierte.
    routing={"high": "deepseek-chat", "medium": "deepseek-chat",
             "low": "deepseek-chat"},
    prices={"deepseek-reasoner": (0.55, 2.19), "deepseek-chat": (0.27, 1.10)},
    structured="json_object",   # no valida contra JSON Schema; el esquema va en el prompt
    cache_read_mult=0.26,       # caché de contexto automática (hit ≈ 0.07 vs 0.27)
)

_OPENAI = Provider(
    name="openai",
    env_key="OPENAI_API_KEY",
    api="openai",
    routing={"high": "gpt-4.1", "medium": "gpt-4.1-mini", "low": "gpt-4.1-mini"},
    prices={"gpt-4.1": (2.0, 8.0), "gpt-4.1-mini": (0.4, 1.6)},
    structured="json_schema",
    cache_read_mult=0.25,       # cached input ≈ 25% del input
)

# `gemini-2.5-flash-lite` esta RETIRADO (404: "no longer available"), aunque siga
# apareciendo en el listado de modelos — verificado en vivo 2026-07-14. Su relevo,
# `gemini-3.1-flash-lite`, cuesta $0.25/$1.50: bastante mas que los $0.10/$0.40 del
# retirado. Ojo tambien con `gemini-3.5-flash`: pese al nombre "flash" cuesta
# $1.50/$9.00, mas caro en entrada que Pro — no es el modelo barato de la familia.
# Precios verificados contra el catalogo publico de OpenRouter (mismos precios de
# lista de Google); pueden diferir de la facturacion directa de Google.
_GEMINI = Provider(
    name="gemini",
    env_key="GEMINI_API_KEY",
    api="openai",   # endpoint compatible con OpenAI
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    routing={"high": "gemini-2.5-pro", "medium": "gemini-2.5-flash",
             "low": "gemini-3.1-flash-lite"},
    prices={"gemini-2.5-pro": (1.25, 10.0), "gemini-2.5-flash": (0.30, 2.50),
            "gemini-3.1-flash-lite": (0.25, 1.50), "gemini-3.5-flash": (1.50, 9.0)},
    structured="json_schema",
    cache_read_mult=0.25,       # caché implícita
    prices_verified="2026-07-14",
    # Gemini 2.5 razona por defecto y se come el presupuesto de salida: sin esto,
    # ~85% de los chunks volvian vacios o truncados (verificado 2026-07-14). El
    # endpoint compatible con OpenAI acepta `reasoning_effort`.
    extra_body={"reasoning_effort": "none"},
)

_GROQ = Provider(
    name="groq",
    env_key="GROQ_API_KEY",
    api="openai",
    base_url="https://api.groq.com/openai/v1",
    routing={"high": "llama-3.3-70b-versatile", "medium": "llama-3.3-70b-versatile",
             "low": "llama-3.1-8b-instant"},
    prices={"llama-3.3-70b-versatile": (0.59, 0.79), "llama-3.1-8b-instant": (0.05, 0.08)},
    structured="json_object",
    cache_read_mult=1.0,        # Groq no cachea el prefijo: se re-paga entero por chunk
    # Verificado 2026-07-14 contra los endpoints por proveedor de OpenRouter.
    # ⚠ Groq cobra una prima por velocidad de inferencia que aquí NO compra nada:
    # la extracción va en lotes de fondo, no es interactiva. El MISMO Llama-3.3-70B
    # cuesta $0.10/$0.32 en DeepInfra (vs $0.59/$0.79 aquí). Si quieres Llama, la vía
    # barata es el proveedor `openrouter`, no este.
    prices_verified="2026-07-14",
)

# OpenRouter: pasarela con protocolo OpenAI a modelos de terceros. Es la unica via
# practica a GLM (Zhipu/Z.ai) desde aqui, y ademas publica su catalogo y precios en
# un endpoint abierto — por eso estos SI estan verificados (consultados el 2026-07-14
# contra https://openrouter.ai/api/v1/models), a diferencia del resto.
#
# GLM soporta `json_schema` (el proveedor valida la salida contra el esquema), así
# que no cae al modo degradado `json_object` de DeepSeek/Groq.
#
# ⚠ `reasoning: {enabled: False}` NO es opcional. Los GLM son modelos de
# razonamiento y, con él activo, devuelven el JSON **dentro del campo `reasoning`
# y dejan `content` vacío** (verificado en vivo 2026-07-14): la extracción daría
# cero entidades por chunk sin lanzar ningún error. Desactivarlo además abarata —
# los tokens de razonamiento se facturan como salida (139 -> 55 tok en una prueba).
_OPENROUTER = Provider(
    name="openrouter",
    env_key="OPENROUTER_API_KEY",
    api="openai",
    base_url="https://openrouter.ai/api/v1",
    routing={"high": "z-ai/glm-4.7", "medium": "z-ai/glm-4.7",
             "low": "z-ai/glm-4.7-flash"},
    prices={"z-ai/glm-4.7": (0.40, 1.75),
            "z-ai/glm-4.7-flash": (0.06, 0.40),  # más barato que deepseek-chat
            "z-ai/glm-5.2": (0.924, 2.904),      # 1M de contexto
            "z-ai/glm-5": (0.60, 1.92),
            "z-ai/glm-4.6": (0.43, 1.75),
            # Llama por la via barata: el MISMO modelo que sirve Groq a $0.59/$0.79
            # cuesta esto en DeepInfra. Para usarlo:
            #   LLM_PROVIDER=openrouter
            #   LLM_MODEL_HIGH=meta-llama/llama-3.3-70b-instruct
            #   LLM_MODEL_LOW=meta-llama/llama-3.1-8b-instruct
            "meta-llama/llama-3.3-70b-instruct": (0.10, 0.32),
            "meta-llama/llama-3.1-8b-instruct": (0.02, 0.03)},
    structured="json_schema",
    cache_read_mult=1.0,        # sin garantía de caché de prefijo a través de la pasarela
    prices_verified="2026-07-14",
    # `reasoning: disabled` NO es opcional (ver arriba).
    # `provider.sort: price` enruta al backend más barato que sirva el modelo — es
    # lo que hace viable la ruta Llama. ⚠ OpenRouter reparte entre backends, así que
    # el precio efectivo puede variar por petición: los precios de arriba son los del
    # backend más barato en el momento de anotarlos, no un contrato. La compuerta de
    # coste da una estimación, no una factura.
    extra_body={"reasoning": {"enabled": False}, "provider": {"sort": "price"}},
)

PROVIDERS: dict[str, Provider] = {
    p.name: p for p in (_ANTHROPIC, _DEEPSEEK, _OPENAI, _GEMINI, _GROQ, _OPENROUTER)
}

# Dos proveedores, porque son dos gastos con naturalezas distintas:
#
#   - EXTRACCIÓN (`LLM_PROVIDER`): se paga UNA vez por documento y queda en caché.
#     Por defecto Anthropic, porque el corpus actual ya está extraído con él y su
#     caché solo sigue siendo válida mientras no cambie el proveedor ni el modelo.
#   - SÍNTESIS (`LLM_SYNTH_PROVIDER`): se paga en CADA consulta de la webapp, para
#     siempre. Aquí no hay trabajo hundido que proteger, así que va al proveedor
#     más barato. Es el gasto que de verdad crece con el uso.
DEFAULT_PROVIDER = "anthropic"
DEFAULT_SYNTH_PROVIDER = "gemini"

# Compatibilidad: el enrutado de Anthropic sigue exportándose con este nombre.
MODEL_ROUTING: dict[str, str] = dict(_ANTHROPIC.routing)


@dataclass
class Settings:
    provider: Provider
    api_key: _Secret
    neo4j_uri: str
    neo4j_user: str
    neo4j_password: _Secret
    qdrant_url: str
    model_routing: dict[str, str] = field(default_factory=dict)
    prices: dict[str, tuple[float, float]] = field(default_factory=dict)
    cache_db_path: str = str(_PROJECT_ROOT / ".cache" / "graph_extract.db")
    max_concurrency: int = 8            # hilos del extractor sin Batch API
    synth_model: str | None = None      # None => el modelo 'low' del proveedor
    synth_provider_name: str = ""       # "" => el mismo proveedor de la extracción
    app_version: str = "dev"

    @classmethod
    def load(cls, env_path: Path | None = None, provider: str | None = None) -> "Settings":
        """Carga desde `.env`. Punto único de acceso a `os.environ`."""
        try:
            from dotenv import load_dotenv

            load_dotenv(env_path or (_PROJECT_ROOT / ".env"))
        except ImportError:
            pass  # el .env puede haberse exportado por otro medio

        name = (provider or os.environ.get("LLM_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
        try:
            prov = PROVIDERS[name]
        except KeyError as exc:
            raise ValueError(
                f"LLM_PROVIDER={name!r} desconocido; esperado uno de {sorted(PROVIDERS)}"
            ) from exc

        # El enrutado y los precios son del proveedor, pero el .env manda.
        routing = dict(prov.routing)
        for intensity in ("high", "medium", "low"):
            override = os.environ.get(f"LLM_MODEL_{intensity.upper()}")
            if override:
                routing[intensity] = override.strip()

        prices = dict(prov.prices)
        raw_prices = os.environ.get("LLM_PRICES_JSON", "").strip()
        if raw_prices:
            # {"modelo": [in_usd_por_1M, out_usd_por_1M], ...}
            prices.update({m: (float(p[0]), float(p[1]))
                           for m, p in json.loads(raw_prices).items()})

        return cls(
            provider=prov,
            api_key=_Secret(os.environ.get(prov.env_key, "")),
            neo4j_uri=os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
            neo4j_user=os.environ.get("NEO4J_USER", "neo4j"),
            neo4j_password=_Secret(os.environ.get("NEO4J_PASSWORD", "riskrag-local")),
            qdrant_url=os.environ.get("QDRANT_URL", "http://localhost:6333"),
            model_routing=routing,
            prices=prices,
            max_concurrency=int(os.environ.get("LLM_MAX_CONCURRENCY", "8")),
            cache_db_path=(os.environ.get("CACHE_DB_PATH", "").strip()
                           or str(_PROJECT_ROOT / ".cache" / "graph_extract.db")),
            synth_model=os.environ.get("LLM_SYNTH_MODEL") or None,
            synth_provider_name=(os.environ.get("LLM_SYNTH_PROVIDER")
                                 or DEFAULT_SYNTH_PROVIDER).strip().lower(),
            app_version=os.environ.get("APP_VERSION", "dev").strip() or "dev",
        )

    def for_synthesis(self) -> "Settings":
        """Settings del proveedor que responde consultas en la webapp.

        Puede ser otro distinto al de la extracción, y normalmente conviene que lo
        sea: la extracción está anclada a su caché (cambiar de proveedor la
        invalida y obliga a re-pagar), mientras que la síntesis no tiene nada que
        proteger y debe correr en lo más barato.
        """
        if not self.synth_provider_name or self.synth_provider_name == self.provider.name:
            return self
        return Settings.load(provider=self.synth_provider_name)

    def model_for(self, math_intensity: str) -> str:
        try:
            return self.model_routing[math_intensity]
        except KeyError as exc:
            raise ValueError(
                f"math_intensity desconocida: {math_intensity!r}; "
                f"esperada una de {sorted(self.model_routing)}"
            ) from exc

    def model_for_synthesis(self) -> str:
        """Modelo de la síntesis en la webapp: el más barato, salvo override."""
        return self.synth_model or self.model_for("low")

    def price_for(self, model: str) -> tuple[float, float]:
        """(USD/1M in, USD/1M out). Falla en voz alta: un precio inventado en la
        compuerta de coste es peor que un error (principio V)."""
        try:
            return self.prices[model]
        except KeyError as exc:
            raise ValueError(
                f"sin precio para el modelo {model!r} en el proveedor "
                f"{self.provider.name!r}. Añádelo a PROVIDERS o a LLM_PRICES_JSON "
                "en el .env: la compuerta de coste no puede proyectar a ciegas."
            ) from exc

    def require_api_key(self) -> str:
        """Devuelve la clave del proveedor activo; falla si falta (principio IV)."""
        if not self.api_key:
            raise RuntimeError(
                f"{self.provider.env_key} ausente en .env (LLM_PROVIDER="
                f"{self.provider.name}). La ingesta que gasta requiere clave; "
                "abortando en vez de fallar en silencio."
            )
        return self.api_key.reveal()

    def __repr__(self) -> str:  # la clave nunca aparece
        return (
            f"Settings(provider={self.provider.name!r}, neo4j_uri={self.neo4j_uri!r}, "
            f"neo4j_user={self.neo4j_user!r}, qdrant_url={self.qdrant_url!r}, "
            f"api_key={self.api_key!r})"
        )
