"""Raíz de importación de los tests.

Inserta `rag_risk_pipeline/` en `sys.path` para que los paquetes de la capa
nueva se importen de forma absoluta (`domain.ontology`, `adapters.*`, etc.),
conviviendo con los módulos planos legados de `pipeline/`.
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
