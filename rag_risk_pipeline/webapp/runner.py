"""
runner.py
Orquestacion del pipeline para la web, con callbacks de progreso.

Diseno defensivo:
  - Imports pesados (MinerU, olmOCR, FlagEmbedding, qdrant) son PEREZOSOS.
    Asi el servidor arranca aunque falte GPU o alguna libreria, y el modo
    'demo' funciona sin nada de eso (util para probar la UI localmente).
  - Cada etapa reporta progreso via callback -> la UI muestra el estado real.
"""

from __future__ import annotations
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

PIPELINE_DIR = Path(__file__).resolve().parent.parent / "pipeline"
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "chunk_metadata.schema.json"
sys.path.insert(0, str(PIPELINE_DIR))

ProgressCB = Callable[[str, int, str], None]  # (stage, percent, message)


def _doc_id(pdf: Path) -> str:
    return hashlib.sha256(pdf.read_bytes()).hexdigest()[:16]


def _fallback_token_counter(text: str) -> int:
    return max(len(text.split()), 1)


def _get_embedder():
    """Devuelve (encode_fn, token_counter). Usa bge-m3 si esta; si no, un
    embedding hash determinista (SOLO para demo/pruebas de UI, no produccion)."""
    try:
        from FlagEmbedding import BGEM3FlagModel
        model = BGEM3FlagModel("BAAI/bge-m3", use_fp16=True)
        tok = lambda t: len(model.tokenizer.encode(t, add_special_tokens=False))
        encode = lambda texts: [v.tolist() for v in
                                model.encode(texts, batch_size=12, max_length=8192)["dense_vecs"]]
        return encode, tok, 1024, "bge-m3"
    except Exception:
        import struct
        def fake_encode(texts):
            vecs = []
            for t in texts:
                h = hashlib.sha256(t.encode()).digest()
                # expandir a 1024 floats deterministas
                raw = (h * 32)[:4096]
                vecs.append([struct.unpack("f", raw[i:i+4])[0] % 1.0
                             for i in range(0, 4096, 4)])
            return vecs
        return fake_encode, _fallback_token_counter, 1024, "hash-demo(NO-PROD)"


