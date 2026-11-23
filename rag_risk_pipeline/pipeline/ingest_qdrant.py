"""
ingest_qdrant.py
Ingesta de chunks validados en Qdrant con embeddings BAAI/bge-m3.

Aislamiento por metadatos:
  - Cada punto lleva el payload completo del JSON Schema.
  - Se crean PAYLOAD INDEXES sobre risk_type, source_type, math_intensity para
    que el filtrado sea O(log n) y no un scan. Sin indice, el metadata filtering
    "funciona" pero se degrada a escaneo lineal en colecciones grandes.
  - En consulta SIEMPRE se filtra por risk_type (aislamiento primario) para
    evitar contaminacion de contexto entre tipos de riesgo.
"""

from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, VectorParams, PointStruct, PayloadSchemaType,
    Filter, FieldCondition, MatchValue,
)
from FlagEmbedding import BGEM3FlagModel

COLLECTION = "risk_rag"
VECTOR_DIM = 1024  # bge-m3 dense


_MODEL = None


def get_model():
    """bge-m3, cargado una sola vez por proceso.

    Antes construia un modelo NUEVO en cada llamada. Al ingerir varios libros en
    una misma sesion (el caso del Colab en lote) eso son N cargas del modelo, con
    sus minutos y su presion de VRAM/RAM, para acabar con N copias identicas.
    """
    global _MODEL
    if _MODEL is None:
        # use_fp16 acelera en GPU; en CPU cae a fp32 automaticamente.
        _MODEL = BGEM3FlagModel("BAAI/bge-m3", use_fp16=True)
    return _MODEL


def embed(model, texts: list[str]) -> list[list[float]]:
    out = model.encode(texts, batch_size=12, max_length=8192)["dense_vecs"]
    return [v.tolist() for v in out]


def ensure_collection(client: QdrantClient):
    existing = [c.name for c in client.get_collections().collections]
    if COLLECTION in existing:
        return
    client.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=VECTOR_DIM, distance=Distance.COSINE),
    )
    # Indices de payload para metadata filtering rapido y estricto.
    for field in ("risk_type", "source_type", "math_intensity", "doc_id"):
        client.create_payload_index(
            collection_name=COLLECTION,
            field_name=field,
            field_schema=PayloadSchemaType.KEYWORD,
        )


def token_counter_factory(model):
    tok = model.tokenizer
    return lambda t: len(tok.encode(t, add_special_tokens=False))


def ingest(chunks_payloads: list[dict], client: QdrantClient, model, skip_flagged=True):
    points, texts, keep = [], [], []
    for p in chunks_payloads:
        if skip_flagged and p["validation"]["status"] == "flagged_manual_review":
            continue
        texts.append(p["text"])
        keep.append(p)
    if not texts:
        print("Nada que ingestar (todo marcado para revision?).")
        return
    vecs = embed(model, texts)
    for p, v in zip(keep, vecs):
        points.append(PointStruct(id=p["chunk_id"], vector=v, payload=p))
    client.upsert(collection_name=COLLECTION, points=points)
    print(f"Ingestados {len(points)} chunks (omitidos {len(chunks_payloads)-len(points)}).")


def search(client: QdrantClient, model, query: str, risk_type: str,
           source_type: str | None = None, top_k: int = 5):
    """Retrieval con aislamiento OBLIGATORIO por risk_type."""
    qvec = embed(model, [query])[0]
    must = [FieldCondition(key="risk_type", match=MatchValue(value=risk_type))]
    if source_type:
        must.append(FieldCondition(key="source_type", match=MatchValue(value=source_type)))
    return client.search(
        collection_name=COLLECTION,
        query_vector=qvec,
        query_filter=Filter(must=must),
        limit=top_k,
    )


def main():
    ap = argparse.ArgumentParser(description="Ingesta de chunks a Qdrant")
    ap.add_argument("payloads", type=Path, help="JSON con lista de payloads de chunk")
    ap.add_argument("--url", default="http://localhost:6333")
    ap.add_argument("--api-key", default=None)
    args = ap.parse_args()

    data = json.loads(args.payloads.read_text(encoding="utf-8"))
    client = QdrantClient(url=args.url, api_key=args.api_key)
    model = get_model()
    ensure_collection(client)
    ingest(data, client, model)


if __name__ == "__main__":
    main()
