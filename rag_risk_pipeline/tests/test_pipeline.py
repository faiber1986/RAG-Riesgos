"""
test_pipeline.py
Pruebas sin GPU: chunking, math_intensity, normalizacion y JSON Schema.
Ejecutar:  python tests/test_pipeline.py
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

import jsonschema
from latex_utils import profile_text, canonicalize_latex, latex_equivalent
from chunking import parse_markdown, chunk_blocks, enrich

_SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schema"
# enrich() produce el payload PARCIAL (sin risk_types); su contrato es chunk_partial.
PARTIAL_SCHEMA = json.loads((_SCHEMA_DIR / "chunk_partial.schema.json").read_text(encoding="utf-8"))

# Tokenizer trivial por palabras (evita dependencia de modelos en CI).
def wc(t): return max(len(t.split()), 1)

SAMPLE_MD = """# Capitulo 3 Riesgo de Mercado

## 3.1 Introduccion cualitativa

El riesgo de mercado surge de movimientos adversos en precios. Basilea define
categorias cualitativas que no dependen de formulas explicitas y se tratan como
taxonomias de bajo contenido matematico.

## 3.2 VaR Parametrico

El VaR parametrico al nivel de confianza $\\alpha$ se define como:

$$ \\mathrm{VaR}_{\\alpha} = \\mu + \\sigma \\cdot z_{\\alpha} \\sqrt{h} $$

donde $\\sigma$ es la volatilidad y $z_{\\alpha}$ el cuantil normal. La matriz de
covarianzas $\\Sigma$ agrega el riesgo: $\\sigma_p = \\sqrt{w^\\top \\Sigma w}$.
"""


def test_math_intensity():
    low = profile_text("Basilea define categorias cualitativas sin formulas.")
    high = profile_text("$$\\mathrm{VaR}=\\mu+\\sigma z_\\alpha\\sqrt{h}$$ y $\\sigma_p=\\sqrt{w^\\top\\Sigma w}$")
    assert low.math_intensity == "low", low
    assert high.math_intensity == "high", high
    print(f"  math_intensity: low={low.math_intensity} high={high.math_intensity}  OK")


def test_latex_equivalence():
    assert canonicalize_latex("\\dfrac{a}{b}") == canonicalize_latex("\\frac{a}{b}")
    assert latex_equivalent("\\left( x \\right)", "(x)")
    print("  latex equivalence canonica  OK")


def _sample_chunks():
    blocks = parse_markdown(SAMPLE_MD)
    return chunk_blocks(blocks, wc, target_tokens=40, max_tokens=80)


def test_chunking_no_split_equations():
    chunks = _sample_chunks()
    assert chunks, "no se generaron chunks"
    for c in chunks:
        # Una ecuacion block nunca debe quedar con $$ impar (partida a la mitad)
        assert c.text.count("$$") % 2 == 0, f"ecuacion partida: {c.text[:60]}"
    # Debe existir un chunk con la ruta jerarquica heredada
    assert any("Capitulo 3 Riesgo de Mercado" in c.section_path for c in chunks)


def test_schema_conformance():
    # doc_meta ya NO lleva risk_type (FR-22): enrich produce el payload parcial.
    doc_meta = {
        "doc_id": "abc12345def67890", "source_file": "sample.pdf",
        "source_type": "textbook", "lang": "es",
        "validation": {"status": "passed", "text_similarity": 0.97, "math_status": "match"},
        "token_counter": wc,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }
    chunks = _sample_chunks()
    for c in chunks:
        payload = enrich(c, doc_meta)
        assert "risk_type" not in payload and "risk_types" not in payload, \
            "enrich no debe escribir tipos de riesgo (los pone classify, FR-22)"
        jsonschema.validate(payload, PARTIAL_SCHEMA)
    intensities = {enrich(c, doc_meta)["math_intensity"] for c in chunks}
    assert "high" in intensities, "esperabamos al menos un chunk high (seccion VaR)"


if __name__ == "__main__":
    test_math_intensity()
    test_latex_equivalence()
    test_chunking_no_split_equations()
    test_schema_conformance()
    print("\nTODOS LOS TESTS PASARON")
