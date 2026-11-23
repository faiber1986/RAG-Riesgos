"""Tests de pagemap y su encadenado con chunking (T019, T020, AD-6, FR-21).

El fixture reproduce el shape REAL del content_list.json de Merton (verificado
2026-07-12): raíz lista; bloques con `type`, `bbox`, `page_idx` (0-based) y
`text`; ecuaciones con `text_format:"latex"`; encabezados con `text_level`;
`aside_text`/`image` sin texto útil.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

import pagemap
from chunking import blocks_from_page_index, chunk_blocks, enrich

# Fixture con la forma real de MinerU (bloques de muestra de Merton + sintéticos).
MERTON_LIKE = [
    {"type": "text", "text": "ON THE PRICING OF CORPORATE DEBT",
     "text_level": 1, "bbox": [82, 69, 908, 105], "page_idx": 0},
    {"type": "text", "text": "We develop a theory of the risk structure of interest rates.",
     "bbox": [80, 120, 900, 160], "page_idx": 0},
    {"type": "equation",
     "img_path": "images/abc.jpg",
     "text": "$$\nH_\\tau = (\\log[P] + \\ldots)/\\tau^2 \\gtrless 0\\tag{25}\n$$",
     "text_format": "latex", "bbox": [235, 797, 776, 839], "page_idx": 7},
    {"type": "table", "table_body": "<table><tr><td>PD</td><td>LGD</td></tr></table>",
     "table_caption": ["Tabla 1"], "bbox": [100, 200, 800, 400], "page_idx": 12},
    {"type": "text", "list_items": ["primer supuesto", "segundo supuesto"],
     "bbox": [90, 300, 500, 360], "page_idx": 12},
    {"type": "image", "img_path": "images/fig1.jpg", "bbox": [0, 0, 10, 10], "page_idx": 15},
    {"type": "aside_text", "text": "", "bbox": [958, 19, 977, 980], "page_idx": 21},
]


def test_page_es_1based_desde_page_idx():
    pi = pagemap.build_page_index(MERTON_LIKE)
    heading = pi[0]
    assert heading["kind"] == "heading" and heading["level"] == 1
    assert heading["page"] == 1                      # page_idx 0 -> página 1
    eq = next(e for e in pi if e["kind"] == "equation")
    assert eq["page"] == 8 and eq["text_format"] == "latex"   # page_idx 7 -> 8


def test_tipos_traducidos_y_vacios_descartados():
    pi = pagemap.build_page_index(MERTON_LIKE)
    kinds = [e["kind"] for e in pi]
    assert "heading" in kinds and "paragraph" in kinds
    assert "equation" in kinds and "table" in kinds and "list" in kinds
    # image (sin texto) y aside_text vacío se descartan.
    assert len(pi) == 5, f"esperaba 5 bloques con texto, hay {len(pi)}: {kinds}"


def test_lista_se_une():
    pi = pagemap.build_page_index(MERTON_LIKE)
    lst = next(e for e in pi if e["kind"] == "list")
    assert "primer supuesto" in lst["text"] and "segundo supuesto" in lst["text"]


def test_sin_page_idx_aborta():
    bad = [{"type": "text", "text": "x", "bbox": [0, 0, 1, 1]}]   # falta page_idx
    with pytest.raises(ValueError, match="page_idx"):
        pagemap.build_page_index(bad)


def test_cobertura_y_npages():
    pi = pagemap.build_page_index(MERTON_LIKE)
    # n_pages es la última página CON TEXTO: la tabla/lista están en page_idx 12
    # -> página 13. La imagen (idx 15) y el aside vacío (idx 21) se descartan, así
    # que no cuentan como páginas cubiertas (no producen chunks). Correcto.
    assert pagemap.n_pages(pi) == 13
    assert 1 in pagemap.page_coverage(pi) and 8 in pagemap.page_coverage(pi)


def test_run_escribe_page_index(tmp_path):
    cl = tmp_path / "content_list.json"
    cl.write_text(json.dumps(MERTON_LIKE), encoding="utf-8")
    out = tmp_path / "page_index.json"
    pi = pagemap.run(cl, out)
    assert out.exists() and json.loads(out.read_text(encoding="utf-8")) == pi


# --- Encadenado pagemap -> chunking (T020) ------------------------------
def test_chunking_desde_page_index_conserva_pagina_y_no_escribe_risk_type():
    pi = pagemap.build_page_index(MERTON_LIKE)
    blocks = blocks_from_page_index(pi)
    chunks = chunk_blocks(blocks, lambda t: max(len(t.split()), 1),
                          target_tokens=30, max_tokens=60)
    assert chunks
    # La ecuación de la página 8 debe reflejarse en algún chunk (page_start/end reales).
    pages = {(c.page_start, c.page_end) for c in chunks}
    assert any(ps <= 8 <= pe for ps, pe in pages), pages
    # enrich produce payload PARCIAL válido, sin tipos de riesgo (FR-22).
    partial_schema = json.loads((_PKG / "schema" / "chunk_partial.schema.json").read_text(encoding="utf-8"))
    doc_meta = {"doc_id": "merton0000000001", "source_file": "merton.pdf",
                "source_type": "academic_paper", "lang": "en",
                "token_counter": lambda t: max(len(t.split()), 1),
                "ingested_at": datetime.now(timezone.utc).isoformat()}
    for c in chunks:
        payload = enrich(c, doc_meta)
        assert "risk_type" not in payload and "risk_types" not in payload
        assert payload["page_start"] >= 1
        jsonschema.validate(payload, partial_schema)
