"""Tests de adaptadores y etapas con dobles (T014-T018, T021-T022).

Sin docker ni API: la caché SQLite es real (stdlib); el resto se prueba con
funciones puras (construcción de Cypher/requests/filtros) y dobles (fake store,
fake embedder). Las verificaciones contra infra viva (U1/U2) van aparte.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))

from adapters.anthropic.extractor import build_batch_request, build_params, build_system_blocks
from adapters.cache.sqlite import SqliteCache
from adapters.neo4j.upsert import (
    edge_merge_cypher,
    endpoint_keys_for,
    entity_merge_cypher,
    risk_type_merge_cypher,
    seed_edge_cypher,
    uniqueness_constraints,
)
from adapters.qdrant.store import to_qdrant_filter
from domain.contracts import Edge, Entity
from domain.ontology import RISK_TYPES, ontology_vocabulary
from domain.risk_filter import RiskFilter
from pipeline import classify as classify_mod
from pipeline import seed as seed_mod


# --- Caché (real) --------------------------------------------------------
def test_cache_roundtrip_y_persistencia(tmp_path):
    db = tmp_path / "c.db"
    c = SqliteCache(db)
    assert c.get("k") is None
    c.put("k", {"entities": [], "edges": [1]})
    assert c.get("k") == {"entities": [], "edges": [1]}
    assert "k" in c and len(c) == 1
    c.close()
    # Persistió a disco: una nueva conexión lo encuentra (reanudación).
    c2 = SqliteCache(db)
    assert c2.get("k")["edges"] == [1]
    c2.close()


# --- Neo4j: construcción de Cypher (pura) -------------------------------
def test_entity_merge_es_merge_no_create():
    e = Entity(type="Concept", canonical_name="Value at Risk",
               risk_types=("market",), primary_risk_type="market",
               aliases=("VaR",))
    q, p = entity_merge_cypher(e)
    assert q.startswith("MERGE (n:Concept {canonical_name: $canonical_name})")
    assert "CREATE" not in q
    assert p["canonical_name"] == "Value at Risk"
    assert p["props"]["risk_types"] == ["market"]


def test_formula_merge_por_latex():
    e = Entity(type="Formula", canonical_name="Black-Scholes",
               risk_types=("market",), canonical_latex="C=S N(d1)-K e^{-rt} N(d2)",
               canonicalization="symbolic")
    q, p = entity_merge_cypher(e)
    assert "MERGE (n:Formula {canonical_latex: $canonical_latex})" in q
    assert p["canonical_latex"].startswith("C=S")


def test_label_injection_es_rechazada():
    bad = Entity(type="Concept; DROP", canonical_name="x", risk_types=("market",))
    with pytest.raises(ValueError):
        entity_merge_cypher(bad)


def test_edge_lleva_procedencia_en_la_clave():
    ed = Edge(type="MEASURES", source="VaR", target="market",
              chunk_id="abc", doc_id="d1", confidence=0.9)
    q, p = edge_merge_cypher(ed)
    assert "MERGE (s)-[r:MEASURES {chunk_id: $__chunk_id}]->(t)" in q
    assert p["__chunk_id"] == "abc" and p["__props"]["doc_id"] == "d1"


def test_seed_edge_empareja_riskptype_por_name():
    ed = Edge(type="AMPLIFIES", source="market", target="liquidity",
              chunk_id="seed::x", doc_id="seed", mechanism="margin_spiral",
              source_ref="B&P 2009", seeded=True)
    q, p = seed_edge_cypher(ed)
    assert "MATCH (s:RiskType {name: $__source}), (t:RiskType {name: $__target})" in q
    assert p["__doc_id"] == "seed" and p["__mechanism"] == "margin_spiral"


def test_endpoints_por_tipo_de_arista():
    # MEASURES apunta a RiskType (name), no canonical_name (hallazgo corregido).
    assert endpoint_keys_for("MEASURES") == ("canonical_name", "name")
    assert endpoint_keys_for("DEFINED_IN") == ("canonical_name", "chunk_id")
    assert endpoint_keys_for("COMPUTES") == ("canonical_latex", "canonical_name")
    with pytest.raises(ValueError):
        endpoint_keys_for("INVENTADA")


def test_measures_empareja_risktype_por_name():
    ed = Edge(type="MEASURES", source="Value at Risk", target="market",
              chunk_id="c1", doc_id="d1", confidence=0.8)
    sk, tk = endpoint_keys_for(ed.type)
    q, _ = edge_merge_cypher(ed, source_key=sk, target_key=tk)
    assert "{canonical_name: $__source}" in q and "{name: $__target}" in q


def test_formula_sin_latex_es_rechazada():
    bad = Entity(type="Formula", canonical_name="X", risk_types=("market",),
                 canonical_latex=None)
    with pytest.raises(ValueError):
        entity_merge_cypher(bad)


def test_constraints_cubren_todas_las_claves():
    stmts = uniqueness_constraints()
    assert any("RiskType" in s for s in stmts)
    assert any("Formula" in s and "canonical_latex" in s for s in stmts)


# --- Qdrant: traducción de filtro (pura) --------------------------------
def test_riskfilter_a_matchany():
    f = to_qdrant_filter(RiskFilter.isolated("credit", "counterparty").qdrant_spec())
    cond = f.must[0]
    assert cond.key == "risk_types"
    assert set(cond.match.any) == {"credit", "counterparty"}


def test_crossing_no_produce_filtro():
    assert to_qdrant_filter(RiskFilter.crossing().qdrant_spec()) is None


# --- Anthropic: construcción de request (pura) --------------------------
def test_params_sin_temperature_y_con_schema():
    sys_blocks = build_system_blocks(ontology_vocabulary())
    # schema con keywords NO soportados por output_config (minimum/maximum).
    schema = {"type": "object", "properties": {
        "c": {"type": "number", "minimum": 0.0, "maximum": 1.0}}}
    p = build_params("texto del chunk", "claude-haiku-4-5", schema, sys_blocks)
    assert "temperature" not in p and "top_p" not in p and "top_k" not in p
    assert p["output_config"]["format"]["type"] == "json_schema"
    # el schema se sanea: sin minimum/maximum (los rechaza la API), estructura intacta.
    sanitized = p["output_config"]["format"]["schema"]
    assert "minimum" not in sanitized["properties"]["c"]
    assert "maximum" not in sanitized["properties"]["c"]
    assert sanitized["properties"]["c"]["type"] == "number"
    # caching de 1h en el prefijo estable (AD-10)
    assert sys_blocks[0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}


def test_sonnet_desactiva_thinking():
    sb = build_system_blocks(ontology_vocabulary())
    assert build_params("x", "claude-sonnet-5", {}, sb)["thinking"] == {"type": "disabled"}
    assert "thinking" not in build_params("x", "claude-haiku-4-5", {}, sb)


def test_custom_id_es_validado():
    with pytest.raises(ValueError):
        build_batch_request("x" * 65, {})
    assert build_batch_request("chunk-uuid_1", {"model": "m"})["custom_id"] == "chunk-uuid_1"


# --- classify: zero-shot con embedder falso -----------------------------
_TYPES = sorted(RISK_TYPES)
_KW = {
    "market": ["market", "mercado"],
    "credit": ["credit", "crédito", "credito"],
    "liquidity": ["liquidity", "liquidez"],
    "operational": ["operational", "operativo"],
    "alm": ["asset and liability", "alm"],
    "counterparty": ["counterparty", "contraparte"],
    "legal": ["legal"],
    "generic_rm": ["enterprise", "general", "genérico", "generic"],
}


def _fake_embed(texts):
    out = []
    for t in texts:
        low = t.lower()
        v = [1.0 if any(k in low for k in _KW[ty]) else 0.0 for ty in _TYPES]
        out.append(v)
    return out


def test_classify_asigna_por_contenido():
    clf = classify_mod.ZeroShotRiskClassifier(_fake_embed)
    rts, primary = clf.classify_text("Value at Risk measures market risk and volatility")
    # El embedder de juguete es one-hot: los prototipos de liquidity nombran
    # "market", así que puede haber fuga multi-etiqueta. Lo verificable es el
    # mecanismo: el tipo dominante es market y está en el conjunto (FR-22).
    assert primary == "market" and "market" in rts


def test_classify_residual_generic_rm():
    clf = classify_mod.ZeroShotRiskClassifier(_fake_embed)
    rts, primary = clf.classify_text("the quick brown fox jumps")
    assert rts == ["generic_rm"] and primary == "generic_rm"


def test_classify_no_devuelve_los_8_tipos():
    # Regresión: con un embedder que se parece a TODO por igual, la selección
    # relativa + tope no debe etiquetar el chunk con los 8 tipos (el bug que
    # producía el umbral absoluto sobre bge-m3 en datos reales, CHK006).
    def _todo_igual(texts):
        return [[1.0] * len(_TYPES) for _ in texts]     # equidistante de todo
    clf = classify_mod.ZeroShotRiskClassifier(_todo_igual, margin=0.02)
    rts, _ = clf.classify_text("cualquier texto")
    assert 1 <= len(rts) <= 3, f"esperaba <=3 tipos, dio {len(rts)}"


def test_classify_chunk_valida_contra_schema():
    schema = json.loads((_PKG / "schema" / "chunk_metadata.schema.json").read_text(encoding="utf-8"))
    import jsonschema

    payload = {
        "chunk_id": "00000000-0000-0000-0000-000000000000",
        "doc_id": "docid123", "source_file": "x.pdf", "source_type": "textbook",
        "math_intensity": "low", "text": "probability of default in credit risk",
        "token_count": 7, "page_start": 3, "page_end": 3, "section_path": [],
        "latex_density": 0.0, "validation": {"status": "not_validated",
                                             "text_similarity": 0.0, "math_status": "n_a"},
    }
    clf = classify_mod.ZeroShotRiskClassifier(_fake_embed)
    enriched = clf.classify_chunk(payload)
    assert enriched["primary_risk_type"] == "credit"
    assert enriched["primary_risk_type"] in enriched["risk_types"]
    jsonschema.validate(enriched, schema)   # cumple el contrato migrado (FR-22)


def test_distribution_suma_uno():
    clf = classify_mod.ZeroShotRiskClassifier(_fake_embed)
    classified = [clf.classify_chunk({"text": t}) for t in
                  ["market risk", "credit default", "the fox"]]
    d = classify_mod.distribution(classified)
    assert abs(sum(d.values()) - 1.0) < 1e-9


# --- seed: procedencia sentinela + orquestación -------------------------
def test_seed_edges_tienen_procedencia_sentinela():
    edges = seed_mod.build_seed_edges()
    assert len(edges) == 6
    for e in edges:
        assert e.doc_id == "seed" and e.chunk_id.startswith("seed::") and e.seeded
    # bidireccional market<->liquidity presente
    dirs = {(e.source, e.target) for e in edges}
    assert ("market", "liquidity") in dirs and ("liquidity", "market") in dirs


def test_seed_chunk_id_es_determinista():
    a = {(e.source, e.target, e.mechanism): e.chunk_id for e in seed_mod.build_seed_edges()}
    b = {(e.source, e.target, e.mechanism): e.chunk_id for e in seed_mod.build_seed_edges()}
    assert a == b


def test_seed_graph_orquesta_por_el_puerto():
    captured = {}

    class FakeStore:
        def seed_taxonomy(self, names, edges):
            captured["names"] = names
            captured["edges"] = edges

    summary = seed_mod.seed_graph(FakeStore())
    assert summary == {"risk_types": 8, "cross_edges": 6}
    assert len(captured["names"]) == 8 and len(captured["edges"]) == 6