def run_job(pdf_path: Path, meta: dict, workdir: Path,
            progress: ProgressCB, demo: bool = False,
            qdrant_url: str | None = None) -> dict:
    """Ejecuta el pipeline completo para un PDF. Devuelve resumen del resultado."""
    import jsonschema
    from chunking import parse_markdown, chunk_blocks, enrich

    workdir.mkdir(parents=True, exist_ok=True)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    # --- 1. Extraccion MinerU ------------------------------------------
    progress("extract", 10, "Ejecutando MinerU (PDF -> Markdown)...")
    if demo:
        mineru_md = _DEMO_MD
        progress("extract", 30, "Modo demo: usando Markdown de ejemplo.")
    else:
        import run_mineru
        md_path = run_mineru.run_one(pdf_path, workdir / "mineru",
                                     meta["lang"], meta.get("device", "cuda"))
        mineru_md = md_path.read_text(encoding="utf-8", errors="ignore")
        progress("extract", 30, "Markdown extraido con fidelidad LaTeX.")

    # --- 2. Validacion olmOCR ------------------------------------------
    if demo or meta.get("skip_olmocr"):
        validation = {"status": "not_validated", "text_similarity": 0.0, "math_status": "n_a"}
        progress("validate", 45, "Validacion olmOCR omitida.")
    else:
        progress("validate", 40, "Ejecutando olmOCR (validacion optica)...")
        import validate_olmocr as vo
        olmocr_md = vo.run_olmocr(pdf_path, workdir / "olmocr")
        v = vo.validate(mineru_md, olmocr_md, "allenai/olmOCR-2-7B-1025-FP8")
        validation = {"status": v.status, "text_similarity": v.text_similarity,
                      "math_status": v.math_status, "olmocr_model": v.olmocr_model}
        progress("validate", 55, f"Validacion: {v.status} (sim={v.text_similarity}).")

    # --- 3. Chunking ----------------------------------------------------
    progress("chunk", 60, "Cargando embedder y segmentando...")
    encode, tok, dim, embed_name = _get_embedder()
    blocks = parse_markdown(mineru_md)
    chunks = chunk_blocks(blocks, tok, target_tokens=512, max_tokens=768)

    doc_meta = {
        "doc_id": _doc_id(pdf_path),
        "source_file": pdf_path.name,
        "risk_type": meta["risk_type"],
        "source_type": meta["source_type"],
        "lang": meta["lang"],
        "validation": validation,
        "token_counter": tok,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }
    payloads = [enrich(c, doc_meta) for c in chunks]
    progress("chunk", 75, f"{len(payloads)} chunks generados.")

    # --- 4. Validacion de schema ---------------------------------------
    for p in payloads:
        jsonschema.validate(p, schema)
    progress("schema", 82, "Todos los chunks conformes al JSON Schema.")

    payloads_file = workdir / f"{doc_meta['doc_id']}_payloads.json"
    payloads_file.write_text(json.dumps(payloads, indent=2, ensure_ascii=False))

    # --- 5. Ingesta a Qdrant -------------------------------------------
    ingested = 0
    if qdrant_url:
        progress("ingest", 88, "Insertando en Qdrant...")
        ingested = _ingest_qdrant(payloads, qdrant_url, encode, dim, skip_flagged=True)
        progress("ingest", 98, f"{ingested} chunks insertados en Qdrant.")
    else:
        progress("ingest", 98, "Sin Qdrant URL: payloads guardados a disco.")

    intensities = {}
    for p in payloads:
        intensities[p["math_intensity"]] = intensities.get(p["math_intensity"], 0) + 1

    result = {
        "doc_id": doc_meta["doc_id"],
        "source_file": pdf_path.name,
        "n_chunks": len(payloads),
        "validation_status": validation["status"],
        "text_similarity": validation.get("text_similarity"),
        "math_status": validation.get("math_status"),
        "math_intensity_dist": intensities,
        "embedder": embed_name,
        "ingested_to_qdrant": ingested,
        "payloads_file": str(payloads_file),
    }
    progress("done", 100, "Completado.")
    return result


def _ingest_qdrant(payloads, url, encode, dim, skip_flagged=True) -> int:
    from qdrant_client import QdrantClient
    from qdrant_client.models import (Distance, VectorParams, PointStruct,
                                      PayloadSchemaType)
    COLLECTION = "risk_rag"
    client = QdrantClient(url=url)
    names = [c.name for c in client.get_collections().collections]
    if COLLECTION not in names:
        client.create_collection(COLLECTION,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE))
        for field in ("risk_type", "source_type", "math_intensity", "doc_id"):
            client.create_payload_index(COLLECTION, field, PayloadSchemaType.KEYWORD)
    keep = [p for p in payloads
            if not (skip_flagged and p["validation"]["status"] == "flagged_manual_review")]
    if not keep:
        return 0
    vecs = encode([p["text"] for p in keep])
    points = [PointStruct(id=p["chunk_id"], vector=v, payload=p)
              for p, v in zip(keep, vecs)]
    client.upsert(COLLECTION, points=points)
    return len(points)


_DEMO_MD = """# Capitulo 3 Riesgo de Mercado

## 3.1 Introduccion cualitativa

El riesgo de mercado surge de movimientos adversos en precios. Basilea define
categorias cualitativas de bajo contenido matematico.

## 3.2 VaR Parametrico

El VaR parametrico al nivel de confianza $\\alpha$ se define como:

$$ \\mathrm{VaR}_{\\alpha} = \\mu + \\sigma \\cdot z_{\\alpha} \\sqrt{h} $$

donde $\\sigma$ es la volatilidad y la matriz $\\Sigma$ agrega el riesgo:
$\\sigma_p = \\sqrt{w^\\top \\Sigma w}$.
"""
