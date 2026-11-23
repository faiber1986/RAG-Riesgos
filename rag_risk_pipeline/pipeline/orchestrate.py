"""
orchestrate.py
Pipeline end-to-end para UN documento:
  PDF --MinerU--> MD --olmOCR validation--> chunking --> payloads --> Qdrant

Uso:
  python orchestrate.py doc.pdf \
      --risk-type market --source-type textbook --lang es \
      --qdrant-url http://localhost:6333

Cada paso valida contra el JSON Schema antes de continuar.
"""

from __future__ import annotations
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema

import run_mineru
import validate_olmocr as vo
from chunking import parse_markdown, chunk_blocks, enrich
from ingest_qdrant import (get_model, ensure_collection, ingest,
                           token_counter_factory)
from qdrant_client import QdrantClient

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "chunk_metadata.schema.json"


def doc_id_of(pdf: Path) -> str:
    return hashlib.sha256(pdf.read_bytes()).hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--risk-type", required=True,
                    choices=["market", "credit", "liquidity", "operational",
                             "alm", "counterparty", "legal", "generic_rm"])
    ap.add_argument("--source-type", required=True,
                    choices=["regulation", "academic_paper", "technical_doc",
                             "textbook", "corporate_report"])
    ap.add_argument("--lang", default="es", choices=["es", "en"])
    ap.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    ap.add_argument("--out", type=Path, default=Path("./work"))
    ap.add_argument("--qdrant-url", default=None,
                    help="Si se omite, solo genera payloads.json sin ingestar.")
    ap.add_argument("--skip-olmocr", action="store_true",
                    help="Saltar validacion (dev/CPU).")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    # 1. MinerU
    md_path = run_mineru.run_one(args.pdf, args.out / "mineru", args.lang, args.device)
    mineru_md = md_path.read_text(encoding="utf-8", errors="ignore")

    # 2. Validacion olmOCR (a nivel documento en este MVP; escalable a bloque)
    if args.skip_olmocr:
        validation = {"status": "not_validated", "text_similarity": 0.0, "math_status": "n_a"}
    else:
        olmocr_md = vo.run_olmocr(args.pdf, args.out / "olmocr")
        v = vo.validate(mineru_md, olmocr_md, "allenai/olmOCR-2-7B-1025-FP8")
        validation = {"status": v.status, "text_similarity": v.text_similarity,
                      "math_status": v.math_status, "olmocr_model": v.olmocr_model}

    # 3. Chunking
    model = get_model()
    tok = token_counter_factory(model)
    blocks = parse_markdown(mineru_md)
    chunks = chunk_blocks(blocks, tok, target_tokens=512, max_tokens=768)

    doc_meta = {
        "doc_id": doc_id_of(args.pdf),
        "source_file": args.pdf.name,
        "risk_type": args.risk_type,
        "source_type": args.source_type,
        "lang": args.lang,
        "validation": validation,
        "token_counter": tok,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }

    payloads = [enrich(c, doc_meta) for c in chunks]

    # 4. Validar contra JSON Schema (falla rapido si un chunk no cumple)
    for p in payloads:
        jsonschema.validate(p, schema)

    out_json = args.out / f"{doc_meta['doc_id']}_payloads.json"
    out_json.write_text(json.dumps(payloads, indent=2, ensure_ascii=False))
    print(f"{len(payloads)} chunks validados -> {out_json}")
    print(f"Estado validacion documento: {validation['status']}")

    # 5. Ingesta opcional
    if args.qdrant_url:
        client = QdrantClient(url=args.qdrant_url)
        ensure_collection(client)
        ingest(payloads, client, model)


if __name__ == "__main__":
    main()
