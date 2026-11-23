"""El Conjunto de Oro se valida a sí mismo (T038, FR-18).

Un fichero de referencia que se pudre en silencio es peor que no tenerlo: la
evaluación seguiría dando un número, solo que sobre preguntas cuyas páginas ya
no corresponden a nada. Estos tests fijan lo que el conjunto promete.

Hay dos niveles:

  1. **Estructural** — corre siempre. Ids únicos, modos y tipos de riesgo
     dentro de la ontología cerrada, cobertura de los tres modos, y la regla de
     que una pregunta cruzada cita ambos lados del par.
  2. **Contra el corpus** — corre solo si están los `artifacts/*/prepared.jsonl`
     locales (no viajan en git: son ~300 MB). Comprueba que cada `chunk_id`
     existe de verdad, que documento y páginas son los suyos, y —lo que más
     duele si se rompe— que los chunks de una pregunta `local` declaran el tipo
     de riesgo de esa pregunta. Si no lo declaran, el filtro de aislamiento no
     puede verlos y la referencia sería inalcanzable por construcción: el
     evaluador estaría midiendo la clasificación de la ingesta, no el retriever.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from domain.ontology import RISK_TYPES

_PKG_ROOT = Path(__file__).resolve().parent.parent          # rag_risk_pipeline/
_GOLDEN = _PKG_ROOT / "eval" / "golden_set.yaml"
_ARTIFACTS = _PKG_ROOT.parent / "artifacts"

_MODES = {"local", "cross", "global"}
# Los seis mecanismos cruzados sembrados a mano (seeds/risk_edges.yaml). El
# conjunto no puede inventarse uno: si aparece un mecanismo que no está
# sembrado, o el seed cambió o la pregunta se lo imaginó.
_SEEDS = _PKG_ROOT / "seeds" / "risk_edges.yaml"


@pytest.fixture(scope="module")
def golden() -> dict:
    return yaml.safe_load(_GOLDEN.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def corpus() -> dict[str, dict]:
    """`chunk_id` -> payload, leído de los artefactos locales de ingesta."""
    files = sorted(_ARTIFACTS.glob("*/prepared.jsonl"))
    if not files:
        pytest.skip("sin artifacts/ locales: no se puede validar contra el corpus")
    out: dict[str, dict] = {}
    for f in files:
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                payload = json.loads(line)["payload"]
                out[payload["chunk_id"]] = payload
    return out


# --- Nivel 1: estructura -------------------------------------------------

def test_cubre_los_tres_modos_con_20_preguntas_como_minimo(golden):
    """FR-18 pide ≥20 preguntas cubriendo local, cruzada y global."""
    qs = golden["questions"]
    assert len(qs) >= 20
    assert {q["mode"] for q in qs} == _MODES
    for mode in _MODES:
        assert sum(1 for q in qs if q["mode"] == mode) >= 3, f"modo {mode} casi vacío"


def test_ids_unicos_y_vocabulario_cerrado(golden):
    ids = [q["id"] for q in golden["questions"]]
    assert len(ids) == len(set(ids)), "ids repetidos"
    for q in golden["questions"]:
        assert q["mode"] in _MODES, q["id"]
        for rt in [q.get("risk_type"), *q.get("risk_pair", [])]:
            assert rt is None or rt in RISK_TYPES, f"{q['id']}: tipo {rt} fuera de la ontología"
        assert q["question"].strip() and q["ground_truth"].strip(), q["id"]


def test_los_ocho_tipos_de_riesgo_aparecen(golden):
    """Un conjunto que ignora un tipo no detecta que ese tipo se rompió."""
    cubiertos = {q["risk_type"] for q in golden["questions"] if q.get("risk_type")}
    cubiertos |= {rt for q in golden["questions"] for rt in q.get("risk_pair", [])}
    assert cubiertos == set(RISK_TYPES)


def test_cruzadas_citan_ambos_lados_del_par(golden):
    """Es la premisa de SM-1: sin referencia de los dos tipos no hay nada que medir."""
    for q in golden["questions"]:
        if q["mode"] != "cross":
            continue
        assert len(q["risk_pair"]) == 2, q["id"]
        lados = {e["risk_side"] for e in q["expected"]}
        assert lados == set(q["risk_pair"]), f"{q['id']}: lados citados {lados}"


def test_mecanismos_cruzados_estan_sembrados(golden):
    seeds = yaml.safe_load(_SEEDS.read_text(encoding="utf-8"))
    sembrados = {e["mechanism"] for e in seeds["cross_edges"]}
    usados = {q["mechanism"] for q in golden["questions"] if q["mode"] == "cross"}
    assert usados <= sembrados, f"mecanismos no sembrados: {usados - sembrados}"


def test_respondibles_traen_procedencia_y_no_respondibles_no(golden):
    """SM-C3: rendirse es una respuesta correcta, y no lleva página."""
    no_respondibles = 0
    for q in golden["questions"]:
        if q.get("answerable", True):
            assert q.get("expected"), f"{q['id']}: sin chunks de referencia"
            for e in q["expected"]:
                assert e["doc"] in golden["documents"], f"{q['id']}: doc desconocido"
                assert len(e["pages"]) == 2 and e["pages"][0] <= e["pages"][1], q["id"]
        else:
            no_respondibles += 1
            assert not q.get("expected"), f"{q['id']}: no respondible con procedencia"
    assert no_respondibles >= 2, "sin preguntas fuera del corpus no se mide la abstención"


# --- Nivel 2: contra el corpus real --------------------------------------

def test_la_procedencia_citada_existe_en_el_corpus(golden, corpus):
    for q in golden["questions"]:
        for e in q.get("expected", []):
            chunk = corpus.get(e["chunk_id"])
            assert chunk, f"{q['id']}: chunk_id {e['chunk_id'][:8]} no está en el corpus"
            assert chunk["doc_id"] == e["doc"], f"{q['id']}: documento equivocado"
            assert [chunk["page_start"], chunk["page_end"]] == e["pages"], (
                f"{q['id']}: páginas {e['pages']} != reales "
                f"[{chunk['page_start']}, {chunk['page_end']}]")


def test_las_referencias_locales_sobreviven_al_aislamiento(golden, corpus):
    """El chunk de referencia debe declarar el tipo de riesgo de la pregunta.

    Si no lo declara, `RiskFilter.isolated()` lo excluye y la pregunta es
    imposible de acertar por una razón que no tiene que ver con la recuperación.
    """
    for q in golden["questions"]:
        if q["mode"] != "local":
            continue
        for e in q.get("expected", []):
            rts = corpus[e["chunk_id"]].get("risk_types") or []
            assert q["risk_type"] in rts, (
                f"{q['id']}: el chunk {e['chunk_id'][:8]} está clasificado {rts}, "
                f"el filtro de aislamiento por '{q['risk_type']}' nunca lo vería")


def test_las_cruzadas_declaran_el_lado_que_dicen(golden, corpus):
    for q in golden["questions"]:
        if q["mode"] != "cross":
            continue
        for e in q["expected"]:
            rts = corpus[e["chunk_id"]].get("risk_types") or []
            assert e["risk_side"] in rts, (
                f"{q['id']}: {e['chunk_id'][:8]} se cita como lado "
                f"'{e['risk_side']}' pero está clasificado {rts}")
