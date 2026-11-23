"""Escritura idempotente al grafo (T014, AD-8, principio II).

Toda escritura es `MERGE` sobre clave de negocio; ninguna unidad emite `CREATE`.
Reingerir un Documento deja el grafo idéntico. La procedencia (`chunk_id`,
`doc_id`) forma parte de la clave de la arista: la misma relación afirmada por
dos chunks son dos aristas.

Los constructores de Cypher son funciones puras (testeables sin driver); la
clase `Neo4jGraphStore` los ejecuta contra una sesión.
"""
from __future__ import annotations

import re

from domain.contracts import Edge, Entity
from domain.ontology import MERGE_KEYS

_SAFE_LABEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check_label(label: str) -> str:
    """Un label/tipo de relación va interpolado (no parametrizable en Cypher);
    se valida contra una allowlist de identificadores para evitar inyección."""
    if not _SAFE_LABEL.match(label):
        raise ValueError(f"Label/tipo no seguro para interpolar en Cypher: {label!r}")
    return label


# Clave de propiedad de cada extremo según el tipo de arista (data-model.md).
# RiskType se empareja por `name`, Chunk por `chunk_id`, Formula por
# `canonical_latex`, el resto de Entidades por `canonical_name`. Emparejar por la
# clave correcta (sin fijar label) es seguro porque cada propiedad-clave es
# exclusiva de su tipo de nodo.
EDGE_ENDPOINT_KEYS: dict[str, tuple[str, str]] = {
    "MEASURES": ("canonical_name", "name"),        # Concept -> RiskType
    "APPLIES_TO": ("canonical_name", "name"),       # Model -> RiskType
    "COMPUTES": ("canonical_latex", "canonical_name"),  # Formula -> Concept
    "INPUT_TO": ("canonical_name", "canonical_name"),
    "ASSUMES": ("canonical_name", "canonical_name"),
    "GOVERNED_BY": ("canonical_name", "canonical_name"),
    "DEFINED_IN": ("canonical_name", "chunk_id"),   # Entidad -> Chunk
    "AMPLIFIES": ("name", "name"),                   # RiskType -> RiskType (semilla)
    "TRANSMITS_TO": ("name", "name"),
}


def endpoint_keys_for(edge_type: str) -> tuple[str, str]:
    """(source_key, target_key) para un tipo de arista. Falla en voz alta si es
    desconocido en vez de emparejar por un default silencioso (principio IV)."""
    try:
        return EDGE_ENDPOINT_KEYS[edge_type]
    except KeyError as exc:
        raise ValueError(f"Tipo de arista sin extremos definidos: {edge_type}") from exc


def entity_merge_cypher(entity: Entity) -> tuple[str, dict]:
    """MERGE de un nodo Entidad sobre su clave de negocio (AD-8).

    El label ya codifica el tipo; las claves de `MERGE_KEYS` que no son 'type'
    forman la clave del MERGE.
    """
    label = _check_label(entity.type)
    if entity.type == "Formula" and not entity.canonical_latex:
        raise ValueError(
            "Formula sin canonical_latex: haría MERGE sobre clave null y "
            "colapsaría fórmulas distintas (FR-8). Use la forma canónica textual."
        )
    key_fields = tuple(k for k in MERGE_KEYS[entity.type] if k != "type")

    props = {
        "canonical_name": entity.canonical_name,
        "risk_types": list(entity.risk_types),
        "primary_risk_type": entity.primary_risk_type,
        "aliases": list(entity.aliases),
    }
    if entity.type == "Formula":
        props["canonical_latex"] = entity.canonical_latex
        props["canonicalization"] = entity.canonicalization

    key_clause = ", ".join(f"{k}: ${k}" for k in key_fields)
    query = (
        f"MERGE (n:{label} {{{key_clause}}})\n"
        f"SET n += $props\n"
        f"RETURN n"
    )
    params = {k: props[k] for k in key_fields}
    params["props"] = props
    return query, params


