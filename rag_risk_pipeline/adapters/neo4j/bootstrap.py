"""Bootstrap y verificación de GDS al arrancar (T015, AD-15).

Verificar al arrancar, no al usar: se comprueba `gds.version()` y se corre
`gds.leiden.stream` sobre un grafo de 3 nodos. Si GDS no carga, el proceso
**aborta con el mensaje de configuración exacto que falta**, no continúa en
silencio (principio IV).

BLOQUEADO por U2: no se ha ejecutado contra un Neo4j real todavía. El código
está escrito; la verificación empírica ocurre al levantar `docker compose up`.
"""
from __future__ import annotations


class GdsUnavailableError(RuntimeError):
    """GDS no está disponible o `gds.leiden` no ejecuta. Contiene la config faltante."""


_CONFIG_HINT = (
    "GDS no está operativo. Revise docker-compose.yml:\n"
    "  NEO4J_PLUGINS='[\"graph-data-science\"]'\n"
    "  NEO4J_dbms_security_procedures_unrestricted=gds.*\n"
    "  NEO4J_dbms_security_procedures_allowlist=gds.*\n"
    "y que la imagen neo4j:2026.06 trae GDS 2026.06.0 (Nota C1: si no, el "
    "fallback a 5.26+GDS 2.13 exige enmendar la constitución)."
)

# Grafo mínimo de humo: 3 nodos, 2 aristas, para forzar la ejecución de leiden.
_SMOKE_CYPHER = [
    "CREATE (a:_GdsSmoke {i:0})-[:_R]->(b:_GdsSmoke {i:1})-[:_R]->(c:_GdsSmoke {i:2})",
]
_SMOKE_PROJECT = (
    "CALL gds.graph.project('_gds_smoke', '_GdsSmoke', "
    "{_R: {orientation: 'UNDIRECTED'}})"
)
_SMOKE_LEIDEN = "CALL gds.leiden.stream('_gds_smoke') YIELD nodeId RETURN count(nodeId) AS n"
_SMOKE_CLEANUP = [
    "CALL gds.graph.drop('_gds_smoke', false) YIELD graphName RETURN graphName",
    "MATCH (x:_GdsSmoke) DETACH DELETE x",
]


def verify_gds(driver, database: str = "neo4j") -> str:
    """Comprueba GDS + gds.leiden. Devuelve la versión de GDS o aborta.

    Aísla el smoke en su propio try/finally para no dejar residuos si falla.
    """
    try:
        with driver.session(database=database) as s:
            version = s.run("RETURN gds.version() AS v").single()["v"]
    except Exception as exc:  # noqa: BLE001 — cualquier fallo aquí es config
        raise GdsUnavailableError(f"gds.version() falló.\n{_CONFIG_HINT}") from exc

    try:
        with driver.session(database=database) as s:
            for stmt in _SMOKE_CYPHER:
                s.run(stmt)
            s.run(_SMOKE_PROJECT)
            n = s.run(_SMOKE_LEIDEN).single()["n"]
            if n != 3:
                raise GdsUnavailableError(
                    f"gds.leiden devolvió {n} nodos, esperados 3.\n{_CONFIG_HINT}"
                )
    except GdsUnavailableError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GdsUnavailableError(f"gds.leiden.stream falló.\n{_CONFIG_HINT}") from exc
    finally:
        with driver.session(database=database) as s:
            for stmt in _SMOKE_CLEANUP:
                try:
                    s.run(stmt)
                except Exception:  # noqa: BLE001 — limpieza best-effort
                    pass

    return version


def bootstrap(driver, database: str = "neo4j") -> str:
    """Aplica constraints y verifica GDS. Punto de arranque del grafo."""
    from .upsert import uniqueness_constraints

    with driver.session(database=database) as s:
        for stmt in uniqueness_constraints():
            s.run(stmt)
    return verify_gds(driver, database)
