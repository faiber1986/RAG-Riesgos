"""pagemap: content_list.json de MinerU -> stream de bloques paginados (T019, AD-6, FR-21).

Hallazgo empírico U1 (Merton, 2026-07-12): el `content_list.json` **no trae
offsets de carácter**; cada bloque lleva `page_idx` (int, 0-based) y `bbox`
(píxeles). Por tanto la página se deriva **del `page_idx` por bloque** —el dato
que MinerU garantiza— no de un mapeo de offsets. `pagemap` es el único módulo
que entiende el formato de MinerU; `chunking` consume su salida ya paginada.

Principio IV: si un bloque no trae `page_idx`, la ingesta **aborta**; jamás cae
a `page=1` en silencio. Las páginas se emiten 1-based (el schema exige >=1).
"""
from __future__ import annotations

import json
from pathlib import Path

# Tipos de MinerU que no aportan texto para el chunking (se descartan).
_SKIP_EMPTY_TYPES = {"image", "aside_text"}


def _block_text(b: dict) -> str:
    """Extrae el texto usable de un bloque MinerU, según su forma."""
    if b.get("list_items"):
        items = b["list_items"]
        return "\n".join(str(x) for x in items).strip()
    if b.get("type") == "table":
        return (b.get("table_body") or b.get("content") or "").strip()
    return (b.get("text") or b.get("content") or "").strip()


def _block_kind(b: dict) -> str:
    """Traduce el tipo de MinerU al vocabulario de bloques del chunker."""
    if b.get("list_items"):
        return "list"
    t = b.get("type")
    if t == "equation":
        return "equation"
    if t == "table":
        return "table"
    if t == "text" and b.get("text_level"):
        return "heading"
    return "paragraph"


def build_page_index(content_list: list[dict]) -> list[dict]:
    """Normaliza el content_list.json a un stream de bloques paginados.

    Cada bloque de salida: {index, kind, text, page, level?, text_format?}.
    Aborta si algún bloque carece de `page_idx` (AD-6, principio IV).
    """
    out: list[dict] = []
    for i, b in enumerate(content_list):
        if not isinstance(b, dict):
            raise ValueError(f"Bloque {i} no es objeto: {type(b).__name__}")
        if "page_idx" not in b or not isinstance(b["page_idx"], int):
            raise ValueError(
                f"Bloque {i} sin `page_idx` entero (tipo={b.get('type')!r}). "
                "La paginación no se puede derivar; abortando (principio IV)."
            )
        text = _block_text(b)
        kind = _block_kind(b)
        # Bloques sin texto que no aportan estructura -> se descartan.
        if not text and (kind != "table") and b.get("type") in _SKIP_EMPTY_TYPES:
            continue
        if not text and kind != "table":
            continue
        entry = {
            "index": i,
            "kind": kind,
            "text": text,
            "page": b["page_idx"] + 1,   # 0-based -> 1-based (schema exige >=1)
        }
        if b.get("text_level"):
            entry["level"] = int(b["text_level"])
        if b.get("text_format"):
            entry["text_format"] = b["text_format"]
        out.append(entry)

    if not out:
        raise ValueError("El content_list.json no produjo ningún bloque con texto.")
    return out


def n_pages(page_index: list[dict]) -> int:
    return max((e["page"] for e in page_index), default=0)


def page_coverage(page_index: list[dict]) -> set[int]:
    """Conjunto de páginas realmente cubiertas (para verificar que no hay huecos)."""
    return {e["page"] for e in page_index}


def load_content_list(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError(f"content_list.json debe ser una lista; es {type(data).__name__}")
    return data


def write_page_index(page_index: list[dict], path: str | Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(page_index, fh, ensure_ascii=False, indent=2)


def run(content_list_path: str | Path, out_path: str | Path) -> list[dict]:
    """content_list.json -> page_index.json. Devuelve el stream para encadenar."""
    pi = build_page_index(load_content_list(content_list_path))
    write_page_index(pi, out_path)
    return pi
