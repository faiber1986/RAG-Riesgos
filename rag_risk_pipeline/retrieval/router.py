"""Router de consultas (T025, FR-11).

Decide el modo (local | global | cross_risk) e infiere el `RiskFilter`. El
**aislamiento está activo por defecto** (principio I): se produce un filtro
aislado por el tipo de riesgo inferido de la consulta, salvo que se pida
`cross_risk=True` explícito, único caso en que se renuncia al aislamiento.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.ontology import curated_cross_pairs
from domain.risk_filter import RiskFilter

# Ventaja que se concede a un par de tipos que el proyecto declara cruzable
# (`seeds/risk_edges.yaml`) frente al par libre de los dos tipos más similares.
#
# Por qué hace falta: la pregunta cruzada se embebe como UNA frase, y el segundo
# prototipo más cercano suele ser ruido —`legal` y `alm` quedan cerca de casi
# cualquier texto bancario—. Medido sobre las 6 cruzadas del Conjunto de Oro, el
# tipo correcto estaba en la posición #3 a distancias de 0,0014, 0,0091 y 0,060
# del intruso: no es que el clasificador no lo vea, es que elegir dos tipos
# sueltos no es lo mismo que elegir un par.
#
# El valor cubre la mayor de esas distancias (0,060) con poco margen, y está
# calibrado sobre SEIS observaciones: revísalo cuando el Conjunto de Oro crezca.
# Subirlo hace más difícil que gane un cruce NO sembrado; bajarlo devuelve el
# problema. Es un prior, no un veto: un par no sembrado con ventaja clara gana.
SEEDED_PAIR_BONUS = 0.07

# Señales léxicas de intención cruzada (mercado amplifica liquidez, etc.).
# Públicas: el agente (`agent/policy/heuristic.py`) reutiliza este mismo léxico
# en vez de mantener una copia que se desincronizaría con el router.
CROSS_HINTS = (
    "amplifica", "amplify", "relación entre", "relacion entre", "transmite",
    "contagio", "spiral", "espiral", "wrong-way", "cómo afecta", "como afecta",
    "interacción", "interaccion", "propaga",
)
# Señales de consulta temática/global (resúmenes de comunidad).
GLOBAL_HINTS = ("qué dice", "que dice", "resume", "panorama", "en general", "temas", "overview")

_CROSS_HINTS = CROSS_HINTS      # alias retrocompatible
_GLOBAL_HINTS = GLOBAL_HINTS


@dataclass
class RouteDecision:
    mode: str                    # 'local' | 'global' | 'cross_risk'
    risk_filter: RiskFilter
    inferred_risk_type: str | None
    suggests_cross: bool = False   # la consulta PARECE cruzada; requiere opt-in
    cross_types: tuple[str, str] | None = None  # los DOS tipos en modo cruzado


class QueryRouter:
    """Clasifica la consulta e infiere el filtro. `classifier` es el zero-shot de
    risk_types (se reutiliza para inferir el tipo de la consulta)."""

    def __init__(self, classifier, cross_pairs=None) -> None:
        self._clf = classifier
        # Se cargan una vez: son seis pares de un YAML curado, no cambian entre
        # consultas. Inyectables para poder probar la regla sin tocar el seed.
        self._pairs = tuple(cross_pairs) if cross_pairs is not None else curated_cross_pairs()

    def route(self, query: str, cross_risk: bool = False,
              risk_type: str | None = None) -> RouteDecision:
        q = query.lower()

        # Tipo de riesgo: el explícito manda; si no, se infiere del texto.
        if risk_type is None:
            _, risk_type = self._clf.classify_text(query)

        looks_cross = any(h in q for h in _CROSS_HINTS)

        # El aislamiento SOLO se suelta con cross_risk=True EXPLÍCITO (principio I).
        # Una pista léxica jamás lo suelta por omisión: solo lo sugiere.
        if cross_risk:
            two = self.cross_pair(query)                # los dos tipos implicados
            return RouteDecision("cross_risk", RiskFilter.crossing(),
                                 inferred_risk_type=risk_type, suggests_cross=looks_cross,
                                 cross_types=two)

        if any(h in q for h in _GLOBAL_HINTS):
            return RouteDecision("global", RiskFilter.isolated(risk_type),
                                 inferred_risk_type=risk_type, suggests_cross=looks_cross)

        # Por defecto: local, aislado por el tipo inferido (principio I).
        return RouteDecision("local", RiskFilter.isolated(risk_type),
                             inferred_risk_type=risk_type, suggests_cross=looks_cross)

    def cross_pair(self, query: str) -> tuple[str, str]:
        """Los DOS tipos de una consulta cruzada, elegidos como par.

        Se puntúa cada par candidato por la suma de las similitudes de sus dos
        tipos y se compara el mejor par **sembrado** contra el par **libre** (los
        dos tipos más similares, sin restricción). El sembrado gana si queda a
        menos de `SEEDED_PAIR_BONUS`.

        La alternativa —restringir la elección a los pares sembrados— sería más
        limpia de escribir y peor de usar: una pregunta sobre un cruce que nadie
        sembró (operativo→liquidez, por ejemplo) recibiría el par sembrado más
        cercano y se respondería otra cosa. Con el prior, ese caso sigue vivo:
        solo tiene que ganar por algo más que un empate técnico.

        Si el clasificador no expone similitudes se cae a `top_types`, que es el
        comportamiento anterior: la mejora es opcional, no un requisito nuevo
        para cualquier clasificador que quiera enchufarse aquí.
        """
        scores_fn = getattr(self._clf, "type_scores", None)
        if scores_fn is None or not self._pairs:
            dos = self._clf.top_types(query, k=2)
            return (dos[0], dos[1])

        scores = scores_fn(query)
        ranked = sorted(scores, key=lambda t: -scores[t])
        libre = (ranked[0], ranked[1])
        mejor = max(self._pairs, key=lambda p: sum(scores.get(t, 0.0) for t in p))
        puntua = lambda tipos: sum(scores.get(t, 0.0) for t in tipos)   # noqa: E731

        if puntua(mejor) + SEEDED_PAIR_BONUS >= puntua(libre):
            # El más similar de los dos va primero: el recorrido es bidireccional
            # (FR-14), pero el orden manda en cómo se presenta la respuesta.
            a, b = sorted(mejor, key=lambda t: -scores[t])
            return (a, b)
        return libre

    def candidate_types(self, query: str, k: int = 2) -> tuple[str, ...]:
        """Los `k` tipos de riesgo más plausibles para la consulta, sin repetir.

        El agente los usa para explorar pares alternativos en modo cruzado. Se
        expone aquí, y no accediendo al clasificador desde fuera, para que el
        router siga siendo el único que sabe cómo se infiere un tipo.
        """
        return tuple(dict.fromkeys(self._clf.top_types(query, k=k)))
