"""RiskFilter: el punto ÚNICO de aislamiento (T011, AD-4, principio I).

La *decisión* de qué aislar vive aquí, en el dominio. Para respetar la regla
hexagonal (AD-1), este módulo NO importa `qdrant_client` ni `neo4j`: produce
especificaciones neutrales que los adaptadores serializan sin lógica propia.
Ningún adaptador construye su propio filtro sobre `risk_types`.

El mismo filtro se aplica a la recuperación inicial Y a cada salto de expansión
del grafo: el aislamiento no se cuela por la puerta de atrás (FR-23).
"""
from __future__ import annotations

from dataclasses import dataclass

from .ontology import RISK_TYPES


@dataclass(frozen=True)
class QdrantFilterSpec:
    """Descripción neutral de un filtro de pertenencia a conjunto.

    El adaptador de Qdrant la traduce a `models.FieldCondition(match=MatchAny)`.
    `None` (ausencia de spec) significa "sin filtro" (baseline / cross-risk).
    """

    field: str
    any_of: tuple[str, ...]


@dataclass(frozen=True)
class CypherFilter:
    """Fragmento Cypher parametrizado que el adaptador de Neo4j interpola."""

    clause: str
    params: dict


@dataclass(frozen=True)
class RiskFilter:
    """Intención de aislamiento. `active=False` = renuncia explícita (cross_risk)."""

    allowed: tuple[str, ...]
    active: bool = True

    def __post_init__(self) -> None:
        unknown = set(self.allowed) - RISK_TYPES
        if unknown:
            raise ValueError(f"RiskFilter con tipos fuera del enum: {unknown}")
        if self.active and not self.allowed:
            raise ValueError(
                "Aislamiento activo sin tipos permitidos: sería un filtro vacío "
                "silencioso (principio IV). Use RiskFilter.crossing() para renunciar."
            )

    # --- Constructores explícitos ---------------------------------------
    @classmethod
    def isolated(cls, *risk_types: str) -> "RiskFilter":
        """Aislamiento por defecto sobre uno o más tipos (principio I)."""
        return cls(allowed=tuple(risk_types), active=True)

    @classmethod
    def crossing(cls) -> "RiskFilter":
        """Renuncia explícita al aislamiento (cross_risk=True). Nunca por omisión."""
        return cls(allowed=(), active=False)

    # --- Traducciones neutrales -----------------------------------------
    def qdrant_spec(self, field: str = "risk_types") -> QdrantFilterSpec | None:
        """Spec para el vector store; `None` si el aislamiento está desactivado."""
        if not self.active:
            return None
        return QdrantFilterSpec(field=field, any_of=self.allowed)

    def cypher(self, var: str = "n", param: str = "rf_types") -> CypherFilter | None:
        """Cláusula Cypher de pertenencia; `None` si está desactivado.

        Se aplica tanto al nodo inicial como a cada nodo alcanzado por expansión.
        """
        if not self.active:
            return None
        clause = f"ANY(_rt IN {var}.risk_types WHERE _rt IN ${param})"
        return CypherFilter(clause=clause, params={param: list(self.allowed)})

    def admits(self, risk_types: tuple[str, ...]) -> bool:
        """¿Un chunk/nodo con estos `risk_types` pasa el filtro? Usado en aserciones."""
        if not self.active:
            return True
        return any(rt in self.allowed for rt in risk_types)
