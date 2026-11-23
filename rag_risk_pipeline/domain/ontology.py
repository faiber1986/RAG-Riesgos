"""Ontología cerrada: la fuente de verdad de la taxonomía (T008, principio III).

La taxonomía la fija el proyecto, no el modelo. Este módulo declara el
vocabulario cerrado de tipos de riesgo, de nodo y de arista, y carga las
semillas deterministas. El LLM elige DENTRO de este vocabulario; nunca lo amplía.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# --- Tipos de riesgo (enum cerrado de 8) ---------------------------------
# Idéntico al enum de chunk_metadata.schema.json y graph_*.schema.json.


class RiskType(str, Enum):
    MARKET = "market"
    CREDIT = "credit"
    LIQUIDITY = "liquidity"
    OPERATIONAL = "operational"
    ALM = "alm"
    COUNTERPARTY = "counterparty"
    LEGAL = "legal"
    GENERIC_RM = "generic_rm"


RISK_TYPES: frozenset[str] = frozenset(rt.value for rt in RiskType)

# Clase residual explícita: cuando ningún prototipo supera el umbral (AD-16).
RESIDUAL_RISK_TYPE = RiskType.GENERIC_RM.value


# --- Tipos de nodo -------------------------------------------------------
# Entidades que extrae el LLM (restringidas por output_config.format).
ENTITY_TYPES: frozenset[str] = frozenset(
    {"Concept", "Model", "Method", "Regulation", "Instrument", "Event", "Formula"}
)
# Nodos estructurales creados por otras etapas (seed, chunking, communities).
STRUCTURAL_TYPES: frozenset[str] = frozenset(
    {"RiskType", "Chunk", "Document", "Community"}
)
NODE_TYPES: frozenset[str] = ENTITY_TYPES | STRUCTURAL_TYPES


# --- Tipos de arista -----------------------------------------------------
# Aristas que el LLM puede emitir (NO incluye RiskType->RiskType).
EXTRACTED_EDGE_TYPES: frozenset[str] = frozenset(
    {"MEASURES", "APPLIES_TO", "COMPUTES", "INPUT_TO", "ASSUMES", "GOVERNED_BY", "DEFINED_IN"}
)
# Aristas cruzadas entre tipos de riesgo: SOLO semilla (principio III).
SEED_EDGE_TYPES: frozenset[str] = frozenset({"AMPLIFIES", "TRANSMITS_TO"})
# Aristas derivadas por etapas deterministas.
DERIVED_EDGE_TYPES: frozenset[str] = frozenset({"PART_OF", "IN_COMMUNITY"})
EDGE_TYPES: frozenset[str] = EXTRACTED_EDGE_TYPES | SEED_EDGE_TYPES | DERIVED_EDGE_TYPES


# --- Claves de MERGE idempotente (AD-8) ----------------------------------
# Nombre de nodo -> tupla de propiedades que forman su identidad de negocio.
MERGE_KEYS: dict[str, tuple[str, ...]] = {
    "RiskType": ("name",),
    "Concept": ("type", "canonical_name"),
    "Model": ("type", "canonical_name"),
    "Method": ("type", "canonical_name"),
    "Regulation": ("type", "canonical_name"),
    "Instrument": ("type", "canonical_name"),
    "Event": ("type", "canonical_name"),
    "Formula": ("canonical_latex",),
    "Chunk": ("chunk_id",),
    "Document": ("doc_id",),
    "Community": ("level", "community_id"),
}
# Identidad de una arista: la procedencia forma parte de la clave (principio II).
EDGE_MERGE_KEY: tuple[str, ...] = ("type", "source", "target", "chunk_id")


# --- Carga de semillas ---------------------------------------------------
_SEEDS_DIR = Path(__file__).resolve().parent.parent / "seeds"


@dataclass(frozen=True)
class SeedEdge:
    source: str
    type: str
    target: str
    mechanism: str
    source_ref: str


def _load_yaml(path: Path) -> dict:
    # pyyaml es una dependencia de datos, no de infraestructura.
    import yaml

    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_seed_edges(seeds_dir: Path | None = None) -> list[SeedEdge]:
    """Carga las aristas cruzadas curadas de risk_edges.yaml (FR-7)."""
    data = _load_yaml((seeds_dir or _SEEDS_DIR) / "risk_edges.yaml")
    edges = [SeedEdge(**e) for e in data["cross_edges"]]
    for e in edges:
        if e.source not in RISK_TYPES or e.target not in RISK_TYPES:
            raise ValueError(f"Arista semilla con RiskType desconocido: {e}")
        if e.type not in SEED_EDGE_TYPES:
            raise ValueError(f"Arista semilla con tipo inválido: {e.type}")
    return edges


def curated_cross_pairs(seeds_dir: Path | None = None) -> tuple[frozenset[str], ...]:
    """Los pares de tipos entre los que el proyecto declara que hay cruce (FR-7).

    Sin dirección y sin repetir: `market→liquidity` y `liquidity→market` son el
    mismo par a la hora de decidir SOBRE QUÉ DOS tipos va una pregunta; el
    sentido lo resuelve después el recorrido bidireccional del grafo (FR-14).

    Existe para que el router pueda elegir un PAR en vez de dos tipos sueltos.
    Que la lista de cruces posibles la fije el proyecto y no el modelo es el
    principio III aplicado a la consulta, igual que ya se aplica a la extracción.
    """
    pares: list[frozenset[str]] = []
    for e in load_seed_edges(seeds_dir):
        par = frozenset({e.source, e.target})
        if par not in pares:
            pares.append(par)
    return tuple(pares)


def load_risk_prototypes(seeds_dir: Path | None = None) -> tuple[dict[str, list[str]], float, float]:
    """Carga prototipos, piso de similitud y margen del clasificador (AD-16).

    Devuelve (prototipos, similarity_floor, margin). La selección es RELATIVA
    (por margen desde el máximo), no por umbral absoluto: bge-m3 da coseno alto
    entre textos cualesquiera, así que un umbral fijo etiqueta todo con todo.
    """
    data = _load_yaml((seeds_dir or _SEEDS_DIR) / "risk_prototypes.yaml")
    protos: dict[str, list[str]] = data["prototypes"]
    unknown = set(protos) - RISK_TYPES
    if unknown:
        raise ValueError(f"Prototipos para tipos fuera del enum: {unknown}")
    floor = float(data.get("similarity_floor", data.get("threshold", 0.35)))
    margin = float(data.get("margin", 0.03))
    return protos, floor, margin


def ontology_vocabulary() -> dict:
    """Vocabulario canónico que restringe la extracción. Insumo del hash de
    caché (AD-7): cambiarlo invalida solo los chunks afectados, no una versión
    monótona (FR-4)."""
    return {
        "risk_types": sorted(RISK_TYPES),
        "entity_types": sorted(ENTITY_TYPES),
        "extracted_edge_types": sorted(EXTRACTED_EDGE_TYPES),
    }


def ontology_fingerprint() -> str:
    """Hash canónico del vocabulario, estable ante reordenamientos."""
    import hashlib

    blob = json.dumps(ontology_vocabulary(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def is_valid_risk_type(value: str) -> bool:
    return value in RISK_TYPES