def edge_merge_cypher(
    edge: Edge,
    source_label: str = "",
    source_key: str = "canonical_name",
    target_label: str = "",
    target_key: str = "canonical_name",
) -> tuple[str, dict]:
    """MERGE de una arista con procedencia en la clave (principio II).

    `source_label`/`target_label` vacíos permiten emparejar por propiedad sin
    fijar el label (útil cuando la extracción refiere entidades por
    `canonical_name` sin conocer su tipo). Los endpoints se refinan en el
    cableado de T023/T026.
    """
    rel = _check_label(edge.type)
    src = f":{_check_label(source_label)}" if source_label else ""
    tgt = f":{_check_label(target_label)}" if target_label else ""

    set_props: dict = {"doc_id": edge.doc_id}
    if edge.confidence is not None:
        set_props["confidence"] = edge.confidence
    if edge.mechanism is not None:
        set_props["mechanism"] = edge.mechanism
    if edge.source_ref is not None:
        set_props["source_ref"] = edge.source_ref
    set_props["seeded"] = edge.seeded

    query = (
        f"MATCH (s{src} {{{source_key}: $__source}}), (t{tgt} {{{target_key}: $__target}})\n"
        f"MERGE (s)-[r:{rel} {{chunk_id: $__chunk_id}}]->(t)\n"
        f"SET r += $__props\n"
        f"RETURN r"
    )
    params = {
        "__source": edge.source,
        "__target": edge.target,
        "__chunk_id": edge.chunk_id,
        "__props": set_props,
    }
    return query, params


def risk_type_merge_cypher(name: str) -> tuple[str, dict]:
    """MERGE de un nodo RiskType semilla (clave: name)."""
    return "MERGE (rt:RiskType {name: $name}) RETURN rt", {"name": name}


def seed_edge_cypher(edge: Edge) -> tuple[str, dict]:
    """MERGE de una arista cruzada RiskType→RiskType, emparejando por `name`.

    Procedencia sentinela obligatoria (principio II): `doc_id="seed"`,
    `chunk_id="seed::…"`. Lleva mechanism + source_ref en vez de confidence.
    """
    rel = _check_label(edge.type)
    query = (
        "MATCH (s:RiskType {name: $__source}), (t:RiskType {name: $__target})\n"
        f"MERGE (s)-[r:{rel} {{chunk_id: $__chunk_id, mechanism: $__mechanism}}]->(t)\n"
        "SET r.doc_id = $__doc_id, r.source_ref = $__source_ref, r.seeded = true\n"
        "RETURN r"
    )
    params = {
        "__source": edge.source,
        "__target": edge.target,
        "__chunk_id": edge.chunk_id,
        "__mechanism": edge.mechanism,
        "__doc_id": edge.doc_id,
        "__source_ref": edge.source_ref,
    }
    return query, params


# Constraints de unicidad que reflejan las claves de MERGE (idempotencia dura).
def uniqueness_constraints() -> list[str]:
    stmts: list[str] = []
    for label, keys in MERGE_KEYS.items():
        props = [k for k in keys if k != "type"]
        cols = ", ".join(f"n.{p}" for p in props)
        name = f"uniq_{label.lower()}"
        stmts.append(
            f"CREATE CONSTRAINT {name} IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE ({cols}) IS UNIQUE"
        )
    return stmts


