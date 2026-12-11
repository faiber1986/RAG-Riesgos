"""Telemetría operativa y MLOps en el borde HTTP (`webapp/`).

Satisface FRO-2, FRO-3 y FRO-4 (`specs/002-gcp-mlops-deployment`) sin introducir
dependencias de infraestructura en `domain/` ni en `agent/` (AD-1, Enmienda 1.1.0):

  1. Exposición Prometheus (`text/plain; version=0.0.4; charset=utf-8`) sin
     estado global frágil: soporta instancias aisladas en tests y un singleton
     `METRICS` en producción, recolectable por anotaciones `prometheus.io/*`
     (Estud-IA Semana 4 · Sesión 8).
  2. Métricas RED HTTP (`riskrag_http_requests_total`,
     `riskrag_http_request_duration_seconds`) + métricas MLOps del GraphRAG
     (`riskrag_queries_total`, `riskrag_query_latency_seconds`,
     `riskrag_agent_confidence`, `riskrag_agent_iterations`,
     `riskrag_fragments_returned`).
  3. `PrometheusMetricsTracer`: adaptador del puerto `Tracer` (`record(run)`).
     Nunca lanza excepciones: una falla de telemetría jamás tumba una consulta.
  4. `check_readiness`: sonda diferencial para `GET /readyz` que comprueba
     conectividad real a Qdrant y Neo4j con timeout corto e inyección de dobles
     para pruebas unitarias deterministas.
"""
from __future__ import annotations

import math
import threading
from typing import Callable

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

DEFAULT_HTTP_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
DEFAULT_QUERY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 45.0)
CONFIDENCE_BUCKETS = (0.1, 0.25, 0.4, 0.55, 0.7, 0.8, 0.9, 0.95, 1.0)
ITERATION_BUCKETS = (1.0, 2.0, 3.0, 4.0, 6.0, 10.0)
FRAGMENT_BUCKETS = (0.0, 1.0, 2.0, 4.0, 6.0, 10.0, 20.0)


def _escape_label(val: object) -> str:
    s = str(val)
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(label_names: tuple[str, ...], label_values: tuple[str, ...],
                   extra: tuple[tuple[str, str], ...] = ()) -> str:
    pairs = list(zip(label_names, label_values)) + list(extra)
    if not pairs:
        return ""
    inner = ",".join(f'{k}="{_escape_label(v)}"' for k, v in pairs)
    return f"{{{inner}}}"


def _format_num(v: float | int) -> str:
    if isinstance(v, float):
        if math.isnan(v):
            return "NaN"
        if math.isinf(v):
            return "+Inf" if v > 0 else "-Inf"
        return f"{v:.6g}"
    return str(v)


class _Counter:
    def __init__(self, name: str, help_text: str, label_names: tuple[str, ...]) -> None:
        self.name = name
        self.help_text = help_text
        self.label_names = label_names
        self._values: dict[tuple[str, ...], float] = {}
        self._lock = threading.Lock()

    def inc(self, amount: float = 1.0, **labels: object) -> None:
        key = tuple(str(labels.get(k, "")) for k in self.label_names)
        with self._lock:
            self._values[key] = self._values.get(key, 0.0) + amount

    def render(self) -> list[str]:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} counter",
        ]
        with self._lock:
            items = sorted(self._values.items())
        for key, val in items:
            lbl = _format_labels(self.label_names, key)
            lines.append(f"{self.name}{lbl} {_format_num(int(val) if val.is_integer() else val)}")
        return lines


class _Gauge:
    def __init__(self, name: str, help_text: str, label_names: tuple[str, ...]) -> None:
        self.name = name
        self.help_text = help_text
        self.label_names = label_names
        self._values: dict[tuple[str, ...], float] = {}
        self._lock = threading.Lock()

    def set(self, value: float, **labels: object) -> None:
        key = tuple(str(labels.get(k, "")) for k in self.label_names)
        with self._lock:
            self._values[key] = float(value)

    def render(self) -> list[str]:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} gauge",
        ]
        with self._lock:
            items = sorted(self._values.items())
        for key, val in items:
            lbl = _format_labels(self.label_names, key)
            lines.append(f"{self.name}{lbl} {_format_num(int(val) if val.is_integer() else val)}")
        return lines


