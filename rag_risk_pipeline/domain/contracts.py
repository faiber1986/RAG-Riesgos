"""Contratos de datos del dominio (T007).

Dataclasses inmutables que cruzan las fronteras entre etapas y capas. No
conocen infraestructura: un adaptador traduce entre estas formas y su store.
Reflejan data-model.md y contracts/retriever.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Entity:
    """Nodo Entidad extraído (Concept/Model/Method/Regulation/Instrument/Event/Formula)."""

    type: str
    canonical_name: str
    risk_types: tuple[str, ...]
    primary_risk_type: str | None = None
    aliases: tuple[str, ...] = ()
    canonical_latex: str | None = None       # solo Formula
    canonicalization: str | None = None       # 'symbolic' | 'textual'


@dataclass(frozen=True)
class Edge:
    """Arista con procedencia obligatoria (principio II).

    `chunk_id` y `doc_id` nunca son nulos. Las aristas semilla usan procedencia
    sentinela (`doc_id="seed"`); llevan `mechanism` y `source_ref` en vez de
    `confidence`.
    """

    type: str
    source: str
    target: str
    chunk_id: str
    doc_id: str
    confidence: float | None = None
    mechanism: str | None = None
    source_ref: str | None = None
    seeded: bool = False

    def __post_init__(self) -> None:
        if not self.chunk_id or not self.doc_id:
            raise ValueError(
                f"Arista sin procedencia (principio II): {self.type} "
                f"{self.source}->{self.target}"
            )


@dataclass(frozen=True)
class Chunk:
    """Unidad mínima de procedencia. `risk_types` está vacío hasta que `classify`
    lo puebla (contrato progresivo, AD-3)."""

    chunk_id: str
    doc_id: str
    source_file: str
    text: str
    page_start: int
    page_end: int
    section_path: tuple[str, ...]
    math_intensity: str
    risk_types: tuple[str, ...] = ()
    primary_risk_type: str | None = None


@dataclass(frozen=True)
class Fragment:
    """Un fragmento de evidencia con procedencia legible (principio II, FR-17).

    `score` es la similitud que devolvió el store (None cuando la evidencia no
    viene de una búsqueda densa, p.ej. un resumen de comunidad). El agente lo
    necesita para medir confianza y decidir si hace falta otra recuperación;
    antes se descartaba al construir el Fragment.
    """

    document_title: str
    page_start: int
    page_end: int
    text: str
    risk_types: tuple[str, ...]
    score: float | None = None
    # Procedencia legible para la persona (título + páginas) y verificable para
    # la máquina (chunk_id). No sustituye a la primera —el contrato exige mostrar
    # documento y página, nunca un id—: convive con ella para que la evaluación
    # pueda comprobar la recuperación por identidad contra el Conjunto de Oro en
    # vez de por parecido de texto. `None` cuando la evidencia no es un chunk
    # (p.ej. un resumen de comunidad).
    chunk_id: str | None = None


@dataclass(frozen=True)
class TraversedEdge:
    """Una arista recorrida en una consulta cruzada (transparencia, FR-14)."""

    type: str
    source: str
    target: str
    mechanism: str | None = None
    seeded: bool = False


@dataclass(frozen=True)
class RetrievalResult:
    """Salida del puerto de recuperación (contracts/retriever.md).

    `answerable=False` es una respuesta correcta y deseable cuando ningún
    fragmento supera el umbral (principio §honestidad, SM-C3): no se improvisa.
    """

    answerable: bool
    mode_used: str                            # 'local' | 'global' | 'cross_risk'
    risk_types_touched: tuple[str, ...] = ()
    fragments: tuple[Fragment, ...] = ()
    edges_traversed: tuple[TraversedEdge, ...] = ()


# --- Contratos del agente (SPEC agentic §6, RF-01/RF-03/RF-05) -----------
#
# Viven en el dominio a propósito: son la forma que cruza la frontera entre
# `agent/` y `retrieval/`. Ninguno conoce LangGraph — el grafo los transporta,
# no los define (RNF-01).

TOOL_LOCAL = "local_search"
TOOL_CROSS = "cross_risk_traverse"
TOOL_GLOBAL = "global_summary"


@dataclass(frozen=True)
class ToolCall:
    """Una invocación de herramienta decidida por la política (RF-01).

    `reason` es la justificación que dio la política. No influye en la
    ejecución: existe para que la traza sea reconstruible (RF-05).
    """

    tool: str                                 # TOOL_LOCAL | TOOL_CROSS | TOOL_GLOBAL
    query: str
    risk_type: str | None = None              # local_search / global_summary
    type_a: str | None = None                 # cross_risk_traverse
    type_b: str | None = None                 # cross_risk_traverse
    reason: str = ""

    def signature(self) -> tuple:
        """Identidad de la llamada: evita repetir la MISMA recuperación en dos
        iteraciones (gastar un turno para releer lo ya leído)."""
        return (self.tool, self.query, self.risk_type, self.type_a, self.type_b)


@dataclass(frozen=True)
class ToolObservation:
    """Lo que devolvió una herramienta, con su coste y su confianza (RF-05)."""

    call: ToolCall
    answerable: bool
    confidence: float
    fragments: tuple[Fragment, ...] = ()
    edges_traversed: tuple[TraversedEdge, ...] = ()
    risk_types_touched: tuple[str, ...] = ()
    latency_ms: float = 0.0
    error: str | None = None


@dataclass(frozen=True)
class PolicyContext:
    """Todo lo que la política necesita para decidir el siguiente paso.

    Lleva el historial COMPLETO de observaciones, no solo la última: ese es el
    punto del bucle ReAct — cada decisión se toma sabiendo todo lo recuperado
    hasta ahora (SPEC §6).
    """

    question: str
    inferred_risk_type: str | None
    candidate_types: tuple[str, ...]          # tipos plausibles, del clasificador
    observations: tuple[ToolObservation, ...]
    iteration: int
    max_iterations: int
    best_confidence: float
    cross_risk_allowed: bool                  # opt-in explícito del usuario (principio I)
