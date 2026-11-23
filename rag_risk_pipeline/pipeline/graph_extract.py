"""Extracción del grafo vía Batch, con caché por contenido (T023, AD-9/11, FR-8).

Orquesta la extracción restringida por ontología:
  1. Particiona los chunks en **cacheados** (clave = sha256(texto‖modelo‖onto))
     vs **por extraer** — reejecutar solo cuesta el delta (FR-4).
  2. Envía los pendientes en Batch vía el puerto Extractor.
  3. `collect()` devuelve resultados normalizados por `custom_id` (unión
     etiquetada ya ramificada en el adaptador); los fallos se contabilizan.
  4. Persiste cada resultado en la caché **al llegar** (reanudación sin
     re-facturar, AD-11) y valida contra `graph_node/edge.schema.json` (segundo
     cinturón, principio III).
  5. Construye Entidades y Aristas con **procedencia obligatoria** (principio II)
     y ancla cada Entidad a su Chunk con `DEFINED_IN` (FR-5). Las `Formula` se
     deduplican por forma canónica (FR-8).

La orquestación no importa infraestructura: recibe Extractor y Cache (puertos).
"""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema

from domain.cache_key import cache_key
from domain.contracts import Edge, Entity

# latex_utils es un módulo plano del pipeline reutilizado.
try:
    from latex_utils import canonicalize_latex
except ImportError:  # cuando se importa como paquete
    from .latex_utils import canonicalize_latex  # type: ignore

_SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schema"
_NODE_SCHEMA = json.loads((_SCHEMA_DIR / "graph_node.schema.json").read_text(encoding="utf-8"))
_EDGE_SCHEMA = json.loads((_SCHEMA_DIR / "graph_edge.schema.json").read_text(encoding="utf-8"))


def _entity_from_raw(raw: dict) -> Entity:
    """Construye una Entidad validada; canonicaliza la Formula (FR-8)."""
    data = dict(raw)
    if data.get("type") == "Formula":
        latex = data.get("canonical_latex") or data.get("canonical_name") or ""
        data["canonical_latex"] = canonicalize_latex(latex)
        data.setdefault("canonicalization", "symbolic")
    jsonschema.validate(data, _NODE_SCHEMA)          # segundo cinturón (principio III)
    return Entity(
        type=data["type"],
        canonical_name=data["canonical_name"],
        risk_types=tuple(data["risk_types"]),
        primary_risk_type=data.get("primary_risk_type"),
        aliases=tuple(data.get("aliases", ())),
        canonical_latex=data.get("canonical_latex"),
        canonicalization=data.get("canonicalization"),
    )


def parse_extraction(raw: dict, chunk_id: str, doc_id: str) -> tuple[list[Entity], list[Edge]]:
    """Convierte la salida JSON del LLM en Entidades y Aristas con procedencia.

    Genera además una arista `DEFINED_IN` por Entidad (ancla a su Chunk, FR-5).
    Una entidad o arista inválida (p.ej. `canonical_name` vacío) se **descarta**,
    no tumba el chunk: el segundo cinturón filtra basura, no aborta.
    """
    entities: list[Entity] = []
    for e in raw.get("entities", []):
        try:
            entities.append(_entity_from_raw(e))       # valida contra graph_node
        except (jsonschema.ValidationError, ValueError, KeyError):
            continue                                    # entidad malformada -> se descarta

    edges: list[Edge] = []
    for e in raw.get("edges", []):
        try:
            edge_dict = {
                "type": e["type"], "source": e["source"], "target": e["target"],
                "chunk_id": chunk_id, "doc_id": doc_id,
            }
            if "confidence" in e:
                edge_dict["confidence"] = e["confidence"]
            jsonschema.validate(edge_dict, _EDGE_SCHEMA)  # segundo cinturón (principio II)
            edges.append(Edge(**edge_dict))
        except (jsonschema.ValidationError, ValueError, KeyError):
            continue

    # Ancla de procedencia: cada Entidad -> su Chunk (todas llevan canonical_name).
    for ent in entities:
        anchor = {"type": "DEFINED_IN", "source": ent.canonical_name,
                  "target": chunk_id, "chunk_id": chunk_id, "doc_id": doc_id}
        try:
            jsonschema.validate(anchor, _EDGE_SCHEMA)
            edges.append(Edge(**anchor))
        except (jsonschema.ValidationError, ValueError, KeyError):
            continue

    return entities, edges


def extract_graph(chunks: list[dict], extractor, cache, settings, doc_id: str,
                  ontology_fp: str, poll=None, batch_id_path=None) -> dict:
    """Extrae el grafo de una lista de chunks clasificados.

    `chunks`: dicts con `chunk_id`, `text`, `math_intensity`. `extractor`/`cache`
    son puertos. `poll(batch_id)->None` espera a que el lote termine (inyectable
    para tests). Devuelve {entities, edges, stats}.
    """
    to_extract: list[dict] = []
    cached_raw: dict[str, dict] = {}

    for c in chunks:
        model = settings.model_for(c["math_intensity"])
        key = cache_key(c["text"], model, ontology_fp)
        hit = cache.get(key)
        if hit is not None:
            cached_raw[c["chunk_id"]] = hit
        else:
            to_extract.append({**c, "_cache_key": key})

    failures: dict[str, str] = {}
    fresh_raw: dict[str, dict] = {}

    if to_extract:
        # Reanudación del lote: si ya se envió uno para este doc (batch_id_path),
        # se reanuda ese lote en vez de enviar otro -> evita doble facturación.
        batch_id = None
        if batch_id_path is not None and Path(batch_id_path).exists():
            batch_id = Path(batch_id_path).read_text(encoding="utf-8").strip() or None
        if batch_id is None:
            requests = extractor.build_requests(to_extract)
            batch_id = extractor.submit(requests)
            if batch_id_path is not None:
                Path(batch_id_path).write_text(batch_id, encoding="utf-8")
        if poll is not None:
            poll(batch_id)
        results = extractor.collect(batch_id)
        key_by_id = {c["chunk_id"]: c["_cache_key"] for c in to_extract}
        for cid, res in results.items():
            if res.get("status") == "succeeded" and res.get("output") is not None:
                fresh_raw[cid] = res["output"]
                cache.put(key_by_id[cid], res["output"])   # persiste al llegar (AD-11)
            else:
                failures[cid] = res.get("error") or res.get("status") or "unknown"
        # Resultados recolectados y cacheados: el batch_id ya no hace falta.
        if batch_id_path is not None and Path(batch_id_path).exists():
            Path(batch_id_path).unlink()

    all_raw = {**cached_raw, **fresh_raw}
    entities: list[Entity] = []
    edges: list[Edge] = []
    for cid, raw in all_raw.items():
        ents, eds = parse_extraction(raw, cid, doc_id)
        entities.extend(ents)
        edges.extend(eds)

    return {
        "entities": entities,
        "edges": edges,
        "stats": {
            "chunks": len(chunks),
            "cached": len(cached_raw),
            "extracted": len(fresh_raw),
            "failed": len(failures),
            "failures": failures,
        },
    }
