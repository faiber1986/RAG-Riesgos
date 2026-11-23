"""Orquestador de ingesta de un documento con compuerta de coste (T026, US1/US3).

Encadena las etapas puras sobre los artefactos de un documento:

    content_list.json ─pagemap→ page_index ─chunking→ chunks (parciales)
      ─classify→ chunks (risk_types) ─cost_gate→ [confirmación]
      ─graph_extract→ grafo ─→ upsert Neo4j
                             └─ embed + upsert Qdrant

`--dry-run` corre **offline** (pagemap→chunking→proyección de coste) y se detiene
antes de tocar embeddings o la API: cero gasto (principio V), y ni siquiera pide
clave. El run completo requiere Neo4j+Qdrant vivos y la clave del proveedor de
LLM que elija `LLM_PROVIDER` en el `.env`.

Uso:
    python -m pipeline.run_all --doc <artifacts/DIR> --dry-run
    python -m pipeline.run_all --doc <artifacts/DIR> [--yes]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

import pagemap
from chunking import blocks_from_page_index, chunk_blocks, enrich
import cost_gate as cg


def _schema_path() -> Path:
    """Esquema de extracción del grafo (contrato de la salida estructurada)."""
    return (_PKG.parent / "specs" / "001-graphrag-riesgos-financieros" /
            "contracts" / "graph_extraction.schema.json")


def _word_counter(text: str) -> int:
    return max(len(text.split()), 1)


def _offline_token_counter():
    """Contador de tokens para el dry-run que usa el tokenizer REAL de bge-m3
    (solo el tokenizer, sin torch ni el modelo: carga rápido y offline). Así el
    troceado del dry-run coincide con el de la ingesta real -> mismo nº de chunks,
    misma distribución de math_intensity, misma proyección. Cae a chars/4 si el
    tokenizer no está en caché.
    """
    try:
        from transformers import AutoTokenizer
        try:
            tk = AutoTokenizer.from_pretrained("BAAI/bge-m3", local_files_only=True)
        except Exception:
            # No está en caché (p.ej. Colab fresco): descarga solo el tokenizer.
            tk = AutoTokenizer.from_pretrained("BAAI/bge-m3")
        return (lambda t: max(1, len(tk.encode(t, add_special_tokens=False))),
                "bge-m3 tokenizer")
    except Exception:
        return (lambda t: max(1, len(t) // 4)), "chars/4 (fallback)"


def build_partial_chunks(artifacts_dir: Path, token_counter=_word_counter) -> tuple[list[dict], dict]:
    """pagemap + chunking -> payloads parciales (sin risk_types). Offline.

    Cachea los payloads en `partial.json` para que los reanudes no re-troceen ni
    re-perfilen (acelera el arranque de las corridas de embedding reanudadas).
    """
    meta = json.loads((artifacts_dir / "meta.json").read_text(encoding="utf-8"))
    cache = artifacts_dir / "partial.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8")), meta

    content_list = pagemap.load_content_list(artifacts_dir / "content_list.json")
    page_index = pagemap.build_page_index(content_list)
    blocks = blocks_from_page_index(page_index)
    chunks = chunk_blocks(blocks, token_counter)
    doc_meta = {
        "doc_id": meta["doc_id"],
        "source_file": meta["source_file"],
        "source_type": meta.get("source_type", "textbook"),
        "lang": "en",
        "token_counter": token_counter,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }
    payloads = [enrich(c, doc_meta) for c in chunks]
    cache.write_text(json.dumps(payloads, ensure_ascii=False), encoding="utf-8")
    return payloads, meta


def dry_run(artifacts_dir: Path) -> dict:
    """Proyección de coste sin gasto: pagemap→chunking→cost_gate (offline).

    Usa un contador chars/4 (más cercano al tokenizer real de bge-m3 que el
    conteo por palabras), para que el nº de chunks y el coste no subestimen.
    """
    est, counter_name = _offline_token_counter()      # tokenizer bge-m3 real (o chars/4)
    payloads, meta = build_partial_chunks(artifacts_dir, est)
    # math_intensity ya está en cada payload (calculado por enrich).
    chunks_for_cost = [{"chunk_id": p["chunk_id"], "text": p["text"],
                        "math_intensity": p["math_intensity"],
                        "token_count": p["token_count"]} for p in payloads]

    from domain.config import Settings
    settings = Settings.load()
    # Estimación offline del prefijo de sistema REAL (ontología + few-shots + el
    # esquema, si el proveedor lo necesita en el prompt), para que cache_ok del
    # dry-run refleje si el caching se activará en vivo. Sin clave de API: el
    # dry-run no gasta ni exige credenciales.
    from domain.ontology import ontology_fingerprint
    from adapters.llm.prompt import build_system_text, estimate_tokens
    from adapters.cache.sqlite import SqliteCache
    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    system_tokens = estimate_tokens(build_system_text(settings, schema))

    # Consciente de la caché: no proyecta lo que ya se extrajo (T034).
    cache = SqliteCache(settings.cache_db_path)
    proj = cg.project_cost(chunks_for_cost, settings, est, system_tokens,
                           cache=cache, ontology_fp=ontology_fingerprint())
    print(f"\nDocumento: {meta['source_file']}  ({len(payloads)} chunks, "
          f"{meta.get('n_pages','?')} páginas)  [contador: {counter_name}]")
    try:
        cg.gate(proj, dry_run=True)
    except cg.CostGateAborted as e:
        print(f"\n[dry-run] {e}")
    return {"chunks": len(payloads), "projection": proj["total_usd"],
            "cache_ok": proj["cache_ok"]}


def prepare_chunks(artifacts_dir: Path, batch_size: int = 64,
                   max_length: int = 768) -> tuple[list[dict], list[list[float]], dict]:
    """Embebe (UNA vez, en lote) y clasifica los chunks, persistiendo
    incrementalmente a `prepared.jsonl` para ser REANUDABLE si el proceso se corta.

    El modelo bge-m3 se carga **solo si queda algo por embeber**: cuando ya está
    todo preparado (reanudación o fase de ingesta), no toca el modelo, evitando la
    carga de ~3 min y su presión de memoria. El vector se calcula una vez y se
    reutiliza para classify Y Qdrant. `max_length=768` basta para ~512 tokens.
    """
    # Trocear con el tokenizer de bge-m3 (mismo que el dry-run) para que los
    # chunk_id sean consistentes entre dry-run, Colab y local. Irrelevante si
    # partial.json ya está cacheado (se reusa).
    _counter, _ = _offline_token_counter()
    payloads, meta = build_partial_chunks(artifacts_dir, _counter)
    prepared = artifacts_dir / "prepared.jsonl"
    done: dict[str, dict] = {}
    if prepared.exists():
        for line in prepared.open(encoding="utf-8"):
            if line.strip():
                rec = json.loads(line)
                done[rec["chunk_id"]] = rec

    todo = [p for p in payloads if p["chunk_id"] not in done]
    if todo:
        from pipeline.classify import ZeroShotRiskClassifier
        from pipeline.ingest_qdrant import get_model
        model = get_model()

        def embed_small(texts):
            return [v.tolist() for v in
                    model.encode(texts, batch_size=6, max_length=max_length)["dense_vecs"]]

        clf = ZeroShotRiskClassifier(embed_small)
        print(f"  [prepare] {len(done)} ya listos; embebiendo {len(todo)} chunks...", flush=True)
        with prepared.open("a", encoding="utf-8") as fh:
            for i in range(0, len(todo), batch_size):
                batch = todo[i:i + batch_size]
                vecs = model.encode([p["text"] for p in batch], batch_size=6,
                                    max_length=max_length)["dense_vecs"]
                for p, v in zip(batch, vecs):
                    rts, prim = clf.classify_vector(v)
                    p2 = dict(p); p2["risk_types"] = rts; p2["primary_risk_type"] = prim
                    rec = {"chunk_id": p["chunk_id"], "payload": p2,
                           "vector": [float(x) for x in v]}
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    done[p["chunk_id"]] = rec
                fh.flush()
                print(f"  [prepare] {min(i + batch_size, len(todo))}/{len(todo)}", flush=True)

    classified = [done[p["chunk_id"]]["payload"] for p in payloads]
    vectors = [done[p["chunk_id"]]["vector"] for p in payloads]
    return classified, vectors, meta


def full_run(artifacts_dir: Path, assume_yes: bool = False) -> dict:
    """Ingesta completa: requiere bge-m3, el proveedor de LLM, Neo4j y Qdrant vivos.

    Qué proveedor se usa lo dice `LLM_PROVIDER` en el `.env`; aquí no se nombra
    ninguno (la fábrica devuelve el extractor que satisfaga el puerto).
    """
    from qdrant_client import QdrantClient
    from neo4j import GraphDatabase

    from domain.config import Settings
    from domain.ontology import ontology_fingerprint
    from pipeline.graph_extract import extract_graph
    from adapters.llm.factory import build_extractor, build_poll
    from adapters.cache.sqlite import SqliteCache
    from adapters.neo4j.upsert import Neo4jGraphStore
    from adapters.qdrant.store import QdrantVectorStore
    from domain.contracts import Chunk

    settings = Settings.load()
    print(f"[llm] proveedor: {settings.provider.name}  "
          f"(high={settings.model_for('high')}, medium={settings.model_for('medium')}, "
          f"low={settings.model_for('low')})", flush=True)

    # 1-3. pagemap + chunking + embed(1 vez, en lote) + classify, REANUDABLE.
    # Carga bge-m3 solo si queda algo por embeber; si ya está preparado, no.
    classified, vectors, meta = prepare_chunks(artifacts_dir)
    doc_id = meta["doc_id"]

    # 4. compuerta de coste.
    schema = json.loads(_schema_path().read_text(encoding="utf-8"))
    extractor, chat = build_extractor(settings, schema)   # few-shots por defecto

    # Cuenta el prefijo de sistema REAL que se cachea. En Anthropic es la ÚNICA
    # llamada a count_tokens (gratuita); en los demás proveedores se estima
    # offline (contar cobrando en una compuerta anti-gasto sería absurdo).
    system_tokens = chat.count_tokens(extractor.system_text, settings.model_for("low"))
    cost_chunks = [{"chunk_id": c["chunk_id"], "text": c["text"],
                    "math_intensity": c["math_intensity"],
                    "token_count": c["token_count"]} for c in classified]
    cache = SqliteCache(settings.cache_db_path)
    onto_fp = ontology_fingerprint()
    # Proyección consciente de la caché: solo cobra lo que falta por extraer (T034).
    proj = cg.project_cost(cost_chunks, settings, system_tokens=system_tokens,
                           cache=cache, ontology_fp=onto_fp)
    cg.gate(proj, assume_yes=assume_yes)   # lanza CostGateAborted si no se confirma

    # 5. extracción del grafo (con caché de contenido + reanudación).
    # `poll` es None salvo en Anthropic: los proveedores sin Batch hacen el
    # trabajo dentro de submit(), no hay lote que esperar.
    result = extract_graph(cost_chunks, extractor, cache, settings, doc_id,
                           onto_fp, poll=build_poll(settings, chat),
                           batch_id_path=artifacts_dir / "batch_id.txt")

    # 6. upsert idempotente a Neo4j.
    driver = GraphDatabase.driver(settings.neo4j_uri,
                                  auth=(settings.neo4j_user, settings.neo4j_password.reveal()))
    gs = Neo4jGraphStore(driver)
    gs.apply_constraints()
    gs.upsert_entities(result["entities"])
    gs.upsert_edges(result["edges"])

    # 7. upsert a Qdrant REUTILIZANDO los vectores ya calculados (no re-embebe).
    vs = QdrantVectorStore(client=QdrantClient(url=settings.qdrant_url, timeout=120),
                           collection="riskrag", embed_fn=lambda t: [])
    vs.ensure_collection()
    chunk_objs = [Chunk(chunk_id=c["chunk_id"], doc_id=doc_id, source_file=meta["source_file"],
                        text=c["text"], page_start=c["page_start"], page_end=c["page_end"],
                        section_path=tuple(c["section_path"]), math_intensity=c["math_intensity"],
                        risk_types=tuple(c["risk_types"]), primary_risk_type=c["primary_risk_type"])
                  for c in classified]
    vs.upsert_chunks(chunk_objs, vectors)
    driver.close()

    return {"doc_id": doc_id, "chunks": len(classified), **result["stats"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Ingesta de un documento con compuerta de coste")
    ap.add_argument("--doc", required=True, type=Path, help="Directorio artifacts/{doc_id}/")
    ap.add_argument("--dry-run", action="store_true", help="Proyección de coste, cero gasto")
    ap.add_argument("--prepare-only", action="store_true",
                    help="Solo embeber+clasificar (reanudable), sin API ni gasto")
    ap.add_argument("--yes", action="store_true", help="No interactivo: confirma el gasto")
    args = ap.parse_args(argv)

    if not (args.doc / "content_list.json").exists():
        print(f"[error] no hay content_list.json en {args.doc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(json.dumps(dry_run(args.doc), ensure_ascii=False, indent=2))
        return 0

    if args.prepare_only:
        classified, vectors, meta = prepare_chunks(args.doc)
        print(json.dumps({"doc_id": meta["doc_id"], "prepared": len(classified)},
                         ensure_ascii=False, indent=2))
        return 0
    try:
        print(json.dumps(full_run(args.doc, assume_yes=args.yes), ensure_ascii=False, indent=2))
    except cg.CostGateAborted as e:
        print(f"[compuerta] {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
