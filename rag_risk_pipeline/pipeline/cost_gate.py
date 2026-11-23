"""Compuerta de coste antes de gastar (T026 núcleo, principio V, AD-10).

Ningún lote se envía sin proyectar su coste por modelo y obtener confirmación.
`--dry-run` **no** incurre en gasto (usa un contador de tokens inyectable; con la
API real, `count_tokens` es gratuito). Avisa en voz alta si el prefijo de sistema
no supera el mínimo cacheable, porque entonces el caching fallaría en silencio.

La versión completa (proyección con multiplicadores finos, recalibración tras el
primer libro) se endurece en T034/T035.
"""
from __future__ import annotations

from dataclasses import dataclass

EST_OUTPUT_TOKENS = 700    # salida estructurada media por chunk (estimación)

# Los precios y las palancas (Batch, caché de prefijo, mínimo cacheable) los
# aporta el proveedor activo vía `settings` (domain.config.PROVIDERS): la
# proyección de un lote en DeepSeek no puede usar los multiplicadores de la Batch
# API de Anthropic, que DeepSeek no tiene.


@dataclass
class ModelProjection:
    model: str
    n_chunks: int
    input_tokens: int
    est_output_tokens: int
    usd: float


def project_cost(chunks: list[dict], settings, count_tokens_fn=None, system_tokens: int = 0,
                 cache=None, ontology_fp: str | None = None) -> dict:
    """Proyecta el coste del lote por modelo.

    El conteo de tokens por chunk se toma de `chunk["token_count"]` si está
    precomputado (lo calcula el chunking con el tokenizer local, sin API); si no,
    de `count_tokens_fn(text)`. Así la proyección NO hace una llamada por chunk:
    el único `count_tokens` real es el del prefijo de sistema (para `cache_ok`).

    **Consciente de la caché** (T034): si se pasan `cache` y `ontology_fp`, los
    chunks ya cacheados se excluyen de la proyección — el gasto real solo cubre lo
    que falta por extraer (antes la compuerta sobreestimaba re-cuenta lo cacheado).

    Modelo de coste (estimación; por eso existe la compuerta):
      - por chunk: `chunk_tokens` a precio pleno + prefijo (0.1x cacheado / pleno
        sin caché) + `EST_OUTPUT_TOKENS` de salida.
      - todo con el multiplicador de Batch (0.5x).
    """
    from domain.cache_key import cache_key

    prov = settings.provider
    by_model: dict[str, ModelProjection] = {}
    n_cached = 0
    for c in chunks:
        model = settings.model_for(c["math_intensity"])
        settings.price_for(model)   # falla ya si no hay precio: no se proyecta a ciegas
        # Excluir chunks ya cacheados: no se re-facturan (FR-4).
        if cache is not None and ontology_fp is not None:
            key = cache_key(c["text"], model, ontology_fp)
            if cache.get(key) is not None:
                n_cached += 1
                continue
        ct = c.get("token_count")
        if ct is None:
            if count_tokens_fn is None:
                raise ValueError("chunk sin token_count y sin count_tokens_fn")
            ct = count_tokens_fn(c["text"])
        p = by_model.get(model)
        if p is None:
            p = ModelProjection(model, 0, 0, 0, 0.0)
            by_model[model] = p
        p.n_chunks += 1
        p.input_tokens += ct
        p.est_output_tokens += EST_OUTPUT_TOKENS

    # `cache_ok` responde: ¿se activará la caché de prefijo? En Anthropic hay un
    # mínimo duro (4.096 tok) por debajo del cual FALLA EN SILENCIO. En los
    # proveedores OpenAI-compatibles la caché es automática y sin mínimo, así que
    # `min_cacheable_tokens = 0` y la condición se cumple siempre.
    cache_ok = system_tokens >= prov.min_cacheable_tokens
    total_usd = 0.0
    for model, p in by_model.items():
        in_price, out_price = settings.price_for(model)
        input_usd = (p.input_tokens / 1e6) * in_price
        output_usd = (p.est_output_tokens / 1e6) * out_price
        if cache_ok:
            # una creación de caché + lecturas al múltiplo del proveedor
            prefix_usd = (system_tokens / 1e6) * in_price
            prefix_usd += (p.n_chunks * system_tokens / 1e6) * in_price * prov.cache_read_mult
        else:
            # SIN caching: cada chunk re-paga el prefijo completo (proyección honesta)
            prefix_usd = (p.n_chunks * system_tokens / 1e6) * in_price
        subtotal = (input_usd + output_usd + prefix_usd) * prov.batch_mult
        p.usd = round(subtotal, 4)
        total_usd += p.usd

    return {
        "by_model": {m: p for m, p in by_model.items()},
        "total_usd": round(total_usd, 2),
        "system_tokens": system_tokens,
        "cache_ok": cache_ok,
        "cached_chunks": n_cached,
        "provider": prov.name,
        "batch": prov.batch,
        "min_cacheable_tokens": prov.min_cacheable_tokens,
        "prices_verified": prov.prices_verified,
    }


def format_projection(proj: dict) -> str:
    modo = "Batch, 50% dto." if proj.get("batch") else "llamadas paralelas, sin dto. de lote"
    lines = [f"Proyección de coste — proveedor: {proj.get('provider','?')} ({modo}):"]
    for m, p in sorted(proj["by_model"].items()):
        lines.append(f"  {m:26s} {p.n_chunks:5d} chunks  ~{p.input_tokens:>8d} tok_in  ${p.usd:>7.4f}")
    lines.append(f"  {'TOTAL':26s} {'':5s}          {'':>12s}  ${proj['total_usd']:>7.2f}")
    if proj.get("cached_chunks"):
        lines.append(f"  ({proj['cached_chunks']} chunks ya en caché, excluidos del coste)")
    if not proj.get("prices_verified"):
        lines.append(
            f"  [AVISO] los precios de '{proj.get('provider')}' NO están verificados: "
            "son precios de lista anotados en domain/config.py, no consultados. "
            "Confirma en la web del proveedor (o pon LLM_PRICES_JSON en el .env) "
            "antes de fiarte de esta cifra."
        )
    if not proj["cache_ok"]:
        lines.append(
            f"  [AVISO] prefijo de sistema = {proj['system_tokens']} tok < "
            f"{proj.get('min_cacheable_tokens')}: el prompt caching NO se activará. El coste "
            "de arriba ya está proyectado SIN caching (honesto). Para el corpus completo, "
            "añade few-shots que superen el umbral antes de gastar (AD-10)."
        )
    return "\n".join(lines)


class CostGateAborted(RuntimeError):
    """El operador no confirmó el gasto, o es un dry-run."""


def gate(proj: dict, *, dry_run: bool = False, assume_yes: bool = False,
         confirm_fn=input) -> bool:
    """Decide si proceder. `dry_run` nunca gasta; sin `assume_yes` pide confirmación.

    Devuelve True si se debe enviar el lote; lanza CostGateAborted si no.
    """
    print(format_projection(proj))
    if dry_run:
        raise CostGateAborted("dry-run: proyección mostrada, cero gasto.")
    # cache_ok=False ya no bloquea: la proyección es honesta (sin caching) y el
    # operador confirma el número real. El bloqueo duro era una falsa alarma para
    # prefijos diminutos; la transparencia es la salvaguarda (principio V).
    if assume_yes:
        return True
    ans = confirm_fn(f"\n¿Enviar el lote por ~${proj['total_usd']:.2f}? [escribe 'si']: ").strip().lower()
    if ans not in ("si", "sí", "y", "yes"):
        raise CostGateAborted("no confirmado por el operador.")
    return True
