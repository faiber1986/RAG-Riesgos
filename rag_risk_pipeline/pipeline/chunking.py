"""
chunking.py
Segmentacion consciente de estructura y metadatos.

Reglas (segun requerimiento de arquitectura):
  1. NO cortar por N caracteres a ciegas.
  2. Respetar limites conceptuales: no partir una ecuacion block, ni una
     tabla, ni la mitad de un parrafo.
  3. Heredar section_path (jerarquia de encabezados) del documento padre.
  4. Calcular math_intensity DINAMICAMENTE por chunk (no heredarlo del doc).

Estrategia: parseo del Markdown en bloques atomicos (heading / parrafo /
ecuacion block / tabla / lista) -> empaquetado greedy hasta target_tokens
respetando limites -> nunca se divide un bloque atomico salvo parrafos muy
largos, que se dividen por frase.
"""

from __future__ import annotations
import re
import uuid
from dataclasses import dataclass, field
from typing import Callable

from latex_utils import profile_text

# doc_id namespace para uuid5 deterministas
_NS = uuid.UUID("6f0d1b2c-4a5e-4c6d-8e9f-0a1b2c3d4e5f")


@dataclass
class Block:
    kind: str          # heading | paragraph | equation | table | list | code
    text: str
    level: int = 0     # solo headings
    page: int = 1


@dataclass
class Chunk:
    text: str
    section_path: list[str]
    page_start: int
    page_end: int
    index: int
    has_table: bool = False
    meta: dict = field(default_factory=dict)


# --- 1. Parseo de Markdown en bloques atomicos ---------------------------
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BLOCK_EQ = re.compile(r"^\$\$.*?\$\$$", re.DOTALL)
_HTML_TABLE = re.compile(r"<table.*?</table>", re.DOTALL | re.IGNORECASE)


def blocks_from_page_index(page_index: list[dict]) -> list[Block]:
    """Construye bloques del chunker desde la salida de `pagemap` (AD-6, T020).

    La página viene ya resuelta por `pagemap` (page_idx de MinerU -> 1-based),
    en vez de marcadores `<!-- page: N -->` que MinerU nunca inserta (FR-21).
    """
    return [
        Block(kind=e["kind"], text=e["text"], level=e.get("level", 0), page=e["page"])
        for e in page_index
    ]


def parse_markdown(md: str) -> list[Block]:
    """Convierte Markdown en bloques atómicos (heading/párrafo/ecuación/tabla).

    Ruta secundaria: el pipeline real pagina vía `blocks_from_page_index`
    (content_list.json de MinerU). Aquí no se derivan páginas —MinerU no inserta
    marcadores de página en el Markdown— así que `page` queda en su valor por
    defecto. Se conserva para pruebas de segmentación y usos sin content_list.
    """
    blocks: list[Block] = []
    page = 1

    # Aislar tablas HTML como bloques indivisibles.
    parts = _split_keeping(_HTML_TABLE, md)
    for part, is_table in parts:
        if is_table:
            blocks.append(Block("table", part.strip(), page=page))
            continue
        # Procesar linea a linea el texto no-tabla.
        buffer: list[str] = []

        def flush_paragraph():
            nonlocal buffer
            if buffer:
                txt = "\n".join(buffer).strip()
                if txt:
                    blocks.append(Block("paragraph", txt, page=page))
                buffer = []

        i = 0
        lines = part.split("\n")
        while i < len(lines):
            line = lines[i]
            h = _HEADING.match(line)
            if h:
                flush_paragraph()
                blocks.append(Block("heading", h.group(2).strip(),
                                    level=len(h.group(1)), page=page))
                i += 1
                continue
            if line.strip().startswith("$$"):
                flush_paragraph()
                eq_lines = [line]
                # acumular hasta cerrar $$ (puede ser multilinea)
                if line.count("$$") < 2:
                    i += 1
                    while i < len(lines) and "$$" not in lines[i]:
                        eq_lines.append(lines[i]); i += 1
                    if i < len(lines):
                        eq_lines.append(lines[i])
                blocks.append(Block("equation", "\n".join(eq_lines).strip(), page=page))
                i += 1
                continue
            if line.strip().startswith(("|", "- ", "* ", "1.")):
                buffer.append(line)  # tablas markdown / listas van con parrafo contiguo
                i += 1
                continue
            if line.strip() == "":
                flush_paragraph()
                i += 1
                continue
            buffer.append(line)
            i += 1
        flush_paragraph()
    return blocks


