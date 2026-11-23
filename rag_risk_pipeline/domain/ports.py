"""Puertos: interfaces que el dominio expone y los adaptadores implementan (T012).

Son `Protocol`s estructurales: el dominio depende de estas formas, no de una
implementación concreta. Los adaptadores (`adapters/`) las satisfacen; la
recuperación (`retrieval/`) las consume. Cero imports de infraestructura.
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from .cache_key import cache_key as _cache_key  # noqa: F401  (reexport de conveniencia)
from .contracts import Chunk, Edge, Entity, PolicyContext, ToolCall, ToolObservation
from .risk_filter import RiskFilter


@runtime_checkable
class GraphStore(Protocol):
    """Persistencia y consulta del grafo (implementa adapters/neo4j)."""

    def upsert_entities(self, entities: list[Entity]) -> None:
        """MERGE idempotente sobre clave de negocio (AD-8). Nunca CREATE."""
        ...

    def upsert_edges(self, edges: list[Edge]) -> None:
        """MERGE de aristas; la procedencia forma parte de la clave (principio II)."""
        ...

    def expand(self, seeds: list[str], hops: int, risk_filter: RiskFilter) -> list[dict]:
        """Expansión k-hop que respeta el RiskFilter en CADA salto (FR-23)."""
        ...


@runtime_checkable
class VectorStore(Protocol):
    """Recuperación densa (implementa adapters/qdrant)."""

    def upsert_chunks(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        ...

    def search(self, query: str, top_k: int, risk_filter: RiskFilter) -> list[dict]:
        """Búsqueda con el filtro que decide el RiskFilter; sin filtro forzado propio."""
        ...


@runtime_checkable
class Extractor(Protocol):
    """Extracción de grafo vía LLM en Batch (implementa adapters/anthropic)."""

    def submit(self, requests: list[dict]) -> str:
        """Encola un lote; devuelve un id de lote. custom_id == chunk_id (AD-11)."""
        ...

    def collect(self, batch_id: str) -> dict:
        """Recupera resultados indexados por custom_id; persiste al llegar."""
        ...


@runtime_checkable
class Cache(Protocol):
    """Caché direccionada por contenido (implementa adapters/cache/sqlite, AD-7)."""

    def get(self, key: str) -> dict | None:
        ...

    def put(self, key: str, value: dict) -> None:
        ...


@runtime_checkable
class RetrievalTool(Protocol):
    """Una estrategia de recuperación expuesta como herramienta (RF-01).

    Los tres modos existentes (local / cross_risk / global) se envuelven en esta
    forma para que el agente los elija por nombre en vez de por una rama dentro
    del router. `describe()` es lo que lee la política LLM: la calidad de esa
    descripción ES el contrato de la herramienta.
    """

    name: str

    def describe(self) -> str:
        """Cuándo usar la herramienta y qué argumentos exige, en una frase."""
        ...

    def invoke(self, call: ToolCall) -> ToolObservation:
        """Ejecuta la llamada. Nunca lanza: un fallo vuelve como observación con
        `error` para que el agente pueda probar otra estrategia (RF-04)."""
        ...


@runtime_checkable
class AgentPolicy(Protocol):
    """Quién decide el siguiente paso del bucle ReAct.

    Devolver `None` significa «basta de recuperar, responde con lo que hay». Es
    un puerto para que la decisión pueda ser un LLM en producción y una
    heurística determinista en los tests, sin que el grafo note la diferencia.
    """

    def decide(self, context: PolicyContext) -> ToolCall | None:
        ...


@runtime_checkable
class Tracer(Protocol):
    """Registro de la ruta de decisión completa de una consulta (RF-05).

    Recibe un dict ya serializable. Implementaciones: JSONL local (por defecto),
    o un puente a Langfuse/OpenTelemetry sin tocar el agente.
    """

    def record(self, run: dict) -> None:
        ...
