"""Tests de graph_extract y cost_gate con dobles — cero API (T023, T026).

Verifican la orquestación pura: caché/reanudación, manejo de la unión de
resultados, procedencia obligatoria, canonicalización de Formula, y la compuerta
de coste (dry-run sin gasto, aviso de caché silenciosa).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

from adapters.cache.sqlite import SqliteCache
from domain.config import Settings
from domain.ontology import ontology_fingerprint
import cost_gate as cg
import graph_extract as gx


class FakeExtractor:
    """Doble del puerto Extractor. Devuelve outputs canónicos por chunk_id."""

    def __init__(self, outputs: dict, fail_ids: set[str] | None = None):
        self._outputs = outputs
        self._fail = fail_ids or set()
        self.submit_calls = 0
        self._submitted: list[str] = []

    def build_requests(self, chunks):
        self._submitted = [c["chunk_id"] for c in chunks]
        return chunks

    def submit(self, requests):
        self.submit_calls += 1
        return "batch-1"

    def collect(self, batch_id):
        # Como el adaptador real: recupera por batch_id, independiente de submit
        # (así se puede reanudar la recolección sin re-enviar).
        out = {}
        for cid in set(self._outputs) | set(self._fail):
            if cid in self._fail:
                out[cid] = {"status": "errored", "output": None, "error": "overloaded"}
            else:
                out[cid] = {"status": "succeeded", "output": self._outputs[cid], "error": None}
        return out


def _settings(provider: str = "anthropic"):
    """Settings pinneado a un proveedor: la proyección de coste depende de él
    (modelos, precios, Batch), así que un test que afirma cifras debe fijarlo en
    vez de heredar lo que diga el .env de la máquina."""
    return Settings.load(provider=provider)


CHUNK_A = {"chunk_id": "aaaaaaaa-0000-0000-0000-000000000001",
           "text": "Value at Risk measures market risk.", "math_intensity": "low"}
OUT_A = {
    "entities": [
        {"type": "Concept", "canonical_name": "Value at Risk",
         "risk_types": ["market"], "aliases": ["VaR"]},
        {"type": "RiskType" if False else "Model", "canonical_name": "RiskMetrics",
         "risk_types": ["market"]},
    ],
    "edges": [
        {"type": "MEASURES", "source": "Value at Risk", "target": "market", "confidence": 0.9},
    ],
}


def test_extract_produce_procedencia_y_anclas(tmp_path):
    cache = SqliteCache(tmp_path / "c.db")
    ext = FakeExtractor({CHUNK_A["chunk_id"]: OUT_A})
    r = gx.extract_graph([CHUNK_A], ext, cache, _settings(),
                         doc_id="merton0000000001", ontology_fp=ontology_fingerprint())
    # Toda arista tiene procedencia (principio II) — Edge lo exige en __post_init__.
    assert all(e.chunk_id and e.doc_id for e in r["edges"])
    # Se generó la arista extraída MEASURES + una ancla DEFINED_IN por entidad.
    types = [e.type for e in r["edges"]]
    assert "MEASURES" in types and types.count("DEFINED_IN") == 2
    assert r["stats"]["extracted"] == 1 and r["stats"]["failed"] == 0


def test_formula_se_canonicaliza(tmp_path):
    cache = SqliteCache(tmp_path / "c.db")
    out = {"entities": [{"type": "Formula", "canonical_name": "frac",
                         "risk_types": ["market"], "canonical_latex": "\\dfrac{a}{b}"}],
           "edges": []}
    ext = FakeExtractor({CHUNK_A["chunk_id"]: out})
    r = gx.extract_graph([CHUNK_A], ext, cache, _settings(),
                         doc_id="d1", ontology_fp=ontology_fingerprint())
    formula = next(e for e in r["entities"] if e.type == "Formula")
    # \dfrac se canonicaliza a la misma forma que \frac (FR-8).
    from latex_utils import canonicalize_latex
    assert formula.canonical_latex == canonicalize_latex("\\frac{a}{b}")


def test_cache_reanuda_sin_reextraer(tmp_path):
    cache = SqliteCache(tmp_path / "c.db")
    fp = ontology_fingerprint()
    gx.extract_graph([CHUNK_A], FakeExtractor({CHUNK_A["chunk_id"]: OUT_A}),
                     cache, _settings(), doc_id="d1", ontology_fp=fp)
    # Segunda pasada: un extractor que fallaría si se le llama.
    ext2 = FakeExtractor({})
    r2 = gx.extract_graph([CHUNK_A], ext2, cache, _settings(), doc_id="d1", ontology_fp=fp)
    assert ext2.submit_calls == 0                      # no se reenvió nada (FR-4)
    assert r2["stats"]["cached"] == 1 and r2["stats"]["extracted"] == 0


def test_batch_id_resume_no_reenvia(tmp_path):
    # T036: si ya se envió un lote (batch_id.txt existe), se REANUDA su
    # recolección en vez de enviar otro -> sin doble facturación.
    cache = SqliteCache(tmp_path / "c.db")
    ext = FakeExtractor({CHUNK_A["chunk_id"]: OUT_A})
    bidpath = tmp_path / "batch_id.txt"
    bidpath.write_text("msgbatch_previo", encoding="utf-8")
    r = gx.extract_graph([CHUNK_A], ext, cache, _settings(), doc_id="d1",
                         ontology_fp=ontology_fingerprint(), batch_id_path=bidpath)
    assert ext.submit_calls == 0                # NO se reenvió el lote
    assert not bidpath.exists()                 # borrado tras recolectar
    assert r["stats"]["extracted"] == 1


def test_fallo_de_lote_se_contabiliza(tmp_path):
    cache = SqliteCache(tmp_path / "c.db")
    ext = FakeExtractor({CHUNK_A["chunk_id"]: OUT_A}, fail_ids={CHUNK_A["chunk_id"]})
    r = gx.extract_graph([CHUNK_A], ext, cache, _settings(),
                         doc_id="d1", ontology_fp=ontology_fingerprint())
    assert r["stats"]["failed"] == 1 and r["entities"] == []
    assert cache.get  # no crasheó


# --- cost_gate ----------------------------------------------------------
def _count(text):        # contador de tokens falso (≈ palabras*1.3)
    return int(len(text.split()) * 1.3) + 1


def test_projection_por_modelo_y_total():
    chunks = [{"chunk_id": "1", "text": "a b c", "math_intensity": "low"},
              {"chunk_id": "2", "text": "d e f g", "math_intensity": "high"}]
    proj = cg.project_cost(chunks, _settings(), _count, system_tokens=5000)
    assert set(proj["by_model"]) == {"claude-haiku-4-5", "claude-opus-4-8"}
    assert proj["total_usd"] > 0 and proj["cache_ok"] is True


def test_projection_usa_token_count_precomputado_sin_api():
    # Fix del cuello de botella: si el chunk trae token_count, project_cost NO
    # debe llamar a count_tokens (una llamada por chunk sería inviable a escala).
    def _boom(_):
        raise AssertionError("count_tokens no debe llamarse con token_count presente")
    chunks = [{"chunk_id": "1", "text": "x", "math_intensity": "low", "token_count": 120},
              {"chunk_id": "2", "text": "y", "math_intensity": "high", "token_count": 300}]
    proj = cg.project_cost(chunks, _settings(), _boom, system_tokens=5000)
    assert proj["total_usd"] > 0 and set(proj["by_model"]) == {"claude-haiku-4-5", "claude-opus-4-8"}


def test_projection_excluye_cacheados(tmp_path):
    # T034: los chunks ya en caché no se re-proyectan (antes la compuerta
    # sobreestimaba re-contando lo cacheado, p.ej. $12.74 vs $2.4 real en QRM).
    from adapters.cache.sqlite import SqliteCache
    from domain.cache_key import cache_key
    from domain.ontology import ontology_fingerprint
    fp = ontology_fingerprint()
    cache = SqliteCache(tmp_path / "c.db")
    chunks = [{"chunk_id": "1", "text": "aaa", "math_intensity": "low", "token_count": 100},
              {"chunk_id": "2", "text": "bbb", "math_intensity": "high", "token_count": 300}]
    cache.put(cache_key("bbb", _settings().model_for("high"), fp), {"entities": [], "edges": []})
    proj = cg.project_cost(chunks, _settings(), system_tokens=5000, cache=cache, ontology_fp=fp)
    assert proj["cached_chunks"] == 1
    assert set(proj["by_model"]) == {"claude-haiku-4-5"}   # solo queda el low (haiku)
    proj_all = cg.project_cost(chunks, _settings(), system_tokens=5000)
    assert proj["total_usd"] < proj_all["total_usd"]        # excluir el modelo caro abarata


def test_enrutado_anthropic_estable_para_no_invalidar_la_cache():
    # La clave de caché incluye el modelo: cambiar este enrutado invalida los 2.820
    # chunks del corpus ya extraído y obliga a re-pagarlos. Este test es un candado
    # deliberado — si lo cambias, estás decidiendo re-extraer el corpus.
    s = _settings("anthropic")
    assert s.model_for("high") == "claude-opus-4-8"
    assert s.model_for("medium") == "claude-sonnet-5"
    assert s.model_for("low") == "claude-haiku-4-5"


def test_sintesis_puede_ir_a_otro_proveedor_que_la_extraccion():
    # El gasto diario (síntesis) se abarata sin tocar la caché de la ingesta.
    s = Settings.load(provider="anthropic")
    s.synth_provider_name = "deepseek"
    synth = s.for_synthesis()
    assert synth.provider.name == "deepseek"
    assert synth.model_for_synthesis() == "deepseek-chat"
    assert s.provider.name == "anthropic"      # la extracción no se movió


def test_proyeccion_cambia_con_el_proveedor():
    # La misma proyección con otro proveedor usa SUS modelos, SUS precios y SUS
    # palancas (DeepSeek no tiene Batch: no se le puede aplicar el 50% de dto.).
    # Volumen realista: con un solo chunk el redondeo a céntimos borra la diferencia.
    chunks = [{"chunk_id": str(i), "text": "x", "math_intensity": "high",
               "token_count": 800} for i in range(500)]
    anth = cg.project_cost(chunks, _settings("anthropic"), system_tokens=5000)
    deep = cg.project_cost(chunks, _settings("deepseek"), system_tokens=5000)
    assert anth["batch"] is True and deep["batch"] is False
    assert set(deep["by_model"]) == {"deepseek-chat"}
    # Aun sin el 50% de dto. de Batch, el precio por token compensa de sobra.
    assert deep["total_usd"] < anth["total_usd"]


def test_precios_sin_verificar_se_avisan_antes_de_gastar():
    # Principio V: la compuerta no puede dar por buenas cifras que nadie confirmó.
    chunks = [{"chunk_id": "1", "text": "x", "math_intensity": "low", "token_count": 100}]
    deep = cg.project_cost(chunks, _settings("deepseek"), system_tokens=5000)
    assert deep["prices_verified"] is None
    assert "NO están verificados" in cg.format_projection(deep)
    anth = cg.project_cost(chunks, _settings("anthropic"), system_tokens=5000)
    assert "NO están verificados" not in cg.format_projection(anth)


def test_modelo_sin_precio_falla_en_voz_alta():
    # Proyectar a ciegas es peor que fallar: un cero silencioso invita a gastar.
    s = _settings("anthropic")
    s.model_routing["low"] = "modelo-inventado"
    with pytest.raises(ValueError, match="sin precio"):
        cg.project_cost([{"chunk_id": "1", "text": "x", "math_intensity": "low",
                          "token_count": 10}], s, system_tokens=5000)


def test_dry_run_no_gasta():
    proj = cg.project_cost([{"chunk_id": "1", "text": "x", "math_intensity": "low"}],
                           _settings(), _count, system_tokens=5000)
    with pytest.raises(cg.CostGateAborted, match="dry-run"):
        cg.gate(proj, dry_run=True)


def test_cache_no_ok_advierte_pero_no_bloquea_y_encarece():
    chunks = [{"chunk_id": str(i), "text": "a b c d e", "math_intensity": "low"}
              for i in range(5)]
    under = cg.project_cost(chunks, _settings(), _count, system_tokens=4095)  # < umbral
    over = cg.project_cost(chunks, _settings(), _count, system_tokens=4096)   # >= umbral
    assert under["cache_ok"] is False and over["cache_ok"] is True
    assert "NO se activará" in cg.format_projection(under)
    # Proyección honesta: sin caching cada chunk re-paga el prefijo -> más caro.
    assert under["total_usd"] > over["total_usd"]
    # Ya NO bloquea: con --yes procede (la transparencia es la salvaguarda).
    assert cg.gate(under, assume_yes=True) is True


def test_few_shots_superan_el_minimo_cacheable():
    from adapters.anthropic.extractor import (
        build_system_blocks, load_default_few_shots, estimate_tokens, MIN_CACHEABLE_TOKENS)
    from domain.ontology import ontology_vocabulary
    fs = load_default_few_shots()
    assert fs, "few_shots.md vacío o ausente"
    text = build_system_blocks(ontology_vocabulary(), fs)[0]["text"]
    # Con margen: el prefijo estimado supera el mínimo para activar el caching (AD-10).
    assert estimate_tokens(text) > MIN_CACHEABLE_TOKENS


def test_confirmacion_requerida():
    proj = cg.project_cost([{"chunk_id": "1", "text": "x", "math_intensity": "low"}],
                           _settings(), _count, system_tokens=5000)
    assert cg.gate(proj, assume_yes=True) is True
    with pytest.raises(cg.CostGateAborted):
        cg.gate(proj, confirm_fn=lambda _: "no")