class Neo4jGraphStore:
    """Implementa el puerto GraphStore. Recibe un driver ya construido (DI)."""

    def __init__(self, driver, database: str = "neo4j") -> None:
        self._driver = driver
        self._db = database

    def apply_constraints(self) -> None:
        with self._driver.session(database=self._db) as s:
            for stmt in uniqueness_constraints():
                s.run(stmt)

    def upsert_entities(self, entities: list[Entity]) -> None:
        with self._driver.session(database=self._db) as s:
            for e in entities:
                q, p = entity_merge_cypher(e)
                s.run(q, p)

    def upsert_edges(self, edges: list[Edge]) -> None:
        with self._driver.session(database=self._db) as s:
            for e in edges:
                source_key, target_key = endpoint_keys_for(e.type)
                q, p = edge_merge_cypher(e, source_key=source_key, target_key=target_key)
                s.run(q, p)

    def cross_risk_edges(self, type_a: str, type_b: str) -> list[dict]:
        """Aristas RiskType→RiskType entre dos tipos, en AMBOS sentidos (FR-14).

        Devuelve dicts {source, type, target, mechanism, source_ref}.
        """
        q = (
            "MATCH (s:RiskType)-[r]->(t:RiskType)\n"
            "WHERE s.name IN [$a,$b] AND t.name IN [$a,$b] AND s.name <> t.name\n"
            "  AND type(r) IN ['AMPLIFIES','TRANSMITS_TO']\n"
            "RETURN s.name AS source, type(r) AS type, t.name AS target,\n"
            "       r.mechanism AS mechanism, r.source_ref AS source_ref,\n"
            # Se devuelve la marca en vez de darla por supuesta. Hoy toda arista
            # RiskType->RiskType es semilla (principio III: el LLM no las crea),
            # pero que lo diga el dato y no el código es lo que permite a SM-6
            # contar aristas descubiertas sin creerse una constante.
            "       coalesce(r.seeded, true) AS seeded"
        )
        with self._driver.session(database=self._db) as s:
            return [dict(rec) for rec in s.run(q, a=type_a, b=type_b)]

    def communities_by_risk_type(self, risk_type: str, level: int = 0) -> list[dict]:
        """Resúmenes de comunidad cuyo tipo dominante es `risk_type` (FR-13).

        Devuelve dicts {community_id, summary, dominant_risk_type, size}.
        """
        q = (
            "MATCH (c:Community {level: $level, dominant_risk_type: $rt}) "
            "RETURN c.community_id AS community_id, c.summary AS summary, "
            "c.dominant_risk_type AS dominant_risk_type, c.size AS size "
            "ORDER BY c.size DESC"
        )
        with self._driver.session(database=self._db) as s:
            return [dict(r) for r in s.run(q, level=level, rt=risk_type)]

    def entity_path(self, type_a: str, type_b: str, max_hops: int = 4) -> list[str]:
        """Camino más corto entre una entidad de `type_a` y una de `type_b` a
        través del grafo de entidades (fallback de FR-14 cuando no hay arista
        directa). Devuelve la lista de nombres del camino, o [] si no hay."""
        q = (
            "MATCH (ea)-[:MEASURES|APPLIES_TO]->(:RiskType {name:$a}),\n"
            "      (eb)-[:MEASURES|APPLIES_TO]->(:RiskType {name:$b})\n"
            # Una entidad puede medir AMBOS tipos de riesgo (p.ej. un ratio que
            # aplica a liquidez y a operacional). Sin este filtro, `ea` y `eb`
            # se enlazan al MISMO nodo y shortestPath aborta la consulta entera
            # (Neo.DatabaseError: start and end nodes are the same). Además, un
            # camino de un nodo a sí mismo no es un camino transitivo entre dos
            # tipos: es una entidad compartida, que no es lo que FR-14 busca.
            "WHERE ea <> eb\n"
            f"MATCH p = shortestPath((ea)-[*..{max_hops}]-(eb))\n"
            "RETURN [n IN nodes(p) | coalesce(n.canonical_name, n.name)] AS names\n"
            "ORDER BY length(p) LIMIT 1"
        )
        with self._driver.session(database=self._db) as s:
            rec = s.run(q, a=type_a, b=type_b).single()
            return rec["names"] if rec else []

    def entity_path_edges(self, type_a: str, type_b: str, max_hops: int = 4) -> list[dict]:
        """El mismo camino transitivo, pero devuelto como ARISTAS con procedencia.

        `entity_path` devuelve nombres de nodos, que sirven para enseñar el camino
        pero no para auditarlo: no dicen por qué relación se pasó de un concepto
        al siguiente ni de dónde salió esa relación. SM-6 pregunta exactamente
        eso —qué fracción de las aristas que sostienen una respuesta cruzada las
        descubrió el LLM en vez de venir sembradas a mano— y no se puede
        responder contando nombres.

        Devuelve, en orden de recorrido, dicts
        {source, type, target, mechanism, seeded, chunk_id}.
        """
        q = (
            "MATCH (ea)-[:MEASURES|APPLIES_TO]->(:RiskType {name:$a}),\n"
            "      (eb)-[:MEASURES|APPLIES_TO]->(:RiskType {name:$b})\n"
            "WHERE ea <> eb\n"                          # ver nota en entity_path
            f"MATCH p = shortestPath((ea)-[*..{max_hops}]-(eb))\n"
            "WITH p ORDER BY length(p) LIMIT 1\n"
            "UNWIND relationships(p) AS r\n"
            "RETURN type(r) AS type,\n"
            "       coalesce(startNode(r).canonical_name, startNode(r).name) AS source,\n"
            "       coalesce(endNode(r).canonical_name, endNode(r).name) AS target,\n"
            "       r.mechanism AS mechanism,\n"
            # Una arista de entidades sin marca es, por construcción, extraída por
            # el LLM: la siembra solo crea RiskType->RiskType. El default es
            # `false` justo al revés que en cross_risk_edges, y por la misma razón:
            # que cada consulta declare lo que su parte del grafo sabe.
            "       coalesce(r.seeded, false) AS seeded,\n"
            "       r.chunk_id AS chunk_id"
        )
        with self._driver.session(database=self._db) as s:
            return [dict(rec) for rec in s.run(q, a=type_a, b=type_b)]

    def seed_taxonomy(self, risk_type_names: list[str], seed_edges: list[Edge]) -> None:
        """Siembra los 8 RiskType y las aristas cruzadas curadas (FR-6, FR-7)."""
        with self._driver.session(database=self._db) as s:
            for name in risk_type_names:
                q, p = risk_type_merge_cypher(name)
                s.run(q, p)
            for e in seed_edges:
                q, p = seed_edge_cypher(e)
                s.run(q, p)
