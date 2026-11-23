"""Tests de comunidades y búsqueda global (T030, T032) con dobles."""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

from domain.risk_filter import RiskFilter
import communities as comm
from retrieval.global_ import GlobalRetriever


def test_dominant_risk_type_es_mayoria():
    members = [{"name": "VaR", "risk_types": ["market"]},
               {"name": "ES", "risk_types": ["market", "credit"]},
               {"name": "PD", "risk_types": ["credit"]}]
    assert comm.dominant_risk_type(members) == "market"   # market aparece 2, credit 2 -> empate; most_common determinista
    members2 = [{"name": "x", "risk_types": []}]
    assert comm.dominant_risk_type(members2) == "generic_rm"


def test_summarize_inyecta_el_resumidor():
    communities = {7: [{"name": "Merton Model", "risk_types": ["credit"]},
                       {"name": "Corporate Debt", "risk_types": ["credit"]}]}
    def fake_sum(names, dom): return f"Resumen de {len(names)} conceptos sobre {dom}"
    out = comm.summarize(communities, fake_sum)
    assert out[7]["dominant_risk_type"] == "credit" and out[7]["size"] == 2
    assert "2 conceptos" in out[7]["summary"]


class FakeGraphStore:
    def __init__(self, by_type): self._bt = by_type
    def communities_by_risk_type(self, rt, level=0): return self._bt.get(rt, [])


def test_global_devuelve_resumenes_por_tipo():
    gs = FakeGraphStore({"credit": [
        {"community_id": 17, "summary": "Modelo estructural de Merton y deuda corporativa.",
         "dominant_risk_type": "credit", "size": 8}]})
    r = GlobalRetriever(gs).retrieve("qué dice el corpus sobre crédito", RiskFilter.isolated("credit"))
    assert r.answerable and r.mode_used == "global"
    assert r.fragments[0].risk_types == ("credit",)
    assert "Merton" in r.fragments[0].text


def test_global_sin_comunidades_declara_ausencia():
    r = GlobalRetriever(FakeGraphStore({})).retrieve("x", RiskFilter.isolated("legal"))
    assert r.answerable is False


def test_global_exige_tipo():
    # Sin aislamiento (crossing) no hay tema definido -> no answerable.
    r = GlobalRetriever(FakeGraphStore({})).retrieve("x", RiskFilter.crossing())
    assert r.answerable is False
