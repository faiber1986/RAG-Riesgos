"""
run_mineru.py
Orquesta la conversion PDF -> Markdown con MinerU 2.x forzando fidelidad
matematica (formulas en LaTeX) y de tablas (HTML).

MinerU 2.x expone el binario `mineru` (reemplaza al viejo `magic-pdf`).
Flags relevantes:
  -p / --path        entrada (archivo o carpeta)
  -o / --output      carpeta de salida
  -m / --method      auto | txt | ocr   (auto: decide por pagina)
  -b / --backend     pipeline (default) | vlm-*    (pipeline soporta toggles)
  -f / --formula     habilita reconocimiento de formulas -> LaTeX  (DEBE ir True)
  -t / --table       habilita reconocimiento de tablas -> HTML     (DEBE ir True)
  -l / --lang        pista de idioma OCR (ej. 'es' o 'ch'/'en')
  -d / --device      cuda | cpu   (cuda obligatorio en la practica)

IMPORTANTE (bug historico): en versiones < 2.0.3 los toggles -f/-t no tenian
efecto en CLI. Fijamos requirement mineru>=2.0.3.

Fidelidad matematica: MinerU emite formulas inline como $...$ y block como
$$...$$ cuando --formula esta activo. Si el RAG no recibe LaTeX estandarizado,
el LLM alucina las ecuaciones -> por eso NO se acepta salida sin -f.
"""

from __future__ import annotations
import argparse
import subprocess
import sys
from pathlib import Path


def build_command(pdf: Path, out_dir: Path, lang: str, device: str) -> list[str]:
    return [
        "mineru",
        "-p", str(pdf),
        "-o", str(out_dir),
        "-m", "auto",
        "-b", "pipeline",
        "-f", "true",        # formulas -> LaTeX  (fidelidad matematica)
        "-t", "true",        # tablas -> HTML
        "-l", lang,
        "-d", device,
    ]


def run_one(pdf: Path, out_dir: Path, lang: str, device: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_command(pdf, out_dir, lang, device)
    print(f"[mineru] {' '.join(cmd)}")
    subprocess.run(cmd, check=True)
    # MinerU escribe <out>/<pdf_stem>/auto/<pdf_stem>.md
    md = next(out_dir.rglob(f"{pdf.stem}*.md"), None)
    if md is None:
        raise FileNotFoundError(f"MinerU no genero .md para {pdf.name}")
    _assert_math_fidelity(md)
    return md


def _assert_math_fidelity(md_path: Path) -> None:
    """Guardarraíl: si el documento parece tener matematica pero el MD no
    contiene delimitadores LaTeX, algo fallo en los flags. Se avisa fuerte."""
    text = md_path.read_text(encoding="utf-8", errors="ignore")
    has_latex = ("$" in text) or ("\\[" in text)
    # Heuristica de "parece matematico": simbolos frecuentes en riesgo.
    looks_mathy = any(sym in text for sym in
                      ("VaR", "sigma", "\\sum", "sqrt", "Sigma", "correlation"))
    if looks_mathy and not has_latex:
        print("[WARN] El documento parece matematico pero el MD no tiene LaTeX. "
              "Revisa que -f/-t esten activos y mineru>=2.0.3.", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description="MinerU batch -> Markdown (fidelidad math)")
    ap.add_argument("input", type=Path, help="PDF o carpeta de PDFs")
    ap.add_argument("-o", "--output", type=Path, default=Path("./mineru_out"))
    ap.add_argument("-l", "--lang", default="es")
    ap.add_argument("-d", "--device", default="cuda", choices=["cuda", "cpu"])
    args = ap.parse_args()

    pdfs = ([args.input] if args.input.is_file()
            else sorted(args.input.glob("*.pdf")))
    if not pdfs:
        sys.exit("No se encontraron PDFs.")

    for pdf in pdfs:
        try:
            md = run_one(pdf, args.output, args.lang, args.device)
            print(f"[ok] {pdf.name} -> {md}")
        except subprocess.CalledProcessError as e:
            print(f"[fail] {pdf.name}: MinerU exit {e.returncode}", file=sys.stderr)


if __name__ == "__main__":
    main()
