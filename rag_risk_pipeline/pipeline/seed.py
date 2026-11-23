"""Siembra de la taxonomía determinista (T022, FR-6, FR-7, principios II/III).

Crea los 8 nodos `RiskType` y las 6 aristas cruzadas curadas con procedencia
**sentinela determinista** (`doc_id="seed"`, `chunk_id="seed::<uuid5>"`). Es
idempotente. El LLM nunca crea estos nodos ni estas aristas.

La construcción de las aristas es pura (testeable sin grafo); `seed_graph`
las aplica a través del puerto GraphStore.
"""
from __future__ import annotations

import uuid

from domain.contracts import Edge
from domain.ontology import RISK_TYPES, SeedEdge, load_seed_edges

# Namespace estable para los chunk_id sentinela de las aristas semilla.
_SEED_NS = uuid.UUID("5eed0000-0000-4000-8000-000000000000")
SEED_DOC_ID = "seed"


def sentinel_chunk_id(edge: SeedEdge) -> str:
    """chunk_id determinista y reproducible para una arista semilla."""
    stable = f"{edge.type}:{edge.source}->{edge.target}:{edge.mechanism}"
    return f"seed::{uuid.uuid5(_SEED_NS, stable)}"


def build_seed_edges(seeds_dir=None) -> list[Edge]:
    """Convierte las aristas del YAML en `Edge`s con procedencia sentinela."""
    out: list[Edge] = []
    for se in load_seed_edges(seeds_dir):
        out.append(
            Edge(
                type=se.type,
                source=se.source,
                target=se.target,
                chunk_id=sentinel_chunk_id(se),
                doc_id=SEED_DOC_ID,
                mechanism=se.mechanism,
                source_ref=se.source_ref,
                seeded=True,
            )
        )
    return out


def seed_graph(store, seeds_dir=None) -> dict:
    """Aplica la semilla a través del puerto. `store` debe exponer
    `seed_taxonomy(risk_type_names, seed_edges)`. Devuelve un resumen."""
    names = sorted(RISK_TYPES)
    edges = build_seed_edges(seeds_dir)
    store.seed_taxonomy(names, edges)
    return {"risk_types": len(names), "cross_edges": len(edges)}
