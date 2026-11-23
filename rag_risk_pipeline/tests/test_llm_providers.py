"""Adaptadores de LLM multi-proveedor: extractor sin Batch y síntesis con caché.

Sin red: se inyecta un chat falso. Lo que se comprueba es lo que de verdad puede
costar dinero o perderse — que no se re-facture lo ya pagado, que un chunk caído
no tumbe el libro, y que la misma pregunta no se pague dos veces.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

from adapters.cache.sqlite import SqliteCache
from adapters.llm.chat import parse_json_lenient
from adapters.llm.extractor import OpenAICompatExtractor
from adapters.llm.synthesizer import MAX_FRAGMENTS, AnswerSynthesizer, build_context
from domain.config import Settings

SCHEMA = {"type": "object", "properties": {"entities": {"type": "array"},
                                           "edges": {"type": "array"}}}


class FakeChat:
    """Chat de mentira: cuenta llamadas y puede fallar para chunks concretos."""

    api = "openai"

    def __init__(self, fail_for: set[str] | None = None, output: dict | None = None):
        self.calls: list[str] = []
        self._fail = fail_for or set()
        self._output = output if output is not None else {"entities": [], "edges": []}

    def complete(self, *, system, user, model, max_tokens, json_schema=None):
        self.calls.append(user)
        if user in self._fail:
            raise RuntimeError("rate limit")
        return json.dumps(self._output)

    def count_tokens(self, text, model):
        return len(text) // 4


def _settings(tmp_path, provider="deepseek"):
    s = Settings.load(provider=provider)
    s.cache_db_path = str(tmp_path / "c.db")
    s.max_concurrency = 2
    return s


def _chunks(n=3):
    return [{"chunk_id": f"c{i}", "text": f"texto {i}", "math_intensity": "low"}
            for i in range(n)]


# ---- extractor sin Batch API (DeepSeek / OpenAI / Gemini / Groq) -------------

def test_extractor_openai_compat_ejecuta_y_recolecta(tmp_path):
    chat = FakeChat(output={"entities": [], "edges": []})
    ext = OpenAICompatExtractor(chat, _settings(tmp_path), SCHEMA, few_shots="")
    reqs = ext.build_requests(_chunks(3))
    results = ext.collect(ext.submit(reqs))
    assert len(chat.calls) == 3
    assert set(results) == {"c0", "c1", "c2"}
    assert all(r["status"] == "succeeded" for r in results.values())


def test_extractor_reanuda_sin_repagar_lo_ya_hecho(tmp_path):
    # El batch_id es determinista (hash de chunks+modelos): un corte a mitad se
    # reanuda contra el mismo libro mayor y solo se piden los que faltan (FR-4).
    settings = _settings(tmp_path)
    chunks = _chunks(3)

    chat1 = FakeChat(fail_for={"texto 2"})
    ext1 = OpenAICompatExtractor(chat1, settings, SCHEMA, few_shots="")
    reqs = ext1.build_requests(chunks)
    bid1 = ext1.submit(reqs)
    # Los 3 chunks se intentaron; el que falla agota sus reintentos y queda en errored.
    assert {"texto 0", "texto 1", "texto 2"} == set(chat1.calls)
    assert ext1.collect(bid1)["c2"]["status"] == "errored"

    # Segunda pasada: mismo conjunto -> mismo id -> no se vuelve a llamar a nada.
    chat2 = FakeChat()
    ext2 = OpenAICompatExtractor(chat2, settings, SCHEMA, few_shots="")
    bid2 = ext2.submit(ext2.build_requests(chunks))
    assert bid2 == bid1
    assert chat2.calls == []                # cero llamadas: nada que re-facturar
    assert len(ext2.collect(bid2)) == 3


def test_un_chunk_caido_no_tumba_el_libro(tmp_path):
    chat = FakeChat(fail_for={"texto 1"})
    ext = OpenAICompatExtractor(chat, _settings(tmp_path), SCHEMA, few_shots="")
    results = ext.collect(ext.submit(ext.build_requests(_chunks(3))))
    assert results["c1"]["status"] == "errored" and results["c1"]["output"] is None
    assert results["c0"]["status"] == "succeeded" and results["c2"]["status"] == "succeeded"


def test_esquema_va_en_el_prompt_si_el_proveedor_no_lo_valida(tmp_path):
    # DeepSeek/Groq solo prometen JSON parseable: el esquema tiene que viajar en
    # el system, o el modelo no sabe qué forma devolver.
    deep = OpenAICompatExtractor(FakeChat(), _settings(tmp_path, "deepseek"), SCHEMA, few_shots="")
    openai = OpenAICompatExtractor(FakeChat(), _settings(tmp_path, "openai"), SCHEMA, few_shots="")
    assert "Esquema de salida OBLIGATORIO" in deep.system_text
    assert "Esquema de salida OBLIGATORIO" not in openai.system_text


def test_parse_json_tolera_vallas_y_comas_colgantes():
    assert parse_json_lenient('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_lenient('{"a": [1, 2,],}') == {"a": [1, 2]}
    with pytest.raises(json.JSONDecodeError):
        parse_json_lenient("esto no es json")


# ---- síntesis (el gasto diario) ---------------------------------------------

FRAGS = [{"document_title": "Jorion", "pages": "pág. 356", "text": f"frag {i} " * 200}
         for i in range(12)]


def test_sintesis_cachea_y_no_re_factura(tmp_path):
    chat = FakeChat()
    cache = SqliteCache(tmp_path / "c.db")
    synth = AnswerSynthesizer(chat, model="deepseek-chat", cache=cache)
    a1 = synth.synthesize("¿qué es el VaR?", FRAGS[:3])
    a2 = synth.synthesize("¿qué es el VaR?", FRAGS[:3])
    assert a1 == a2
    assert len(chat.calls) == 1              # la segunda salió de la caché

    # Otra pregunta sí llama.
    synth.synthesize("¿qué es la liquidez?", FRAGS[:3])
    assert len(chat.calls) == 2


def test_sintesis_recorta_el_contexto():
    ctx = build_context(FRAGS)
    # Solo entran los MAX_FRAGMENTS primeros (vienen ordenados por relevancia).
    assert ctx.count("Jorion") == MAX_FRAGMENTS
    # Y cada uno va truncado: el fragmento crudo son ~1400 chars.
    assert "[…]" in ctx and len(ctx) < sum(len(f["text"]) for f in FRAGS)


def test_sintesis_degrada_sin_respuesta_si_el_proveedor_falla(tmp_path):
    class Boom(FakeChat):
        def complete(self, **kw):
            raise RuntimeError("sin saldo")

    synth = AnswerSynthesizer(Boom(), model="deepseek-chat")
    # La UI debe poder mostrar los fragmentos aunque la generación caiga.
    assert synth.synthesize("x", FRAGS[:2]) is None
