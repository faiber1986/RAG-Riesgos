"""
validate_olmocr.py
Validacion cruzada: MinerU (MD) vs olmOCR (lectura visual VLM).

FILOSOFIA DE DISENO (leer antes de tocar los umbrales):

olmOCR NO es ground-truth: es otro modelo VLM que interpreta la pagina. Cuando
discrepa de MinerU, no sabemos automaticamente cual esta bien. Por eso esta
validacion no "aprueba" contenido: DETECTA divergencia para enrutar a revision
humana. Es un detector de riesgo, no un juez.

Dos metricas SEPARADAS (no mezclar):
  1. Texto:  Levenshtein ratio sobre texto NORMALIZADO (minusculas, espacios
             colapsados, boilerplate y numeros de pagina removidos). Comparar
             LaTeX crudo con Levenshtein da falsos positivos masivos.
  2. Math:   comparacion ESTRUCTURAL de expresiones LaTeX (forma canonica +
             fallback simbolico sympy). Ver latex_utils.latex_equivalent.

Regla de enrutamiento:
  - Si el bloque es math_intensity=high y (text_sim < 0.95 O math no coincide)
    -> flagged_manual_review.
  - Si es medium/low -> umbral de texto mas laxo (0.90), math informativo.
"""

from __future__ import annotations
import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, asdict
from pathlib import Path

from latex_utils import extract_expressions, latex_equivalent, profile_text

# Umbral estricto de texto para secciones matematicas densas.
TEXT_THRESHOLD_HIGH = 0.95
TEXT_THRESHOLD_LOW = 0.90


# --- Normalizacion de texto antes de medir similitud ---------------------
_WS = re.compile(r"\s+")
_PAGENUM = re.compile(r"^\s*\d+\s*$", re.MULTILINE)
_MD_SYNTAX = re.compile(r"[#*_>`|]+")


def normalize_text(md: str) -> str:
    """Deja solo el 'contenido semantico' para comparacion justa.
    Quita LaTeX (se compara aparte), sintaxis markdown, numeros de pagina."""
    # Remover expresiones LaTeX: se validan por separado.
    block, inline = extract_expressions(md)
    s = md
    for e in block + inline:
        s = s.replace(e, " ")
    s = s.replace("$$", " ").replace("$", " ")
    s = _MD_SYNTAX.sub(" ", s)
    s = _PAGENUM.sub(" ", s)
    s = _WS.sub(" ", s)
    return s.strip().lower()


def levenshtein_ratio(a: str, b: str) -> float:
    """Ratio de similitud 0..1. Usa python-Levenshtein si esta; si no,
    difflib como fallback puro-python."""
    if not a and not b:
        return 1.0
    try:
        import Levenshtein
        return Levenshtein.ratio(a, b)
    except ImportError:
        from difflib import SequenceMatcher
        return SequenceMatcher(None, a, b).ratio()


# --- Comparacion matematica estructural ----------------------------------
def compare_math(mineru_md: str, olmocr_md: str) -> str:
    """Devuelve 'match' | 'mismatch' | 'n_a'.
    Empareja expresiones por orden y prueba equivalencia estructural."""
    m_block, m_inline = extract_expressions(mineru_md)
    o_block, o_inline = extract_expressions(olmocr_md)
    m_exprs = m_block + m_inline
    o_exprs = o_block + o_inline
    if not m_exprs and not o_exprs:
        return "n_a"
    if len(m_exprs) != len(o_exprs):
        return "mismatch"
    for a, b in zip(m_exprs, o_exprs):
        if not latex_equivalent(a, b):
            return "mismatch"
    return "match"


# --- olmOCR runner --------------------------------------------------------
def run_olmocr(pdf: Path, workspace: Path, model: str = "allenai/olmOCR-2-7B-1025-FP8") -> str:
    """Ejecuta olmOCR sobre el PDF y devuelve el markdown resultante.
    Requiere CUDA. La pipeline levanta un servidor vLLM interno."""
    workspace.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "olmocr.pipeline", str(workspace),
           "--markdown", "--model", model, "--pdfs", str(pdf)]
    print(f"[olmocr] {' '.join(cmd)}")
    subprocess.run(cmd, check=True)
    md_files = list((workspace / "markdown").rglob("*.md"))
    if not md_files:
        raise FileNotFoundError("olmOCR no produjo markdown")
    return md_files[0].read_text(encoding="utf-8", errors="ignore")


@dataclass
class BlockValidation:
    status: str            # passed | flagged_manual_review
    text_similarity: float
    math_status: str       # match | mismatch | n_a
    math_intensity: str
    olmocr_model: str


def validate(mineru_md: str, olmocr_md: str, model: str) -> BlockValidation:
    """Compara ambos MD completos (o de un bloque). Enrutamiento por severidad."""
    intensity = profile_text(mineru_md).math_intensity
    sim = levenshtein_ratio(normalize_text(mineru_md), normalize_text(olmocr_md))
    math_status = compare_math(mineru_md, olmocr_md)

    threshold = TEXT_THRESHOLD_HIGH if intensity == "high" else TEXT_THRESHOLD_LOW
    text_ok = sim >= threshold
    math_ok = math_status in ("match", "n_a")

    if intensity == "high":
        status = "passed" if (text_ok and math_ok) else "flagged_manual_review"
    else:
        # medium/low: math es informativo pero un mismatch de math igual marca.
        status = "passed" if (text_ok and math_status != "mismatch") else "flagged_manual_review"

    return BlockValidation(status, round(sim, 4), math_status, intensity, model)


def main():
    ap = argparse.ArgumentParser(description="Validacion cruzada MinerU vs olmOCR")
    ap.add_argument("--mineru-md", type=Path, required=True)
    ap.add_argument("--pdf", type=Path, required=True)
    ap.add_argument("--workspace", type=Path, default=Path("./olmocr_ws"))
    ap.add_argument("--model", default="allenai/olmOCR-2-7B-1025-FP8")
    ap.add_argument("--out", type=Path, default=Path("./validation_report.json"))
    ap.add_argument("--olmocr-md", type=Path,
                    help="Usar un MD de olmOCR ya generado (salta la inferencia).")
    args = ap.parse_args()

    mineru_md = args.mineru_md.read_text(encoding="utf-8", errors="ignore")
    if args.olmocr_md:
        olmocr_md = args.olmocr_md.read_text(encoding="utf-8", errors="ignore")
    else:
        olmocr_md = run_olmocr(args.pdf, args.workspace, args.model)

    result = validate(mineru_md, olmocr_md, args.model)
    args.out.write_text(json.dumps(asdict(result), indent=2, ensure_ascii=False))
    print(json.dumps(asdict(result), indent=2, ensure_ascii=False))
    if result.status == "flagged_manual_review":
        print("[REVIEW] Documento marcado para revision manual.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
