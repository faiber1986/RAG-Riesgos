"""Extractor para proveedores sin Batch API (protocolo OpenAI).

Implementa el mismo puerto `Extractor` (submit/collect) que el adaptador de
Anthropic, de modo que `pipeline/graph_extract.py` no cambia. Pero por debajo no
hay lote asíncrono: DeepSeek, Groq y Gemini no tienen Batch API con descuento,
así que se envían llamadas normales **en paralelo con hilos**.

Consecuencias que hay que tener presentes (no son detalles):

  - **No hay 50% de descuento de Batch.** El ahorro viene del precio por token
    del proveedor, no de la palanca de lote. La compuerta de coste lo refleja
    (`Provider.batch_mult = 1.0`).
  - **El trabajo ocurre en `submit()`**, no después. `poll` no hace nada.
  - **Reanudable igual**: `submit()` escribe un libro mayor JSONL *a medida que
    llegan* los resultados, y el `batch_id` es determinista (hash del conjunto de
    chunks). Si el proceso se corta, el siguiente intento recalcula el mismo id,
    encuentra el libro mayor y solo pide lo que falta — nunca se re-factura lo ya
    pagado, que es la misma garantía que da la caché de contenido (AD-11, FR-4).
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock

from .chat import parse_json_lenient
from .prompt import build_system_text

_MAX_ATTEMPTS = 3


class OpenAICompatExtractor:
    """Implementa el puerto Extractor sin Batch API. Recibe chat y Settings (DI)."""

    def __init__(self, chat, settings, output_schema: dict,
                 few_shots: str | None = None, ledger_dir: Path | None = None) -> None:
        self._chat = chat
        self._settings = settings
        self._schema = output_schema
        self.system_text: str = build_system_text(settings, output_schema, few_shots)

        self._ledger_dir = Path(
            ledger_dir or (Path(settings.cache_db_path).parent / "batches"))
        self._ledger_dir.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    # ---- puerto Extractor -------------------------------------------------

    def build_requests(self, chunks: list[dict]) -> list[dict]:
        """Un request por chunk. `chunks`: dicts con chunk_id, text, math_intensity."""
        # La salida estructurada media ronda 700 tok; el techo lo fija el proveedor
        # (`max_output_tokens`) porque los modelos de razonamiento necesitan holgura.
        max_tokens = self._settings.provider.max_output_tokens
        return [
            {
                "custom_id": c["chunk_id"],
                "model": self._settings.model_for(c["math_intensity"]),
                "user": c["text"],
                "max_tokens": max_tokens,
            }
            for c in chunks
        ]

    def submit(self, requests: list[dict]) -> str:
        """Ejecuta las peticiones en paralelo y devuelve el id del libro mayor.

        A diferencia del Batch de Anthropic, aquí `submit` hace el trabajo: al
        volver, los resultados ya están en disco.
        """
        batch_id = _deterministic_id(requests)
        ledger = self._ledger_dir / f"{batch_id}.jsonl"
        done = _read_ledger(ledger)

        pending = [r for r in requests if r["custom_id"] not in done]
        if not pending:
            return batch_id

        fh = ledger.open("a", encoding="utf-8")
        try:
            with ThreadPoolExecutor(max_workers=self._settings.max_concurrency) as pool:
                # as_completed (no pool.map): escribe cada resultado EN CUANTO llega,
                # no en orden de envío. Así un chunk lento (rate-limit, timeout) no
                # bloquea la escritura de los que ya terminaron -> el ledger avanza
                # siempre y la reanudación es efectiva aunque uno se atasque.
                futures = [pool.submit(self._run_one, r) for r in pending]
                for fut in as_completed(futures):
                    rec = fut.result()
                    # Persiste al llegar: un corte no pierde lo ya pagado (AD-11).
                    with self._lock:
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        fh.flush()
        finally:
            fh.close()
        return batch_id

    def collect(self, batch_id: str) -> dict:
        """Lee el libro mayor: {custom_id: {status, output, error}}."""
        return _read_ledger(self._ledger_dir / f"{batch_id}.jsonl")

    # ---- interno ----------------------------------------------------------

    def _run_one(self, req: dict) -> dict:
        """Una llamada con reintentos. Un fallo se contabiliza, no se propaga:
        un chunk caído no debe tumbar la ingesta entera del libro."""
        schema = self._schema if self._settings.provider.structured != "none" else None
        last: Exception | None = None
        for attempt in range(_MAX_ATTEMPTS):
            try:
                text = self._chat.complete(
                    system=self.system_text, user=req["user"], model=req["model"],
                    max_tokens=req["max_tokens"], json_schema=schema)
                return {"custom_id": req["custom_id"], "status": "succeeded",
                        "output": parse_json_lenient(text), "error": None}
            except (ValueError, json.JSONDecodeError) as exc:
                # JSON irreparable: reintentar no ayuda, el modelo ya respondió.
                return {"custom_id": req["custom_id"], "status": "parse_error",
                        "output": None, "error": f"json invalido: {str(exc)[:60]}"}
            except Exception as exc:   # red, rate-limit, 5xx: transitorios
                last = exc
                if attempt == _MAX_ATTEMPTS - 1:
                    break
                # Backoff exponencial con jitter: los rate-limits de Groq/DeepSeek
                # llegan en ráfaga cuando se paraleliza.
                time.sleep(min(2 ** attempt + random.random(), 30))
        return {"custom_id": req["custom_id"], "status": "errored", "output": None,
                "error": f"{type(last).__name__}: {str(last)[:80]}"}


def _deterministic_id(requests: list[dict]) -> str:
    """Id estable para el mismo conjunto de chunks+modelos: hace `submit`
    reanudable sin depender de un id que devuelva el proveedor."""
    material = "\x1f".join(sorted(f"{r['custom_id']}:{r['model']}" for r in requests))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _read_ledger(path: Path) -> dict:
    if not path.exists():
        return {}
    out: dict = {}
    for line in path.open(encoding="utf-8"):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue          # línea truncada por un corte: se reintentará
        out[rec["custom_id"]] = {"status": rec["status"], "output": rec.get("output"),
                                 "error": rec.get("error")}
    return out
