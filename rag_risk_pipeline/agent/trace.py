"""Trazado de la ruta de decisión completa (RF-05, Fase 4 del SPEC).

Criterio de aceptación del SPEC: «dada cualquier consulta pasada, puedes
reconstruir la ruta de decisión completa». Eso es exactamente un registro
append-only con una línea por consulta: qué se preguntó, si se descompuso, qué
herramientas se llamaron en qué orden con qué argumentos y por qué, cuántos
fragmentos devolvió cada una, con qué confianza y en cuánto tiempo.

Se implementa en JSONL local en vez de con Langfuse por una razón concreta: no
introduce ni una cuenta externa ni una clave ni un servicio del que dependa el
arranque, y el fichero se lee con `jq`. `Tracer` es un puerto (`domain.ports`),
así que enchufar Langfuse u OpenTelemetry después es escribir otra clase con un
solo método — no tocar el agente.

El trazado NUNCA rompe una consulta: si el disco falla, se pierde la traza, no
la respuesta.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path

# Se recorta el texto de los fragmentos fuera de la traza: el objetivo es la
# ruta de DECISIÓN, no una segunda copia del corpus. Un JSONL que crece a ritmo
# de corpus deja de abrirse a los pocos días.
DEFAULT_TRACE_PATH = Path(".cache") / "agent_traces.jsonl"


class NullTracer:
    """No registra nada. El valor por defecto en tests."""

    def record(self, run: dict) -> None:
        return None


class JsonlTracer:
    """Append-only, una línea JSON por consulta.

    El lock protege de dos peticiones concurrentes de la webapp: FastAPI sirve
    `answer` en un hilo por petición (`asyncio.to_thread`), y dos escrituras
    entrelazadas producirían una línea corrupta que rompe el `jq` de después.
    """

    def __init__(self, path=DEFAULT_TRACE_PATH) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def record(self, run: dict) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(run, ensure_ascii=False, default=str)
            with self._lock, self._path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:                             # noqa: BLE001
            # Observabilidad caída no es consulta caída. Se traga TODO a
            # propósito, no solo OSError: una ruta mal configurada puede dar
            # ValueError, y un objeto raro en la traza, TypeError. Ninguno de
            # los dos justifica devolverle un error al analista.
            return None


def build_tracer(path=None):
    """Tracer según el entorno. `AGENT_TRACE=0` lo apaga; `AGENT_TRACE_PATH`
    mueve el fichero."""
    if os.getenv("AGENT_TRACE", "1") in ("0", "false", "False"):
        return NullTracer()
    return JsonlTracer(path or os.getenv("AGENT_TRACE_PATH") or DEFAULT_TRACE_PATH)


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def build_record(*, run_id: str, question: str, cross_risk: bool, response: dict,
                 started: float) -> dict:
    """Arma la línea de traza a partir de la respuesta ya serializada."""
    agent = response.get("agent", {})
    return {
        "run_id": run_id,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "question": question,
        "cross_risk_allowed": cross_risk,
        "answerable": response.get("answerable"),
        "mode": response.get("mode"),
        "modes_used": response.get("modes_used", []),
        "inferred_risk_type": response.get("inferred_risk_type"),
        "decomposed": agent.get("decomposed", False),
        "sub_questions": agent.get("sub_questions", []),
        "iterations": agent.get("iterations", 0),
        "confidence": agent.get("confidence"),
        "exhausted": agent.get("exhausted", False),
        "synthesized": bool(response.get("answer")),
        "fragments_returned": len(response.get("fragments") or []),
        "steps": agent.get("steps", []),
        "total_latency_ms": round((time.perf_counter() - started) * 1000, 2),
    }
