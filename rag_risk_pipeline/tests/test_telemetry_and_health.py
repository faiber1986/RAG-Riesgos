"""Pruebas de observabilidad, sondas Kubernetes y configuración Gemini (Feature 002).

Valida los contratos de `specs/002-gcp-mlops-deployment/contracts/`:
  - `GET /healthz` y `GET /health` (liveness: responde 200 sin tocar bases de datos).
  - `GET /readyz` (readiness: responde 200 cuando Qdrant y Neo4j están accesibles,
    y 503 cuando cualquiera falla).
  - `GET /metrics` (formato Prometheus `text/plain; version=0.0.4` con métricas RED
    y métricas MLOps de RiskAgent).
  - `StdoutJsonTracer` (conformidad con `agent-trace-log.schema.json` para Fluent Bit).
  - Enrutado por defecto de síntesis hacia `gemini` (`GEMINI_API_KEY`).
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import jsonschema
from fastapi.testclient import TestClient

_PKG = Path(__file__).resolve().parent.parent
_REPO_ROOT = _PKG.parent
sys.path.insert(0, str(_PKG))

from agent.factory import build_agent
from agent.trace import CompositeTracer, StdoutJsonTracer, build_record
from domain.config import DEFAULT_SYNTH_PROVIDER, Settings
from pipeline.classify import ZeroShotRiskClassifier
from retrieval.global_ import GlobalRetriever
from retrieval.local import LocalRetriever
from retrieval.router import QueryRouter
from test_retrieval import CORPUS, FakeVectorStore, _fake_embed
from webapp.query import app, set_components, set_readiness_probes
from webapp.telemetry import METRICS, PrometheusMetricsTracer, RiskRagMetrics, check_readiness


class _NoGraph:
    def cross_risk_edges(self, a, b):
        return []

    def entity_path(self, a, b, max_hops=4):
        return []

    def communities_by_risk_type(self, rt, level=0):
        return []


def _wire_fake_webapp(tracer=None):
    router = QueryRouter(ZeroShotRiskClassifier(_fake_embed))
    local = LocalRetriever(FakeVectorStore(CORPUS))
    glob = GlobalRetriever(_NoGraph())
    agent = build_agent(
        router,
        local,
        None,
        glob,
        None,
        use_llm_policy=False,
        tracer=tracer or PrometheusMetricsTracer(METRICS),
    )
    set_components(router, local, None, glob, None, agent=agent)


def test_gemini_es_proveedor_de_sintesis_por_defecto(monkeypatch, tmp_path):
    assert DEFAULT_SYNTH_PROVIDER == "gemini"
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    monkeypatch.delenv("LLM_SYNTH_PROVIDER", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key-for-test")
    monkeypatch.setenv("LLM_SYNTH_MODEL", "gemini-2.5-flash")

    s = Settings.load(env_path=empty_env)
    synth = s.for_synthesis()
    assert synth.provider.name == "gemini"
    assert synth.model_for_synthesis() == "gemini-2.5-flash"
    assert "fake-gemini-key" not in repr(synth)


def test_healthz_y_health_responden_200_con_version(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "sha-test123")
    monkeypatch.setenv("LLM_SYNTH_PROVIDER", "gemini")
    client = TestClient(app)

    for endpoint in ("/healthz", "/health"):
        r = client.get(endpoint)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["service"] == "riskrag-webapp"
        assert body["version"] == "sha-test123"
        assert body["synth_provider"] == "gemini"


def test_readyz_distingue_dependencias_sanas_y_caidas():
    client = TestClient(app)
    try:
        set_readiness_probes(qdrant_probe=lambda: True, neo4j_probe=lambda: True)
        ok_resp = client.get("/readyz")
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {
            "status": "ready",
            "checks": {"qdrant": "ok", "neo4j": "ok"},
        }

        def _boom():
            raise ConnectionError("neo4j starting up")

        set_readiness_probes(qdrant_probe=lambda: True, neo4j_probe=_boom)
        bad_resp = client.get("/readyz")
        assert bad_resp.status_code == 503
        assert bad_resp.json() == {
            "status": "not_ready",
            "checks": {"qdrant": "ok", "neo4j": "unreachable"},
        }
    finally:
        set_readiness_probes(None, None)


def test_metrics_expone_formato_prometheus_y_metricas_mlops():
    _wire_fake_webapp()
    client = TestClient(app)

    q_resp = client.post("/api/query", json={"query": "credit LGD definición", "cross_risk": False})
    assert q_resp.status_code == 200
    assert q_resp.json()["answerable"] is True

    m_resp = client.get("/metrics")
    assert m_resp.status_code == 200
    assert "text/plain; version=0.0.4" in m_resp.headers["content-type"]
    text = m_resp.text
    assert "# TYPE riskrag_http_requests_total counter" in text
    assert 'riskrag_http_requests_total{method="POST",path="/api/query",status="200"}' in text
    assert "# TYPE riskrag_queries_total counter" in text
    assert 'riskrag_queries_total{mode="local",risk_type="credit",answerable="true",cross_risk="false"}' in text
    assert "# TYPE riskrag_agent_confidence histogram" in text
    assert "# TYPE riskrag_agent_iterations histogram" in text


def test_stdout_json_tracer_cumple_esquema_de_fluent_bit():
    schema_path = (
        _REPO_ROOT
        / "specs"
        / "002-gcp-mlops-deployment"
        / "contracts"
        / "agent-trace-log.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    buf = io.StringIO()
    isolated_metrics = RiskRagMetrics()
    tracer = CompositeTracer([
        StdoutJsonTracer(stream=buf, version="sha-abc999"),
        PrometheusMetricsTracer(isolated_metrics),
    ])
    record = build_record(
        run_id="0123456789ab",
        question="¿Qué es LGD?",
        cross_risk=False,
        response={
            "answerable": True,
            "mode": "local",
            "modes_used": ["local"],
            "inferred_risk_type": "credit",
            "answer": "Loss Given Default...",
            "fragments": [{"document_title": "merton.pdf", "pages": "págs. 5–6", "text": "x"}],
            "agent": {
                "decomposed": False,
                "sub_questions": [],
                "iterations": 1,
                "confidence": 0.82,
                "exhausted": False,
                "steps": [{"step": 1, "tool": "local_search", "args": {"risk_type": "credit"}}],
            },
        },
        started=0.0,
    )
    tracer.record(record)

    lines = buf.getvalue().strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    jsonschema.validate(instance=parsed, schema=schema)
    assert parsed["event"] == "riskrag_agent_trace"
    assert parsed["severity"] == "INFO"
    assert parsed["version"] == "sha-abc999"

    prom_out = isolated_metrics.render_prometheus()
    assert 'riskrag_queries_total{mode="local",risk_type="credit",answerable="true",cross_risk="false"} 1' in prom_out


def test_check_readiness_aislado():
    m = RiskRagMetrics()
    code, body = check_readiness(lambda: True, lambda: False, metrics=m)
    assert code == 503
    assert body["checks"]["neo4j"] == "unreachable"
    assert 'riskrag_dependency_up{store="qdrant"} 1' in m.render_prometheus()
    assert 'riskrag_dependency_up{store="neo4j"} 0' in m.render_prometheus()
