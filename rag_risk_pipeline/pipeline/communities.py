"""Detección de comunidades y síntesis (T030, FR-9, FR-10, AD-15).

Particiona el grafo de Entidades en comunidades con `gds.leiden` (Community
Edition, verificado en U2) de forma reproducible, calcula el Tipo de Riesgo
dominante de cada una, y las resume. El clustering es determinista y sin coste;
el resumen usa Claude (Sonnet) y se inyecta (así el clustering se prueba solo).
"""
from __future__ import annotations

from collections import Counter

# Nodos de entidad que entran en la proyección (no los estructurales).
_ENTITY_LABELS = ["Concept", "Model", "Method", "Regulation", "Instrument", "Event", "Formula"]
_GRAPH = "riskrag_entities"


def cluster(driver, database: str = "neo4j") -> dict[int, list[dict]]:
    """Corre gds.leiden y devuelve {communityId: [ {name, risk_types}, ... ]}.

    Escribe `communityId` como propiedad de cada nodo de entidad.
    """
    labels = _ENTITY_LABELS
    # Proyección de agregación (forma no deprecada) con relaciones NO DIRIGIDAS,
    # que es lo que Leiden exige.
    project = (
        "MATCH (a)-[r]->(b) "
        "WHERE any(l IN labels(a) WHERE l IN $labels) "
        "AND any(l IN labels(b) WHERE l IN $labels) "
        "RETURN gds.graph.project($g, a, b, {}, "
        "{undirectedRelationshipTypes: ['*']}) AS g"
    )
    with driver.session(database=database) as s:
        s.run("CALL gds.graph.drop($g, false) YIELD graphName RETURN graphName", g=_GRAPH).consume()
        s.run(project, g=_GRAPH, labels=labels).consume()
        s.run(
            "CALL gds.leiden.write($g, {writeProperty: 'communityId', randomSeed: 42}) "
            "YIELD communityCount RETURN communityCount",
            g=_GRAPH,
        ).single()
        rows = s.run(
            "MATCH (n) WHERE n.communityId IS NOT NULL "
            "RETURN n.communityId AS cid, coalesce(n.canonical_name, n.name) AS name, "
            "n.risk_types AS risk_types"
        )
        communities: dict[int, list[dict]] = {}
        for r in rows:
            communities.setdefault(r["cid"], []).append(
                {"name": r["name"], "risk_types": r["risk_types"] or []})
        s.run("CALL gds.graph.drop($g, false) YIELD graphName RETURN graphName", g=_GRAPH).consume()
    return communities


def dominant_risk_type(members: list[dict]) -> str:
    """Tipo de riesgo mayoritario entre los miembros de una comunidad (FR-10)."""
    c = Counter(rt for m in members for rt in m["risk_types"])
    return c.most_common(1)[0][0] if c else "generic_rm"


def summarize(communities: dict[int, list[dict]], summarizer) -> dict[int, dict]:
    """Resume cada comunidad. `summarizer(names, dominant)->str` es inyectable
    (Sonnet en producción; un doble en tests). Devuelve {cid: {summary, dominant}}."""
    out: dict[int, dict] = {}
    for cid, members in communities.items():
        dom = dominant_risk_type(members)
        names = [m["name"] for m in members]
        out[cid] = {"summary": summarizer(names, dom), "dominant_risk_type": dom,
                    "size": len(members)}
    return out


def write_communities(driver, summaries: dict[int, dict], level: int = 0,
                      database: str = "neo4j") -> None:
    """MERGE de nodos Community + aristas IN_COMMUNITY (idempotente, AD-8)."""
    with driver.session(database=database) as s:
        for cid, info in summaries.items():
            s.run(
                "MERGE (c:Community {level: $level, community_id: $cid}) "
                "SET c.summary = $summary, c.dominant_risk_type = $dom, c.size = $size",
                level=level, cid=cid, summary=info["summary"],
                dom=info["dominant_risk_type"], size=info["size"],
            )
            s.run(
                "MATCH (c:Community {level: $level, community_id: $cid}) "
                "MATCH (n) WHERE n.communityId = $cid "
                "MERGE (n)-[:IN_COMMUNITY {level: $level}]->(c)",
                level=level, cid=cid,
            )