class _Histogram:
    def __init__(self, name: str, help_text: str, label_names: tuple[str, ...],
                 buckets: tuple[float, ...]) -> None:
        self.name = name
        self.help_text = help_text
        self.label_names = label_names
        self.buckets = tuple(sorted(buckets))
        # key -> [bucket_counts..., sum, count]
        self._series: dict[tuple[str, ...], list[float]] = {}
        self._lock = threading.Lock()

    def observe(self, value: float, **labels: object) -> None:
        v = float(value)
        key = tuple(str(labels.get(k, "")) for k in self.label_names)
        with self._lock:
            slot = self._series.get(key)
            if slot is None:
                slot = [0.0] * (len(self.buckets) + 2)
                self._series[key] = slot
            for idx, bound in enumerate(self.buckets):
                if v <= bound:
                    slot[idx] += 1.0
            slot[-2] += v
            slot[-1] += 1.0

    def render(self) -> list[str]:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} histogram",
        ]
        with self._lock:
            items = sorted((k, list(v)) for k, v in self._series.items())
        for key, slot in items:
            total_sum = slot[-2]
            total_cnt = int(slot[-1])
            for idx, bound in enumerate(self.buckets):
                lbl = _format_labels(self.label_names, key, (("le", _format_num(bound)),))
                lines.append(f"{self.name}_bucket{lbl} {int(slot[idx])}")
            inf_lbl = _format_labels(self.label_names, key, (("le", "+Inf"),))
            lines.append(f"{self.name}_bucket{inf_lbl} {total_cnt}")
            base_lbl = _format_labels(self.label_names, key)
            lines.append(f"{self.name}_sum{base_lbl} {_format_num(total_sum)}")
            lines.append(f"{self.name}_count{base_lbl} {total_cnt}")
        return lines


class RiskRagMetrics:
    """Registro autocontenido de métricas operativas (RED) y de negocio/MLOps."""

    def __init__(self) -> None:
        self.build_info = _Gauge(
            "riskrag_build_info",
            "Build version and active LLM synthesis provider for RiskRAG.",
            ("version", "synth_provider"),
        )
        self.dependency_up = _Gauge(
            "riskrag_dependency_up",
            "1 if the backing store responded on the latest readiness probe, 0 otherwise.",
            ("store",),
        )
        self.http_requests_total = _Counter(
            "riskrag_http_requests_total",
            "Total HTTP requests served by RiskRAG webapp.",
            ("method", "path", "status"),
        )
        self.http_request_duration_seconds = _Histogram(
            "riskrag_http_request_duration_seconds",
            "HTTP request latency in seconds.",
            ("method", "path"),
            DEFAULT_HTTP_BUCKETS,
        )
        self.queries_total = _Counter(
            "riskrag_queries_total",
            "Total RAG queries processed by mode, inferred risk type, and answerability.",
            ("mode", "risk_type", "answerable", "cross_risk"),
        )
        self.query_latency_seconds = _Histogram(
            "riskrag_query_latency_seconds",
            "End-to-end RAG query processing time in seconds.",
            ("mode",),
            DEFAULT_QUERY_BUCKETS,
        )
        self.agent_confidence = _Histogram(
            "riskrag_agent_confidence",
            "Final evidence confidence score produced by RiskAgent.",
            ("answerable",),
            CONFIDENCE_BUCKETS,
        )
        self.agent_iterations = _Histogram(
            "riskrag_agent_iterations",
            "Number of ReAct retrieval tool hops per query.",
            ("decomposed",),
            ITERATION_BUCKETS,
        )
        self.fragments_returned = _Histogram(
            "riskrag_fragments_returned",
            "Number of grounded corpus fragments returned in the response.",
            ("mode",),
            FRAGMENT_BUCKETS,
        )

    def record_http(self, method: str, path: str, status: int, duration_seconds: float) -> None:
        self.http_requests_total.inc(1.0, method=method, path=path, status=status)
        self.http_request_duration_seconds.observe(max(0.0, duration_seconds), method=method, path=path)

    def record_query_run(self, *, mode: str, risk_type: str, answerable: bool,
                         cross_risk: bool, latency_seconds: float,
                         fragments_count: int, confidence: float | None = None,
                         iterations: int | None = None, decomposed: bool = False) -> None:
        norm_mode = mode or "local"
        norm_rt = risk_type or "unknown"
        ans_str = "true" if answerable else "false"
        cross_str = "true" if cross_risk else "false"
        self.queries_total.inc(
            1.0, mode=norm_mode, risk_type=norm_rt, answerable=ans_str, cross_risk=cross_str
        )
        self.query_latency_seconds.observe(max(0.0, latency_seconds), mode=norm_mode)
        self.fragments_returned.observe(float(max(0, fragments_count)), mode=norm_mode)
        if confidence is not None:
            self.agent_confidence.observe(float(confidence), answerable=ans_str)
        if iterations is not None:
            self.agent_iterations.observe(
                float(max(0, iterations)), decomposed="true" if decomposed else "false"
            )

    def render_prometheus(self) -> str:
        sections: list[str] = []
        for collector in (
            self.build_info,
            self.dependency_up,
            self.http_requests_total,
            self.http_request_duration_seconds,
            self.queries_total,
            self.query_latency_seconds,
            self.agent_confidence,
            self.agent_iterations,
            self.fragments_returned,
        ):
            sections.extend(collector.render())
        return "\n".join(sections) + "\n"


