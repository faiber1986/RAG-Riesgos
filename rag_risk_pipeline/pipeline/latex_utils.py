"""
latex_utils.py
Deteccion, densidad y normalizacion estructural de LaTeX.

Punto clave de diseno: NO comparamos LaTeX con Levenshtein crudo. Dos cadenas
LaTeX equivalentes ($\\frac{a}{b}$ vs $\\dfrac{a}{b}$) pueden tener distancia
enorme siendo matematicamente identicas. Normalizamos a una forma canonica
antes de comparar, y como red final intentamos parseo simbolico con sympy.
"""

from __future__ import annotations
import re
from dataclasses import dataclass

# --- Patrones de expresiones LaTeX en Markdown de MinerU -----------------
# Block:  $$ ... $$   |   \[ ... \]
# Inline: $ ... $      |   \( ... \)
_BLOCK_RE = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]", re.DOTALL)
_INLINE_RE = re.compile(r"(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)|\\\((.+?)\\\)", re.DOTALL)

# Umbrales de math_intensity por densidad de caracteres LaTeX del chunk.
# Calibrados para libros/regulacion de riesgo: VaR parametrico, matrices de
# transicion -> high; taxonomias cualitativas de Basilea -> low.
HIGH_DENSITY = 0.18
MEDIUM_DENSITY = 0.04


@dataclass
class MathProfile:
    latex_density: float      # fraccion de caracteres dentro de expresiones LaTeX
    n_equations: int          # total inline + block
    n_block: int
    math_intensity: str       # high | medium | low


def _iter_matches(pattern: re.Pattern, text: str):
    for m in pattern.finditer(text):
        yield next(g for g in m.groups() if g is not None)


def extract_expressions(text: str) -> tuple[list[str], list[str]]:
    """Devuelve (block_expressions, inline_expressions)."""
    block = list(_iter_matches(_BLOCK_RE, text))
    # Quitar los bloques antes de buscar inline para no doblar conteo.
    text_wo_block = _BLOCK_RE.sub(" ", text)
    inline = list(_iter_matches(_INLINE_RE, text_wo_block))
    return block, inline


def profile_text(text: str) -> MathProfile:
    """Perfila la densidad matematica de un bloque de texto Markdown."""
    if not text:
        return MathProfile(0.0, 0, 0, "low")

    block, inline = extract_expressions(text)
    math_chars = sum(len(e) for e in block) + sum(len(e) for e in inline)
    density = math_chars / max(len(text), 1)
    n_eq = len(block) + len(inline)

    if density >= HIGH_DENSITY or len(block) >= 2:
        intensity = "high"
    elif density >= MEDIUM_DENSITY or n_eq >= 1:
        intensity = "medium"
    else:
        intensity = "low"

    return MathProfile(round(density, 4), n_eq, len(block), intensity)


# --- Normalizacion canonica de LaTeX para comparacion --------------------
_NORMALIZE_RULES = [
    (re.compile(r"\\left|\\right"), ""),
    (re.compile(r"\\dfrac|\\tfrac"), r"\\frac"),
    (re.compile(r"\\!|\\,|\\;|\\:|\\quad|\\qquad"), ""),
    (re.compile(r"\\mathrm|\\mathbf|\\mathit|\\text|\\operatorname"), ""),
    (re.compile(r"\{|\}"), ""),
    (re.compile(r"\s+"), ""),
]


def canonicalize_latex(expr: str) -> str:
    """Reduce una expresion LaTeX a forma canonica para comparar equivalencia
    superficial (ignora espaciado, envoltorios de estilo y variantes de frac)."""
    s = expr.strip()
    for pat, repl in _NORMALIZE_RULES:
        s = pat.sub(repl, s)
    return s.lower()


def latex_equivalent(a: str, b: str) -> bool:
    """Compara dos expresiones LaTeX. 1) forma canonica; 2) fallback simbolico
    con sympy si esta disponible. Devuelve True si son equivalentes."""
    if canonicalize_latex(a) == canonicalize_latex(b):
        return True
    try:
        from sympy import simplify
        from sympy.parsing.latex import parse_latex
        ea, eb = parse_latex(a), parse_latex(b)
        return simplify(ea - eb) == 0
    except Exception:
        # sympy/antlr no disponible o expresion no parseable -> no afirmamos equivalencia
        return False
