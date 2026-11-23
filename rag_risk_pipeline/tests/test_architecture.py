"""Test de arquitectura hexagonal (T013, AD-1, AD-12, constitución §Restricciones).

Recorre los imports por análisis estático (AST, sin ejecutar los módulos) y
FALLA EL BUILD si:
  1. `domain/` importa cualquier infraestructura (qdrant_client, neo4j,
     anthropic, langchain, langgraph, ragas).
  2. `langchain*` o `ragas` se importan desde fuera de `eval/` (anticorrupción).
  3. El framework de agentes (`langgraph` y su `langchain_core`) se importa
     desde fuera de `agent/` (SPEC agentic, RNF-01).

La regla 3 es la que mantiene honesta la incorporación del agente: LangGraph
entra al proyecto, pero encerrado en un paquete. `retrieval/` sigue siendo
código llano que funciona sin él, y `domain/` no sabe que existe. El día que
LangGraph se sustituya, el radio del cambio es un directorio.

Una violación es un bloqueo, no una nota (gobernanza).
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

_PKG_ROOT = Path(__file__).resolve().parent.parent          # rag_risk_pipeline/
_DOMAIN = _PKG_ROOT / "domain"

# El framework de agentes y lo que arrastra. `langchain_core` viaja como
# dependencia de langgraph: si se colara en retrieval/ el aislamiento del
# framework sería ficticio, así que se vigila igual.
_AGENT_FRAMEWORK = ("langgraph", "langchain_core", "langsmith")
# Infraestructura prohibida dentro de domain/ (la flecha no sale del dominio).
_INFRA_FORBIDDEN_IN_DOMAIN = (
    "qdrant_client", "neo4j", "anthropic", "langchain", "ragas", *_AGENT_FRAMEWORK,
)
# Dependencias que solo pueden vivir en eval/ (anticorrupción, AD-12).
_EVAL_ONLY = ("langchain", "ragas")


def _imported_modules(path: Path) -> set[str]:
    """Nombres de módulo de nivel superior importados por un archivo .py."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:      # ignora imports relativos
                mods.add(node.module.split(".")[0])
    return mods


def _py_files(root: Path):
    return [p for p in root.rglob("*.py") if "__pycache__" not in p.parts]


def test_domain_no_importa_infraestructura():
    """AD-1: ningún módulo de domain/ importa infraestructura."""
    violaciones: list[str] = []
    for f in _py_files(_DOMAIN):
        offending = _imported_modules(f) & set(_INFRA_FORBIDDEN_IN_DOMAIN)
        if offending:
            rel = f.relative_to(_PKG_ROOT)
            violaciones.append(f"{rel} importa {sorted(offending)}")
    assert not violaciones, (
        "domain/ debe permanecer libre de infraestructura (AD-1):\n  "
        + "\n  ".join(violaciones)
    )


def test_langchain_y_ragas_solo_en_eval():
    """AD-12: langchain/ragas solo se importan desde eval/."""
    violaciones: list[str] = []
    for f in _py_files(_PKG_ROOT):
        if "eval" in f.relative_to(_PKG_ROOT).parts:
            continue
        if f.name == "test_architecture.py":
            continue                                  # este archivo los nombra como literales
        offending = _imported_modules(f) & set(_EVAL_ONLY)
        if offending:
            rel = f.relative_to(_PKG_ROOT)
            violaciones.append(f"{rel} importa {sorted(offending)}")
    assert not violaciones, (
        "langchain/ragas solo pueden importarse desde eval/ (AD-12):\n  "
        + "\n  ".join(violaciones)
    )


def test_langgraph_solo_en_el_paquete_del_agente():
    """RNF-01: el framework de agentes vive encerrado en `agent/`.

    Sin esta prueba, LangGraph se filtraría a `retrieval/` en cuanto alguien
    quisiera «un nodito rápido», y el proyecto pasaría de tener un agente a ser
    una aplicación de LangGraph.
    """
    violaciones: list[str] = []
    for f in _py_files(_PKG_ROOT):
        partes = f.relative_to(_PKG_ROOT).parts
        if partes[0] in ("agent", "eval"):
            continue
        if f.name in ("test_architecture.py", "test_agent.py"):
            continue                                  # nombran el framework, no lo usan
        offending = _imported_modules(f) & set(_AGENT_FRAMEWORK)
        if offending:
            violaciones.append(f"{f.relative_to(_PKG_ROOT)} importa {sorted(offending)}")
    assert not violaciones, (
        "langgraph solo puede importarse desde agent/ (RNF-01):\n  "
        + "\n  ".join(violaciones)
    )


def test_el_agente_no_es_una_dependencia_de_la_recuperacion():
    """La flecha va agent/ -> retrieval/, nunca al revés.

    `retrieval/` tiene que seguir usándose sin agente (es lo que garantiza que
    los tres modos siguen existiendo por separado, no-goal §4 del SPEC).
    """
    violaciones = [
        f"{f.relative_to(_PKG_ROOT)} importa agent"
        for f in _py_files(_PKG_ROOT / "retrieval")
        if "agent" in _imported_modules(f)
    ] + [
        f"{f.relative_to(_PKG_ROOT)} importa agent"
        for f in _py_files(_DOMAIN)
        if "agent" in _imported_modules(f)
    ]
    assert not violaciones, (
        "domain/ y retrieval/ no pueden depender de agent/:\n  " + "\n  ".join(violaciones)
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
