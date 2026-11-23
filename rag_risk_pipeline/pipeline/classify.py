"""Clasificación zero-shot de risk_types por contenido (T021, AD-16, FR-22).

Aislamiento SEMÁNTICO: los `risk_types` de un chunk se derivan de su texto por
similitud coseno del embedding bge-m3 contra prototipos por tipo, NUNCA de la
carpeta de su libro. **Cero llamadas a la API**: reutiliza el modelo de
embedding ya cargado para Qdrant (el embedder se inyecta).

Un chunk que no supera el umbral cae a `generic_rm` — la clase residual
explícita de la taxonomía, no un default silencioso (SM-8 vigila que no domine).
"""
from __future__ import annotations

import numpy as np

from domain.ontology import RESIDUAL_RISK_TYPE, load_risk_prototypes

Embedder = "Callable[[list[str]], list[list[float]]]"


def _normalize(mat: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return mat / norms


class ZeroShotRiskClassifier:
    """Clasificador de pertenencia a conjunto sobre los 8 RiskType."""

    def __init__(self, embed_fn, seeds_dir=None, floor=None, margin=None) -> None:
        prototypes, f, m = load_risk_prototypes(seeds_dir)
        self._floor = f if floor is None else floor      # piso de similitud
        self._margin = m if margin is None else margin    # margen relativo desde el máx.
        self._types: list[str] = sorted(prototypes)
        # Prototipo de un tipo = promedio normalizado de sus frases.
        vectors = []
        for t in self._types:
            emb = np.asarray(embed_fn(prototypes[t]), dtype=np.float32)
            emb = _normalize(emb)
            vectors.append(emb.mean(axis=0))
        self._proto = _normalize(np.asarray(vectors, dtype=np.float32))
        self._embed = embed_fn

    def classify_text(self, text: str, max_types: int = 3) -> tuple[list[str], str]:
        """Devuelve (risk_types, primary_risk_type) por selección RELATIVA.

        Se toma el tipo dominante (máxima similitud) y solo los que estén dentro
        de `margin` por debajo del máximo (hasta `max_types`). Si el máximo no
        supera el piso, el chunk es residual `generic_rm`. Esto evita etiquetar
        cada chunk con los 8 tipos, que es lo que produce un umbral absoluto
        sobre bge-m3 (sus cosenos son altos entre textos cualesquiera).
        """
        return self.classify_vector(np.asarray(self._embed([text]), dtype=np.float32)[0], max_types)

    def classify_vector(self, vec, max_types: int = 3) -> tuple[list[str], str]:
        """Como classify_text pero a partir de un embedding ya calculado (p.ej.
        el vector que ya vive en Qdrant), evitando re-embeber el chunk."""
        vec = _normalize(np.asarray(vec, dtype=np.float32).reshape(1, -1))[0]
        sims = self._proto @ vec                       # coseno (todo normalizado)
        order = np.argsort(-sims)                       # descendente
        top = float(sims[order[0]])
        primary = self._types[int(order[0])]
        if top < self._floor:
            # No se parece a ningún tipo: clase residual explícita (no un default).
            return [RESIDUAL_RISK_TYPE], RESIDUAL_RISK_TYPE
        selected = [self._types[i] for i in order
                    if float(sims[i]) >= top - self._margin][:max_types]
        return selected, primary

    def type_scores(self, text: str) -> dict[str, float]:
        """Coseno contra los 8 prototipos, sin recortar ni ordenar.

        `top_types` devuelve nombres y tira los números, que es justo lo que hace
        falta para comparar PARES de tipos: sin las similitudes no se puede decir
        si el segundo tipo ganó por un 0,06 o por un 0,0014.
        """
        vec = _normalize(np.asarray(self._embed([text]), dtype=np.float32).reshape(1, -1))[0]
        sims = self._proto @ vec
        return {t: float(s) for t, s in zip(self._types, sims)}

    def top_types(self, text: str, k: int = 2) -> list[str]:
        """Los k tipos de riesgo más similares al texto (para consultas cruzadas,
        que involucran DOS tipos). Ignora el piso residual: siempre da k tipos."""
        vec = _normalize(np.asarray(self._embed([text]), dtype=np.float32).reshape(1, -1))[0]
        sims = self._proto @ vec
        order = np.argsort(-sims)
        return [self._types[int(i)] for i in order[:k]]

    def classify_chunk(self, chunk_payload: dict) -> dict:
        """Añade risk_types[]+primary_risk_type a un chunk parcial. No muta el
        original; devuelve una copia lista para validar contra chunk_metadata."""
        risk_types, primary = self.classify_text(chunk_payload["text"])
        out = dict(chunk_payload)
        out["risk_types"] = risk_types
        out["primary_risk_type"] = primary
        return out


def classify_chunks(chunk_payloads: list[dict], embed_fn, seeds_dir=None) -> list[dict]:
    """Clasifica un lote de chunks. Emite además un reporte de distribución
    (insumo de SM-8, medido a nivel de corpus en eval)."""
    clf = ZeroShotRiskClassifier(embed_fn, seeds_dir)
    return [clf.classify_chunk(c) for c in chunk_payloads]


def distribution(classified: list[dict]) -> dict[str, float]:
    """Fracción de chunks cuyo primary_risk_type es cada tipo (reporte SM-8)."""
    n = len(classified) or 1
    counts: dict[str, int] = {}
    for c in classified:
        counts[c["primary_risk_type"]] = counts.get(c["primary_risk_type"], 0) + 1
    return {t: counts[t] / n for t in sorted(counts)}
