"""Tests de la evaluación (T039) con dobles.

Lo que hay que proteger aquí no es que el informe se imprima, sino que los
números signifiquen lo que dicen. Tres trampas concretas:

  - Un recall calculado por parecido de texto en vez de por `chunk_id` daría
    crédito por recuperar "algo sobre VaR" en lugar del pasaje pedido.
  - Un SM-6 que devuelva 0,0 cuando no hay ninguna arista haría pasar por
    "todas sembradas" lo que en realidad es "no se midió".
  - Un GraphRAG al que se le pase el par de tipos del propio Conjunto de Oro
    ganaría el SM-3 sin demostrar nada: el router es parte del sistema.

La corrida real necesita Qdrant y Neo4j vivos; aquí todo va con dobles, así que
estos tests corren en CI sin infraestructura y sin gastar un token.
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))

from domain.contracts import Fragment, RetrievalResult, TraversedEdge
from eval.run_eval import (
    SM8_GENERIC_RM_MAX,
    ask_baseline,
    ask_graphrag,
    both_sides,
    corpus_distribution,
    discovered_edge_ratio,
    evaluate_all,
    expected_chunks,
    load_golden,
    provenance_recall,
    route_once,
)
from pipeline.classify import ZeroShotRiskClassifier
from retrieval.cross_risk import CrossRiskRetriever
from retrieval.local import LocalRetriever
from retrieval.router import QueryRouter
from retrieval.vector_baseline import VectorOnlyRetriever

from test_cross_risk import MARKET_LIQ_EDGES, FakeGraphStore
from test_retrieval import _fake_embed


def _frag(chunk_id, risk_types=("market",)):
    return Fragment(document_title="d.pdf", page_start=1, page_end=1, text="t",
                    risk_types=tuple(risk_types), chunk_id=chunk_id)


# --- recall por identidad ------------------------------------------------

def test_recall_cuenta_chunks_no_parecidos():
    res = RetrievalResult(answerable=True, mode_used="local",
                          fragments=(_frag("a"), _frag("zzz")))
    assert provenance_recall(res, {"a", "b"}) == 0.5


def test_recall_es_none_sin_referencia():
    """Las no respondibles no tienen chunk esperado; un 0 las castigaría."""
    res = RetrievalResult(answerable=False, mode_used="local")
    assert provenance_recall(res, set()) is None


def test_el_chunk_id_se_toma_del_id_del_punto():
    """Regresión: en Qdrant el chunk_id es el id del punto, no una clave del
    payload. Buscarlo solo en el payload daba recall 0,000 en TODAS las
    preguntas — un cero que parecía un fallo de recuperación y era de lectura."""
    from retrieval.local import LocalRetriever as _LR

    hit = {"id": "abc-123", "score": 0.9,
           "payload": {"risk_types": ["market"], "text": "t", "source_file": "d.pdf",
                       "page_start": 1, "page_end": 1}}
    assert _LR._fragment(hit).chunk_id == "abc-123"


def test_fragmento_sin_chunk_id_no_puntua():
    """Un resumen de comunidad no es el chunk pedido, por muy relevante que sea."""
    res = RetrievalResult(answerable=True, mode_used="global",
                          fragments=(_frag(None),))
    assert provenance_recall(res, {"a"}) == 0.0


# --- SM-1 y SM-6 ---------------------------------------------------------

def test_ambos_lados_exige_los_dos_tipos():
    solo_uno = RetrievalResult(answerable=True, mode_used="cross_risk",
                               fragments=(_frag("a", ("market",)),))
    los_dos = RetrievalResult(answerable=True, mode_used="cross_risk",
                              fragments=(_frag("a", ("market",)),
                                         _frag("b", ("liquidity",))))
    assert both_sides(solo_uno, ["market", "liquidity"]) is False
    assert both_sides(los_dos, ["market", "liquidity"]) is True


def test_sm6_distingue_sin_aristas_de_todas_sembradas():
    sin = RetrievalResult(answerable=True, mode_used="cross_risk")
    assert discovered_edge_ratio([sin]) == (None, 0, 0)

    sembrada = TraversedEdge(type="AMPLIFIES", source="market", target="liquidity",
                             seeded=True)
    descubierta = TraversedEdge(type="INPUT_TO", source="VaR", target="Margin",
                                seeded=False)
    con = RetrievalResult(answerable=True, mode_used="cross_risk",
                          edges_traversed=(sembrada, descubierta))
    ratio, desc, total = discovered_edge_ratio([con])
    assert (ratio, desc, total) == (0.5, 1, 2)


# --- las dos columnas ----------------------------------------------------

CORPUS = [
    {"id": "m1", "score": 0.9, "payload": {"chunk_id": "m1", "risk_types": ["market"],
                                           "text": "margin", "source_file": "j.pdf",
                                           "page_start": 1, "page_end": 1,
                                           "primary_risk_type": "market"}},
    {"id": "l1", "score": 0.8, "payload": {"chunk_id": "l1", "risk_types": ["liquidity"],
                                           "text": "funding", "source_file": "m.pdf",
                                           "page_start": 2, "page_end": 2,
                                           "primary_risk_type": "liquidity"}},
]


class _FakeVS:
    """Doble de Qdrant que respeta el RiskFilter y propaga el payload entero."""

    def __init__(self, corpus=CORPUS):
        self._corpus = corpus

    def search(self, query, top_k, risk_filter):
        out = [c for c in self._corpus
               if not risk_filter.active
               or risk_filter.admits(tuple(c["payload"]["risk_types"]))]
        return sorted(out, key=lambda h: -h["score"])[:top_k]


def _componentes(gs=None):
    vs = _FakeVS()
    return (QueryRouter(ZeroShotRiskClassifier(_fake_embed)),
            LocalRetriever(vs), CrossRiskRetriever(vs, gs or FakeGraphStore(MARKET_LIQ_EDGES)),
            None)


def test_el_graphrag_usa_su_router_no_el_par_del_conjunto():
    """SM-3 solo vale si el sistema infiere el par por su cuenta."""
    q = {"id": "X", "mode": "cross", "question": "cómo el mercado amplifica la liquidez",
         "risk_pair": ["market", "liquidity"], "expected": []}
    res = ask_graphrag(_componentes(), q)
    assert res.answerable and set(res.risk_types_touched) == {"market", "liquidity"}

    # Con una pregunta que el router no sabe cruzar, el sistema falla — y debe
    # fallar: es información sobre el sistema, no ruido que haya que tapar.
    mudo = QueryRouter(ZeroShotRiskClassifier(lambda ts: [[0.0] * 8 for _ in ts]))
    comps = (mudo, *_componentes()[1:])
    assert ask_graphrag(comps, q).risk_types_touched != ()  # no revienta


def test_el_baseline_cruzado_no_lleva_filtro():
    q = {"id": "X", "mode": "cross", "question": "mercado y liquidez",
         "risk_pair": ["market", "liquidity"], "expected": []}
    res = ask_baseline(VectorOnlyRetriever(_FakeVS()), q)
    assert set(res.risk_types_touched) == {"market", "liquidity"}


def test_el_baseline_local_si_lleva_filtro():
    """AD-13: sin filtro en locales, el baseline acertaría el pasaje incluso
    cuando el router se equivoca, y la comparación mediría "filtrar o no" en
    vez de "grafo o no"."""
    q = {"id": "L", "mode": "local", "risk_type": "market",
         "question": "qué es el market VaR", "expected": []}
    router = QueryRouter(ZeroShotRiskClassifier(_fake_embed))
    decision = route_once(router, q)
    res = ask_baseline(VectorOnlyRetriever(_FakeVS()), q, decision)
    assert set(res.risk_types_touched) == {"market"}


def test_las_dos_columnas_comparten_la_misma_clasificacion():
    """Si cada sistema enrutase por su cuenta, un acierto del router en una
    columna y un fallo en la otra se contarían como mérito del grafo."""
    q = {"id": "L", "mode": "local", "risk_type": "market",
         "question": "qué es el market VaR", "expected": []}
    router = QueryRouter(ZeroShotRiskClassifier(_fake_embed))
    decision = route_once(router, q)
    g = ask_graphrag(_componentes(), q, decision)
    b = ask_baseline(VectorOnlyRetriever(_FakeVS()), q, decision)
    assert g.risk_types_touched == b.risk_types_touched == ("market",)


def test_evaluate_all_resume_las_dos_columnas():
    golden = {
        "questions": [
            {"id": "L1", "mode": "local", "risk_type": "market",
             "question": "qué es el market VaR", "ground_truth": "…",
             "expected": [{"doc": "d", "pages": [1, 1], "chunk_id": "m1"}]},
            {"id": "X1", "mode": "cross", "risk_pair": ["market", "liquidity"],
             "mechanism": "margin_spiral", "question": "cómo el mercado amplifica la liquidez",
             "ground_truth": "…",
             "expected": [{"doc": "d", "pages": [1, 1], "chunk_id": "m1",
                           "risk_side": "market"},
                          {"doc": "d", "pages": [2, 2], "chunk_id": "l1",
                           "risk_side": "liquidity"}]},
        ]
    }
    rep = evaluate_all(golden, _componentes(), VectorOnlyRetriever(_FakeVS()))
    r = rep["resumen"]
    assert r["n_preguntas"] == 2
    assert r["sm1_ambos_lados"] == 1.0
    assert r["recall_procedencia"]["graphrag"] == 1.0
    # Las aristas del par sembrado están ahí, y ninguna es descubierta: el
    # informe debe decir 0,0 y no fingir que se cumple SM-6.
    assert r["sm6_aristas_descubiertas"] == 0.0


def test_solo_filtra_por_id():
    golden = {"questions": [
        {"id": "L1", "mode": "local", "risk_type": "market", "question": "market VaR",
         "ground_truth": "…", "expected": []},
        {"id": "L2", "mode": "local", "risk_type": "market", "question": "market otra",
         "ground_truth": "…", "expected": []}]}
    rep = evaluate_all(golden, _componentes(), VectorOnlyRetriever(_FakeVS()), solo={"L2"})
    assert [f["id"] for f in rep["filas"]] == ["L2"]


# --- SM-8 y el propio Conjunto de Oro ------------------------------------

class _FakeQdrantClient:
    def __init__(self, payloads):
        self._payloads = payloads

    def scroll(self, collection_name, limit, offset, with_payload, with_vectors):
        class _P:
            def __init__(self, payload):
                self.payload = payload
        return [_P(p) for p in self._payloads], None


class _FakeStoreConScroll:
    def __init__(self, payloads):
        self._client = _FakeQdrantClient(payloads)
        self._collection = "riskrag"


def test_sm8_lee_el_reparto_del_corpus():
    payloads = ([{"primary_risk_type": "generic_rm"}] * 3
                + [{"primary_risk_type": "market"}] * 7)
    dist, n, origen = corpus_distribution(_FakeStoreConScroll(payloads))
    assert n == 10 and origen == "qdrant"
    assert dist["generic_rm"] == 0.3 and dist["generic_rm"] <= SM8_GENERIC_RM_MAX


# --- piso de evidencia calibrado (CHK006) --------------------------------

def test_el_piso_de_evidencia_separa_las_dos_bandas_medidas():
    """Barrido real sobre el Conjunto de Oro: las mejores similitudes de las dos
    preguntas fuera del corpus fueron 0,557 y 0,510; la peor de una respondible
    con procedencia recuperable, 0,570. El piso tiene que caer en medio."""
    from domain.confidence import EVIDENCE_FLOOR

    assert 0.557 < EVIDENCE_FLOOR <= 0.570, (
        "fuera de la ventana medida: por debajo contesta preguntas que no están "
        "en el corpus, por encima tumba preguntas legítimas")


def test_el_piso_de_admision_no_es_la_referencia_de_calidad():
    """Son dos números distintos y deben seguir siéndolo.

    Igualarlos comprimiría el tramo [ref, 1] con el que se reescala la confianza
    y el agente dejaría de alcanzar `CONFIDENCE_FLOOR` casi nunca — volvería a
    recuperar en bucle sin que ningún test lo delatara.
    """
    from domain.confidence import (CONFIDENCE_FLOOR, EVIDENCE_FLOOR,
                                   QUALITY_REFERENCE, score_evidence)
    from domain.contracts import Fragment

    assert QUALITY_REFERENCE < EVIDENCE_FLOOR

    frags = tuple(Fragment("d", 1, 1, "t", ("market",), score=s)
                  for s in (0.70, 0.68, 0.66, 0.64))
    assert score_evidence(frags) >= CONFIDENCE_FLOOR, (
        "evidencia buena por encima del piso debe bastar para parar")
    assert score_evidence(frags, threshold=EVIDENCE_FLOOR) < CONFIDENCE_FLOOR, (
        "esto es lo que pasaría si se unificaran: la misma evidencia dejaría de bastar")


def test_el_piso_vive_en_un_solo_sitio():
    """Estaba repetido en seis módulos; volver a escribirlo a mano es cómo se
    desincroniza una calibración."""
    from domain.confidence import EVIDENCE_FLOOR
    from retrieval.cross_risk import CrossRiskRetriever
    from retrieval.local import LocalRetriever
    from retrieval.vector_baseline import VectorOnlyRetriever

    import inspect

    for cls in (LocalRetriever, CrossRiskRetriever, VectorOnlyRetriever):
        defecto = inspect.signature(cls.__init__).parameters["threshold"].default
        assert defecto == EVIDENCE_FLOOR, f"{cls.__name__} no usa el piso del dominio"


def test_el_conjunto_de_oro_se_carga_y_tiene_referencias():
    golden = load_golden()
    assert len(golden["questions"]) >= 20
    con_referencia = [q for q in golden["questions"] if q.get("answerable", True)]
    assert all(expected_chunks(q) for q in con_referencia)
