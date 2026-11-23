"""Test del orquestador run_all en modo dry-run — offline, cero gasto (T026)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

import run_all

CONTENT_LIST = [
    {"type": "text", "text": "ON THE PRICING OF CORPORATE DEBT", "text_level": 1,
     "bbox": [0, 0, 1, 1], "page_idx": 0},
    {"type": "text", "text": "We develop a theory of the risk structure of interest rates. " * 20,
     "bbox": [0, 0, 1, 1], "page_idx": 0},
    {"type": "equation", "text": "$$ V = S N(d_1) - K e^{-rT} N(d_2) $$",
     "text_format": "latex", "bbox": [0, 0, 1, 1], "page_idx": 5},
    {"type": "text", "text": "The default probability follows from the option analogy. " * 20,
     "bbox": [0, 0, 1, 1], "page_idx": 12},
]


def _make_artifacts(tmp_path: Path) -> Path:
    d = tmp_path / "merton0000000001"
    d.mkdir()
    (d / "content_list.json").write_text(json.dumps(CONTENT_LIST), encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({
        "doc_id": "merton0000000001", "source_file": "merton.pdf",
        "source_type": "academic_paper", "n_pages": 13}), encoding="utf-8")
    return d


def test_offline_token_counter_devuelve_callable():
    counter, name = run_all._offline_token_counter()
    n = counter("una frase de prueba con varias palabras")
    assert n > 0 and isinstance(name, str)
    # El contador estima tokens > nº de palabras/4 y razonable.
    assert counter("") == 1  # nunca 0 (min 1)


def test_dry_run_offline_proyecta_sin_gastar(tmp_path, capsys):
    d = _make_artifacts(tmp_path)
    summary = run_all.dry_run(d)
    assert summary["chunks"] >= 1
    assert isinstance(summary["projection"], float)
    out = capsys.readouterr().out
    assert "Proyección de coste" in out and "dry-run" in out


def test_build_partial_no_escribe_risk_type(tmp_path):
    d = _make_artifacts(tmp_path)
    payloads, meta = run_all.build_partial_chunks(d)
    assert payloads and meta["doc_id"] == "merton0000000001"
    for p in payloads:
        assert "risk_type" not in p and "risk_types" not in p   # los pone classify (FR-22)
        assert p["page_start"] >= 1
    # la página real de la ecuación (idx 5 -> pág 6) queda cubierta por algún chunk
    assert any(p["page_start"] <= 6 <= p["page_end"] for p in payloads)
