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
import sys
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


class StdoutJsonTracer:
    """Emite una línea JSON estructurada a `stdout` para Fluent Bit / Cloud Logging.

    En Kubernetes los pods son efímeros: escribir solo en disco perdería las
    trazas al rotar réplicas. Emitir JSON de una línea por `stdout` permite que
    el DaemonSet de Fluent Bit recolecte `/var/log/containers/*.log` sin acoplar
    el agente a ningún SDK cloud (FRO-4).
    """

    def __init__(self, stream=None, version: str | None = None) -> None:
        self._stream = stream
        self._version = version or os.getenv("APP_VERSION", "dev")
        self._lock = threading.Lock()

    def record(self, run: dict) -> None:
        try:
            severity = "WARNING" if run.get("exhausted") or not run.get("answerable") else "INFO"
            payload = {
                "event": "riskrag_agent_trace",
                "severity": severity,
                "service": "riskrag-webapp",
                "version": self._version,
                **run,
            }
            line = json.dumps(payload, ensure_ascii=False, default=str)
            out = self._stream if self._stream is not None else sys.stdout
            with self._lock:
                out.write(line + "\n")
                out.flush()
        except Exception:                             # noqa: BLE001
            return None


class CompositeTracer:
    """Encadena varios `Tracer` independientes (p. ej. JSONL + stdout + Prometheus)."""

    def __init__(self, tracers) -> None:
        self._tracers = tuple(t for t in tracers if t is not None)

    def record(self, run: dict) -> None:
        for tracer in self._tracers:
            try:
                tracer.record(run)
            except Exception:                         # noqa: BLE001
                continue


def build_tracer(path=None, extra_tracers=()):
    """Tracer según el entorno. `AGENT_TRACE=0` apaga disco/stdout; `AGENT_TRACE_STDOUT=1`
    añade emisión JSON por `stdout` para contenedores; `extra_tracers` encadena métricas."""
    tracers = []
    if os.getenv("AGENT_TRACE", "1") not in ("0", "false", "False"):
        tracers.append(JsonlTracer(path or os.getenv("AGENT_TRACE_PATH") or DEFAULT_TRACE_PATH))
        if os.getenv("AGENT_TRACE_STDOUT", "0") in ("1", "true", "True"):
            tracers.append(StdoutJsonTracer())
    tracers.extend(t for t in extra_tracers if t is not None)
    if not tracers:
        return NullTracer()
    if len(tracers) == 1:
        return tracers[0]
    return CompositeTracer(tracers)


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
