"""Tests de la consulta cruzada bidireccional (T031, T033) con dobles.

Cubre los tres escenarios de aceptación de US2: arista directa bidireccional
(AC1), camino transitivo cuando no hay arista (AC2), y ausencia honesta (AC3).
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))

from domain.ontology import RISK_TYPES
from pipeline.classify import ZeroShotRiskClassifier
from retrieval.cross_risk import CrossRiskRetriever
from retrieval.router import QueryRouter

from test_retrieval import FakeVectorStore, _fake_embed


class FakeGraphStore:
    def __init__(self, edges_map=None, paths_map=None):
        self._edges = edges_map or {}
        self._paths = paths_map or {}

    def cross_risk_edges(self, a, b):
        return self._edges.get(frozenset({a, b}), [])

    def entity_path(self, a, b):
        return self._paths.get(frozenset({a, b}), [])


# Corpus con chunks de mercado y liquidez (ambos lados de la relación).
CROSS_CORPUS = [
    {"id": "m1", "score": 0.9, "payload": {"risk_types": ["market"], "text": "margin calls...",
                                           "source_file": "jorion.pdf", "page_start": 12, "page_end": 12}},
    {"id": "l1", "score": 0.85, "payload": {"risk_types": ["liquidity"], "text": "funding spiral...",
                                            "source_file": "matz.pdf", "page_start": 30, "page_end": 31}},
    {"id": "c1", "score": 0.8, "payload": {"risk_types": ["credit"], "text": "default...",
                                           "source_file": "merton.pdf", "page_start": 5, "page_end": 5}},
]

MARKET_LIQ_EDGES = {
    frozenset({"market", "liquidity"}): [
        {"source": "market", "type": "AMPLIFIES", "target": "liquidity",
         "mechanism": "margin_spiral", "source_ref": "B&P 2009"},
        {"source": "liquidity", "type": "AMPLIFIES", "target": "market",
         "mechanism": "fire_sale", "source_ref": "B&P 2009"},
    ]
}


def test_ac1_arista_directa_bidireccional_ambos_lados():
    gs = FakeGraphStore(MARKET_LIQ_EDGES)
    r = CrossRiskRetriever(FakeVectorStore(CROSS_CORPUS), gs)
    res = r.retrieve("cómo el mercado amplifica la liquidez", "market", "liquidity")
    assert res.answerable and res.mode_used == "cross_risk"
    # fragmentos de AMBOS lados
    tipos = {rt for f in res.fragments for rt in f.risk_types}
    assert "market" in tipos and "liquidity" in tipos and "credit" not in tipos
    # mecanismos nombrados, en ambos sentidos
    mechs = {e.mechanism for e in res.edges_traversed}
    assert mechs == {"margin_spiral", "fire_sale"}
    dirs = {(e.source, e.target) for e in res.edges_traversed}
    assert ("market", "liquidity") in dirs and ("liquidity", "market") in dirs


def test_ac2_camino_transitivo_sin_arista_directa():
    gs = FakeGraphStore(edges_map={}, paths_map={
        frozenset({"credit", "market"}): ["Credit Spread", "Interest Rate", "Volatility"]})
    r = CrossRiskRetriever(FakeVectorStore(CROSS_CORPUS), gs)
    res = r.retrieve("relación entre crédito y mercado", "credit", "market")
    assert res.answerable and res.mode_used == "cross_risk"


def test_ac3_ausencia_declarada_no_fabricada():
    gs = FakeGraphStore(edges_map={}, paths_map={})    # ni arista ni camino
    r = CrossRiskRetriever(FakeVectorStore(CROSS_CORPUS), gs)
    res = r.retrieve("relación entre legal y liquidez", "legal", "liquidity")
    assert res.answerable is False and res.fragments == ()


# --- router en modo cruzado -------------------------------------------
def test_router_cross_infiere_dos_tipos():
    router = QueryRouter(ZeroShotRiskClassifier(_fake_embed))
    d = router.route("cómo el mercado amplifica la liquidez", cross_risk=True)
    assert d.mode == "cross_risk" and d.risk_filter.active is False
    assert d.cross_types is not None and len(d.cross_types) == 2
    assert "market" in d.cross_types and "liquidity" in d.cross_types


# --- elección del PAR en modo cruzado ------------------------------------
#
# Medido sobre las 6 cruzadas del Conjunto de Oro con bge-m3 real: la regla
# `top-2` acertaba 2 de 6. El tipo correcto estaba en #3 a 0,0014, 0,0091 y
# 0,060 del intruso (`legal` y `alm` quedan cerca de cualquier texto bancario).
# Elegir un par, con ventaja para los pares que el proyecto sembró, da 6 de 6.

class _ClasificadorFalso:
    """Clasificador con similitudes fijas, para probar la REGLA, no el modelo."""

    def __init__(self, scores):
        self._scores = scores

    def type_scores(self, text):
        return dict(self._scores)

    def top_types(self, text, k=2):
        return sorted(self._scores, key=lambda t: -self._scores[t])[:k]


_PARES = (frozenset({"market", "liquidity"}), frozenset({"credit", "counterparty"}),
          frozenset({"operational", "legal"}))


def test_el_par_sembrado_gana_un_empate_tecnico():
    """X01 real: liquidity=0,533 alm=0,499 market=0,497. El intruso ganaba por
    0,0014 y se llevaba la pregunta a un par que no existe en el grafo."""
    clf = _ClasificadorFalso({"liquidity": 0.533, "alm": 0.499, "market": 0.497,
                              "credit": 0.444, "operational": 0.407,
                              "generic_rm": 0.406, "legal": 0.399,
                              "counterparty": 0.393})
    router = QueryRouter(clf, cross_pairs=_PARES)
    assert set(router.cross_pair("x")) == {"market", "liquidity"}


def test_un_cruce_no_sembrado_gana_si_saca_ventaja_clara():
    """El prior no es un veto: una pregunta sobre un cruce que nadie sembró
    sigue llegando a su par, o el router respondería otra cosa."""
    clf = _ClasificadorFalso({"operational": 0.70, "liquidity": 0.68, "market": 0.30,
                              "credit": 0.20, "counterparty": 0.20, "legal": 0.20,
                              "alm": 0.20, "generic_rm": 0.20})
    router = QueryRouter(clf, cross_pairs=_PARES)
    assert set(router.cross_pair("x")) == {"operational", "liquidity"}


def test_el_par_sale_ordenado_por_similitud():
    clf = _ClasificadorFalso({"liquidity": 0.60, "market": 0.50, "credit": 0.10,
                              "counterparty": 0.10, "operational": 0.10,
                              "legal": 0.10, "alm": 0.10, "generic_rm": 0.10})
    assert QueryRouter(clf, cross_pairs=_PARES).cross_pair("x") == ("liquidity", "market")


def test_un_clasificador_sin_similitudes_sigue_funcionando():
    """La mejora es opcional: quien solo implemente `top_types` no se rompe."""

    class _SoloTop:
        def top_types(self, text, k=2):
            return ["credit", "legal"][:k]

    assert QueryRouter(_SoloTop(), cross_pairs=_PARES).cross_pair("x") == ("credit", "legal")
