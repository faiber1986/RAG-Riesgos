"""Tests de la página de consulta (T027) — función pura answer_query, sin servidor."""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))

from domain.ontology import RISK_TYPES
from pipeline.classify import ZeroShotRiskClassifier
from retrieval.local import LocalRetriever
from retrieval.router import QueryRouter
from webapp.query import answer_query

from test_retrieval import CORPUS, FakeVectorStore, _fake_embed  # reutiliza dobles


def _router():
    return QueryRouter(ZeroShotRiskClassifier(_fake_embed))


def test_respuesta_muestra_procedencia_legible():
    router = _router()
    retr = LocalRetriever(FakeVectorStore(CORPUS))
    d = answer_query("credit LGD definición", cross_risk=False, router=router, retriever=retr)
    assert d["answerable"] and d["mode"] == "local"
    frag = d["fragments"][0]
    assert frag["document_title"] == "merton.pdf"
    assert frag["pages"] == "págs. 5–6"          # rango legible, no chunk_id
    assert "credit" in frag["risk_types"]


def test_ausencia_declarada_con_honestidad():
    router = _router()
    retr = LocalRetriever(FakeVectorStore(CORPUS))
    d = answer_query("marco regulatorio legal xyz", cross_risk=False, router=router, retriever=retr)
    assert d["answerable"] is False
    assert d["message"] == "No encontré esto en el corpus."


def test_pregunta_vacia():
    d = answer_query("   ", cross_risk=False, router=_router(), retriever=LocalRetriever(FakeVectorStore(CORPUS)))
    assert d["answerable"] is False and "pregunta" in d["message"].lower()


def test_detecta_idioma_de_la_pregunta():
    from adapters.llm.synthesizer import detect_lang
    assert detect_lang("how does market risk amplify liquidity risk?") == "en"
    assert detect_lang("what is Value at Risk and how is it computed?") == "en"
    assert detect_lang("cómo el mercado amplifica la liquidez?") == "es"
    assert detect_lang("como se calcula el VaR en el corpus?") == "es"


class _FakeSynth:
    def __init__(self): self.calls = []
    def synthesize(self, query, fragments, mechanisms=None):
        self.calls.append((query, len(fragments)))
        return f"Respuesta fundada en {len(fragments)} fragmentos."


def test_respuesta_sintetizada_se_agrega_con_synthesizer():
    synth = _FakeSynth()
    d = answer_query("credit LGD", cross_risk=False, router=_router(),
                     retriever=LocalRetriever(FakeVectorStore(CORPUS)), synthesizer=synth)
    assert d["answerable"] and "answer" in d and "fragmentos" in d["answer"]
    assert synth.calls and synth.calls[0][1] == len(d["fragments"])   # se le pasan los fragmentos


def test_sin_fragmentos_no_hay_respuesta_sintetizada():
    # Honestidad: sin fragmentos no se genera respuesta (no se llama al synthesizer).
    synth = _FakeSynth()
    d = answer_query("marco regulatorio legal xyz", cross_risk=False, router=_router(),
                     retriever=LocalRetriever(FakeVectorStore(CORPUS)), synthesizer=synth)
    assert d["answerable"] is False and "answer" not in d and synth.calls == []


def test_sugerencia_de_cruce_sin_soltar_aislamiento():
    router = _router()
    retr = LocalRetriever(FakeVectorStore(CORPUS))
    d = answer_query("cómo el mercado amplifica la liquidez", cross_risk=False,
                     router=router, retriever=retr)
    # Sin el flag, sigue en local (aislado); la app solo lo SUGIERE.
    assert d["suggests_cross"] is True and d["mode"] == "local"


# --- Camino agéntico: mismo contrato, más información --------------------
def _agent(synth=None):
    from agent.factory import build_agent
    from retrieval.global_ import GlobalRetriever

    class _NoGraph:
        def cross_risk_edges(self, a, b): return []
        def entity_path(self, a, b, max_hops=4): return []
        def communities_by_risk_type(self, rt, level=0): return []

    gs = _NoGraph()
    return build_agent(_router(), LocalRetriever(FakeVectorStore(CORPUS)),
                       None, GlobalRetriever(gs), synth, use_llm_policy=False)


def test_el_camino_agentico_conserva_el_contrato_de_la_ui():
    from webapp.query import answer_query_agentic

    d = answer_query_agentic("credit LGD definición", False, _agent())
    assert d["answerable"] and d["mode"] == "local"
    frag = d["fragments"][0]
    assert frag["document_title"] == "merton.pdf" and frag["pages"] == "págs. 5–6"
    # Lo único nuevo es el bloque `agent`; nada de lo anterior cambia de forma.
    assert d["agent"]["iterations"] >= 1 and d["agent"]["steps"]


def test_el_camino_agentico_tambien_declara_la_ausencia():
    from webapp.query import answer_query_agentic

    d = answer_query_agentic("marco regulatorio legal xyz", False, _agent())
    assert d["answerable"] is False and d["message"] == "No encontré esto en el corpus."


def test_el_camino_agentico_sintetiza_con_los_fragmentos_recuperados():
    from webapp.query import answer_query_agentic

    synth = _FakeSynth()
    d = answer_query_agentic("credit LGD", False, _agent(synth))
    assert "answer" in d and synth.calls
    assert synth.calls[0][1] == len(d["fragments"])      # RF-06: solo lo recuperado
