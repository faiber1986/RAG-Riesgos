"""Clave de caché direccionada por contenido (T010, AD-7, FR-4).

La clave es `sha256(chunk_text ‖ model_id ‖ ontology_slice_hash)`. El tercer
componente es un **hash semántico** de la porción de ontología usada, NO un
número de versión monótono: ajustar la ontología y relanzar solo re-extrae los
chunks cuya clave cambió de verdad (FR-4). Dos ejecuciones idénticas producen la
misma clave y cero llamadas.
"""
from __future__ import annotations

import hashlib
import json

_SEP = "\x1f"  # separador de unidad, no aparece en texto natural


def ontology_slice_hash(ontology_slice: dict) -> str:
    """Hash canónico de la porción de ontología (estable ante reordenamientos)."""
    blob = json.dumps(ontology_slice, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def cache_key(chunk_text: str, model_id: str, ontology_slice: dict | str) -> str:
    """Clave estable para un chunk dado (texto, modelo, ontología).

    `ontology_slice` puede ser el dict del vocabulario o su hash ya calculado.
    """
    onto_hash = ontology_slice if isinstance(ontology_slice, str) else ontology_slice_hash(ontology_slice)
    material = _SEP.join((chunk_text, model_id, onto_hash))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()