def _split_keeping(pattern: re.Pattern, text: str):
    """Divide text conservando los matches, devolviendo (fragmento, is_match)."""
    out, last = [], 0
    for m in pattern.finditer(text):
        if m.start() > last:
            out.append((text[last:m.start()], False))
        out.append((m.group(0), True))
        last = m.end()
    if last < len(text):
        out.append((text[last:], False))
    return out


# --- 2. Empaquetado greedy respetando limites ----------------------------
def chunk_blocks(
    blocks: list[Block],
    token_counter: Callable[[str], int],
    target_tokens: int = 512,
    max_tokens: int = 768,
    overlap_sentences: int = 1,
) -> list[Chunk]:
    """Empaqueta bloques en chunks sin romper ecuaciones ni tablas."""
    chunks: list[Chunk] = []
    section_path: list[str] = []
    cur: list[Block] = []
    cur_tokens = 0
    idx = 0

    def heading_path_update(b: Block):
        # Mantener la ruta jerarquica segun nivel de heading.
        while len(section_path) >= b.level:
            section_path.pop()
        section_path.append(b.text)

    def emit():
        nonlocal cur, cur_tokens, idx
        if not cur:
            return
        text = "\n\n".join(b.text for b in cur).strip()
        if not text:
            cur, cur_tokens = [], 0
            return
        pages = [b.page for b in cur]
        chunks.append(Chunk(
            text=text,
            section_path=list(section_path),
            page_start=min(pages),
            page_end=max(pages),
            index=idx,
            has_table=any(b.kind == "table" for b in cur),
        ))
        idx += 1
        cur, cur_tokens = [], 0

    for b in blocks:
        if b.kind == "heading":
            # Un heading nuevo cierra el chunk actual (limite conceptual fuerte).
            emit()
            heading_path_update(b)
            # El heading se incluye como contexto al inicio del siguiente chunk.
            cur.append(b)
            cur_tokens += token_counter(b.text)
            continue

        btok = token_counter(b.text)

        # Bloques indivisibles que exceden el maximo -> chunk propio.
        if b.kind in ("equation", "table") and btok > max_tokens:
            emit()
            cur = [b]; cur_tokens = btok
            emit()
            continue

        # Parrafo demasiado largo -> dividir por frase (unico caso de division interna).
        if b.kind == "paragraph" and btok > max_tokens:
            emit()
            for sub in _split_paragraph(b.text, token_counter, max_tokens):
                chunks.append(Chunk(sub, list(section_path), b.page, b.page, idx))
                idx += 1
            continue

        if cur_tokens + btok > target_tokens and cur_tokens > 0:
            # No partir ecuacion/tabla: cerramos antes de anexarla.
            emit()
        cur.append(b)
        cur_tokens += btok

    emit()
    return chunks


_SENT = re.compile(r"(?<=[\.\?\!])\s+")


def _split_paragraph(text: str, token_counter, max_tokens: int) -> list[str]:
    sents = _SENT.split(text)
    out, buf, tok = [], [], 0
    for s in sents:
        t = token_counter(s)
        if tok + t > max_tokens and buf:
            out.append(" ".join(buf)); buf, tok = [], 0
        buf.append(s); tok += t
    if buf:
        out.append(" ".join(buf))
    return out


# --- 3. Enriquecimiento con metadatos por chunk --------------------------
def enrich(chunk: Chunk, doc_meta: dict) -> dict:
    """Construye el payload PARCIAL del chunk (contrato chunk_partial, AD-3).

    Ya NO escribe `risk_type`: el aislamiento es por contenido y los
    `risk_types[]` los mint la etapa `classify` después (FR-22). math_intensity
    y latex_density se calculan por-chunk aquí.
    """
    prof = profile_text(chunk.text)
    chunk_uuid = str(uuid.uuid5(_NS, f"{doc_meta['doc_id']}::{chunk.index}"))
    return {
        "chunk_id": chunk_uuid,
        "doc_id": doc_meta["doc_id"],
        "source_file": doc_meta["source_file"],
        "source_type": doc_meta["source_type"],
        "math_intensity": prof.math_intensity,
        "text": chunk.text,
        "token_count": doc_meta["token_counter"](chunk.text),
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "section_path": chunk.section_path,
        "latex_density": prof.latex_density,
        "n_equations": prof.n_equations,
        "has_table": chunk.has_table,
        "validation": doc_meta.get("validation",
                                   {"status": "not_validated",
                                    "text_similarity": 0.0,
                                    "math_status": "n_a"}),
        "lang": doc_meta.get("lang", "es"),
        "ingested_at": doc_meta["ingested_at"],
    }