METRICS = RiskRagMetrics()


class PrometheusMetricsTracer:
    """Adaptador del puerto `Tracer` que alimenta `RiskRagMetrics` en cada consulta agéntica."""

    def __init__(self, metrics: RiskRagMetrics = METRICS) -> None:
        self._metrics = metrics

    def record(self, run: dict) -> None:
        try:
            latency_sec = float(run.get("total_latency_ms") or 0.0) / 1000.0
            conf = run.get("confidence")
            self._metrics.record_query_run(
                mode=str(run.get("mode") or "local"),
                risk_type=str(run.get("inferred_risk_type") or "unknown"),
                answerable=bool(run.get("answerable")),
                cross_risk=bool(run.get("cross_risk_allowed")),
                latency_seconds=latency_sec,
                fragments_count=int(run.get("fragments_returned") or 0),
                confidence=float(conf) if conf is not None else None,
                iterations=int(run.get("iterations") or 0),
                decomposed=bool(run.get("decomposed")),
            )
        except Exception:  # noqa: BLE001
            return None


def _default_qdrant_probe() -> bool:
    from domain.config import Settings
    from qdrant_client import QdrantClient

    s = Settings.load()
    QdrantClient(url=s.qdrant_url, timeout=3.0).get_collections()
    return True


def _default_neo4j_probe() -> bool:
    from domain.config import Settings
    from neo4j import GraphDatabase

    s = Settings.load()
    drv = GraphDatabase.driver(
        s.neo4j_uri,
        auth=(s.neo4j_user, s.neo4j_password.reveal()),
        connection_timeout=3.0,
    )
    try:
        drv.verify_connectivity()
        return True
    finally:
        drv.close()


def check_readiness(
    qdrant_probe: Callable[[], bool] | None = None,
    neo4j_probe: Callable[[], bool] | None = None,
    metrics: RiskRagMetrics = METRICS,
) -> tuple[int, dict]:
    """Ejecuta comprobaciones ligeras de conectividad hacia Qdrant y Neo4j.

    Devuelve `(200, payload)` si ambos stores responden, o `(503, payload)` si
    cualquiera falla (para que Kubernetes retire el pod del Service sin matarlo).
    """
    qp = qdrant_probe or _default_qdrant_probe
    np = neo4j_probe or _default_neo4j_probe

    checks: dict[str, str] = {}
    q_ok = False
    n_ok = False

    try:
        q_ok = bool(qp())
        checks["qdrant"] = "ok" if q_ok else "unreachable"
    except Exception:  # noqa: BLE001
        checks["qdrant"] = "unreachable"

    try:
        n_ok = bool(np())
        checks["neo4j"] = "ok" if n_ok else "unreachable"
    except Exception:  # noqa: BLE001
        checks["neo4j"] = "unreachable"

    metrics.dependency_up.set(1.0 if q_ok else 0.0, store="qdrant")
    metrics.dependency_up.set(1.0 if n_ok else 0.0, store="neo4j")

    ready = q_ok and n_ok
    return (
        200 if ready else 503,
        {"status": "ready" if ready else "not_ready", "checks": checks},
    )
