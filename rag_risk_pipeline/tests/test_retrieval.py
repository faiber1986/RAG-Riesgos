"""Tests de recuperación local y router (T024, T025, T028) con dobles.

El `FakeVectorStore` aplica el `RiskFilter` como lo haría Qdrant, para que la
aserción de aislamiento (principio I / FR-11) sea real, no cosmética.
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))

from domain.ontology import RISK_TYPES
from domain.risk_filter import RiskFilter
from pipeline.classify import ZeroShotRiskClassifier
from retrieval.local import LocalRetriever
from retrieval.router import QueryRouter
from retrieval.vector_baseline import VectorOnlyRetriever


class FakeVectorStore:
    """Doble de Qdrant: filtra por el RiskFilter y ordena por score."""

    def __init__(self, corpus):
        self._corpus = corpus

    def search(self, query, top_k, risk_filter):
        out = []
        for c in self._corpus:
            rts = tuple(c["payload"]["risk_types"])
            if risk_filter.active and not risk_filter.admits(rts):
                continue
            out.append(c)
        return sorted(out, key=lambda h: -h["score"])[:top_k]


CORPUS = [
    {"id": "1", "score": 0.90, "payload": {"risk_types": ["market"], "text": "VaR...",
                                           "source_file": "jorion.pdf", "page_start": 3, "page_end": 3}},
    {"id": "2", "score": 0.80, "payload": {"risk_types": ["credit"], "text": "LGD...",
                                           "source_file": "merton.pdf", "page_start": 5, "page_end": 6}},
    {"id": "3", "score": 0.10, "payload": {"risk_types": ["credit"], "text": "ruido",
                                           "source_file": "merton.pdf", "page_start": 9, "page_end": 9}},
]

# --- embedder falso bilingüe para el clasificador del router ---
_TYPES = sorted(RISK_TYPES)
_KW = {"market": ["market", "mercado"], "credit": ["credit", "credito", "crédito"],
       "liquidity": ["liquidity", "liquidez"], "operational": ["operational", "operativo"],
       "alm": ["asset and liability", "alm"], "counterparty": ["counterparty", "contraparte"],
       "legal": ["legal"], "generic_rm": ["enterprise", "general", "generic"]}


def _fake_embed(texts):
    return [[1.0 if any(k in t.lower() for k in _KW[ty]) else 0.0 for ty in _TYPES] for t in texts]


def test_local_devuelve_fragmentos_con_procedencia():
    r = LocalRetriever(FakeVectorStore(CORPUS)).retrieve("credit LGD", RiskFilter.isolated("credit"))
    assert r.answerable and r.mode_used == "local"
    f = r.fragments[0]
    assert f.document_title == "merton.pdf" and f.page_start == 5 and f.page_end == 6
    assert f.text and "credit" in f.risk_types


def test_aislamiento_no_devuelve_otro_tipo():
    # T028: consulta aislada a 'credit' no devuelve NI UN fragmento de 'market'.
    r = LocalRetriever(FakeVectorStore(CORPUS)).retrieve("algo", RiskFilter.isolated("credit"))
    tipos = {rt for f in r.fragments for rt in f.risk_types}
    assert tipos == {"credit"} and r.risk_types_touched == ("credit",)


def test_no_answerable_bajo_umbral():
    # Solo el chunk de score 0.10 pasa el filtro 'legal' -> ninguno; y aunque
    # pasara, cae bajo el umbral 0.30.
    r = LocalRetriever(FakeVectorStore(CORPUS), threshold=0.30)
    res = r.retrieve("algo", RiskFilter.isolated("legal"))
    assert res.answerable is False and res.fragments == ()


def test_umbral_descarta_ruido():
    r = LocalRetriever(FakeVectorStore([CORPUS[2]]), threshold=0.30)  # solo el ruido 0.10
    assert r.retrieve("x", RiskFilter.isolated("credit")).answerable is False


# --- router -------------------------------------------------------------
def _router():
    return QueryRouter(ZeroShotRiskClassifier(_fake_embed))


def test_router_por_defecto_local_y_aislado():
    d = _router().route("what is market VaR")
    assert d.mode == "local" and d.risk_filter.active
    assert d.inferred_risk_type == "market"


def test_router_cross_requiere_flag_explicito():
    # Pista léxica de cruce NO suelta el aislamiento por omisión (principio I).
    d = _router().route("cómo el mercado amplifica la liquidez")
    assert d.mode == "local" and d.risk_filter.active and d.suggests_cross is True
    # Solo con el flag explícito se renuncia al aislamiento.
    d2 = _router().route("cómo el mercado amplifica la liquidez", cross_risk=True)
    assert d2.mode == "cross_risk" and d2.risk_filter.active is False


# --- baseline vectorial (T040, AD-13, FR-20, SM-3) ----------------------
#
# Lo que estos tests protegen no es que el baseline funcione, sino que sea un
# rival JUSTO: si alguien lo ata (filtro en las cruzadas) o lo ayuda
# (reequilibrado, acceso al grafo), SM-3 deja de significar nada.

def test_baseline_local_respeta_el_filtro():
    r = VectorOnlyRetriever(FakeVectorStore(CORPUS))
    res = r.retrieve("algo", mode="local", risk_type="credit")
    tipos = {rt for f in res.fragments for rt in f.risk_types}
    assert res.answerable and tipos == {"credit"}


def test_baseline_cruzado_va_sin_filtro():
    """FR-20: en cruzadas el baseline debe poder ganar, así que ve todo el corpus."""
    r = VectorOnlyRetriever(FakeVectorStore(CORPUS))
    res = r.retrieve("mercado y crédito", mode="cross_risk", cross_risk=True)
    tipos = {rt for f in res.fragments for rt in f.risk_types}
    assert res.mode_used == "cross_risk"
    assert tipos == {"market", "credit"}, "el baseline cruzado no debe estar filtrado"


def test_baseline_no_reequilibra_los_lados():
    """Si la búsqueda densa solo trae un lado, se reporta así.

    Es el sesgo que SM-1/SM-3 miden; corregirlo a mano sería darle al baseline el
    conocimiento del par que precisamente no tiene.
    """
    un_lado = [c for c in CORPUS if c["payload"]["risk_types"] == ["market"]]
    res = VectorOnlyRetriever(FakeVectorStore(un_lado)).retrieve(
        "x", mode="cross_risk", cross_risk=True)
    assert res.risk_types_touched == ("market",)


def test_baseline_nunca_devuelve_aristas():
    """AD-13: sin grafo no hay mecanismos con nombre. Ese hueco es la medida."""
    r = VectorOnlyRetriever(FakeVectorStore(CORPUS))
    for kwargs in ({"mode": "local", "risk_type": "market"},
                   {"mode": "cross_risk", "cross_risk": True},
                   {"mode": "global", "risk_type": "market"}):
        assert r.retrieve("x", **kwargs).edges_traversed == ()


def test_baseline_se_rinde_bajo_el_mismo_umbral():
    """Mismo umbral que LocalRetriever: si no, las abstenciones no se comparan."""
    r = VectorOnlyRetriever(FakeVectorStore([CORPUS[2]]), threshold=0.30)  # ruido 0.10
    res = r.retrieve("x", mode="local", risk_type="credit")
    assert res.answerable is False and res.fragments == ()


def test_baseline_no_recibe_grafo():
    """No comparte estado con el GraphRAG: su constructor no admite graph_store."""
    import inspect

    params = inspect.signature(VectorOnlyRetriever.__init__).parameters
    assert "graph_store" not in params
    fuente = (_PKG / "retrieval" / "vector_baseline.py").read_text(encoding="utf-8")
    assert "graph_store" not in fuente.split('"""', 2)[2], "el baseline no puede tocar el grafo"
