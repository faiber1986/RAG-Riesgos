"""Adaptador de Qdrant (T016, FR-20, FR-22).

Dos reglas de la constitución encarnadas aquí:
  - `search` **no** fuerza ningún filtro por su cuenta: el `RiskFilter` (dominio)
    decide. Sin spec de filtro, la búsqueda es libre — así el baseline vectorial
    puede correr sin aislamiento en preguntas cruzadas (AD-13, FR-20).
  - El índice de payload sobre `risk_types` es de **pertenencia a conjunto**
    (`MatchAny`), no de igualdad: un chunk puede cubrir varios tipos (FR-22).

La traducción `QdrantFilterSpec` → `models.Filter` es una función pura. El
cliente y la función de embedding se inyectan (DI): el adaptador no abre
conexiones por su cuenta.
"""
from __future__ import annotations

from typing import Callable

from qdrant_client import models

from domain.contracts import Chunk
from domain.risk_filter import QdrantFilterSpec, RiskFilter


def to_qdrant_filter(spec: QdrantFilterSpec | None) -> models.Filter | None:
    """Traduce la spec neutral del dominio a un filtro de Qdrant. `None`→sin filtro."""
    if spec is None:
        return None
    return models.Filter(
        must=[
            models.FieldCondition(
                key=spec.field,
                match=models.MatchAny(any=list(spec.any_of)),
            )
        ]
    )


class QdrantVectorStore:
    """Implementa el puerto VectorStore. Recibe cliente y embed_fn (DI)."""

    def __init__(
        self,
        client,
        collection: str,
        embed_fn: Callable[[list[str]], list[list[float]]],
        dim: int = 1024,
    ) -> None:
        self._client = client
        self._collection = collection
        self._embed = embed_fn
        self._dim = dim

    def ensure_collection(self) -> None:
        """Crea la colección y el índice de payload MatchAny sobre risk_types."""
        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=models.VectorParams(
                    size=self._dim, distance=models.Distance.COSINE
                ),
            )
        # Índice de keyword sobre risk_types: habilita MatchAny eficiente.
        self._client.create_payload_index(
            collection_name=self._collection,
            field_name="risk_types",
            field_schema=models.PayloadSchemaType.KEYWORD,
        )

    def upsert_chunks(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks y vectors deben tener la misma longitud")
        points = [
            models.PointStruct(
                id=c.chunk_id,
                vector=vec,
                payload={
                    "doc_id": c.doc_id,
                    "source_file": c.source_file,
                    "text": c.text,
                    "page_start": c.page_start,
                    "page_end": c.page_end,
                    "section_path": list(c.section_path),
                    "risk_types": list(c.risk_types),
                    "primary_risk_type": c.primary_risk_type,
                },
            )
            for c, vec in zip(chunks, vectors)
        ]
        # En lotes: subir miles de puntos (con el texto del chunk en el payload)
        # en UNA sola petición desborda el timeout del cliente REST -> los libros
        # grandes fallaban con "timed out". 256/lote mantiene cada request holgado.
        for i in range(0, len(points), 256):
            self._client.upsert(collection_name=self._collection,
                                points=points[i:i + 256])

    def search(self, query: str, top_k: int, risk_filter: RiskFilter) -> list[dict]:
        """Búsqueda densa. El filtro lo decide el RiskFilter, no este método."""
        qfilter = to_qdrant_filter(risk_filter.qdrant_spec())
        vector = self._embed([query])[0]
        hits = self._client.query_points(
            collection_name=self._collection,
            query=vector,
            limit=top_k,
            query_filter=qfilter,
            with_payload=True,
        ).points
        return [{"id": h.id, "score": h.score, "payload": h.payload} for h in hits]
