"""Confianza en la evidencia recuperada (SPEC agentic §5 «Confidence check»).

La *decisión* de cuándo la evidencia basta vive en el dominio, igual que el
aislamiento vive en `RiskFilter`. El agente no inventa su propio criterio: lee
este módulo. Así el umbral es una regla del proyecto y no un número escondido
dentro de un nodo de LangGraph.

Dos señales, deliberadamente simples y auditables:

  - **Calidad**: cuán fuerte es la mejor evidencia (similitud del store), medida
    en el tramo útil [umbral, 1.0] y no en [0, 1]: un 0.31 con umbral 0.30 es
    evidencia apenas admisible, no «un 31% de confianza».
  - **Cobertura**: cuántos fragmentos distintos la sostienen. Un solo fragmento
    fuerte es una coincidencia; cuatro son un tema.

No es una probabilidad calibrada y no se presenta como tal: es un criterio de
parada para el bucle de recuperación (RF-03/RF-04).
"""
from __future__ import annotations

from .contracts import Fragment

# Umbral por defecto para considerar la evidencia suficiente y dejar de iterar.
# Calibrable en eval/; se declara aquí para que no viva disperso por el agente.
CONFIDENCE_FLOOR = 0.55

# --- Piso de admisión de evidencia (CHK006, calibrado 2026-08-07) --------
#
# Similitud mínima para que un fragmento cuente como evidencia. Era 0.30
# repetido en seis sitios y sin calibrar; ahora vive aquí y sale de medir.
#
# Barrido sobre las 25 preguntas del Conjunto de Oro (una pasada sin umbral,
# cortes simulados sobre los scores reales):
#
#     corte   abstiene en las 2   respondibles vivas   recall
#     0.30           0/2                 100%           0.449
#     0.52           1/2                  96%           0.449
#     0.56           2/2                  96%           0.449   <-- elegido
#     0.60           2/2                  91%           0.348
#
# 0.56 es el único punto que se abstiene en las dos preguntas fuera del corpus
# SIN perder recall: la única respondible que cae es X02, que ya no recuperaba
# ninguno de sus chunks esperados, así que rendirse es más honesto que responder
# con fragmentos equivocados (SM-C3).
#
# ADVERTENCIA, y es seria: las dos bandas SE SOLAPAN. La mejor similitud de una
# pregunta fuera del corpus (N01, 0.557) es MAYOR que la de una pregunta legítima
# (X02, 0.514). La ventana útil mide trece milésimas —(0.557, 0.570]— y descansa
# sobre DOS ejemplos negativos. Esto no es una frontera robusta, es el mejor
# punto de operación disponible con la evidencia que hay. También se probó
# separar por "pico" (mejor menos la media del top_k) y separa aún peor: los
# negativos dan 0.019 y 0.014, y hay positivos por debajo (L01, 0.017).
# Para mejorarlo hacen falta más preguntas fuera del corpus, no otro número.
EVIDENCE_FLOOR = 0.56

# Referencia con la que se reescala la señal de calidad. NO es el piso de
# admisión, aunque durante un tiempo fueran el mismo 0.30 por casualidad.
# Separarlos es deliberado: subir esta referencia a 0.56 comprimiría el tramo
# [ref, 1] y hundiría toda confianza calculada —un fragmento de 0.68 pasaría de
# 0.50 a 0.27 de calidad—, con lo que el agente no alcanzaría CONFIDENCE_FLOOR
# casi nunca y volvería a recuperar en bucle. Recalibrar la parada del agente es
# otro trabajo, con otra evidencia (el Conjunto de Oro no mide iteraciones).
QUALITY_REFERENCE = 0.30

# Fragmentos distintos a partir de los cuales la cobertura se considera plena.
TARGET_FRAGMENTS = 4

# Peso de cada señal. La calidad manda: mucha evidencia mediocre no debe
# disfrazarse de respuesta buena.
_W_QUALITY = 0.65
_W_COVERAGE = 0.35

# Los resúmenes de comunidad (modo global) no traen `score`: no salen de una
# búsqueda densa. Se les asigna una calidad neutral explícita en vez de tratar
# el None como 0 (que haría global_summary imposible de aprobar) o como 1 (que
# lo haría siempre ganador). Es una suposición declarada, no un accidente.
_UNSCORED_QUALITY = 0.60

# Fragmentos que se promedian para la señal de calidad. Solo la cabeza: la cola
# de un top_k grande baja la media sin decir nada sobre si la respuesta está.
_QUALITY_HEAD = 3


def _quality(fragments: tuple[Fragment, ...], threshold: float) -> float:
    """Media de las mejores similitudes, reescalada al tramo [threshold, 1]."""
    scored = sorted((f.score for f in fragments if f.score is not None), reverse=True)
    if not scored:
        return _UNSCORED_QUALITY
    head = scored[:_QUALITY_HEAD]
    span = max(1e-6, 1.0 - threshold)
    normed = [min(1.0, max(0.0, (s - threshold) / span)) for s in head]
    return sum(normed) / len(normed)


def score_evidence(fragments: tuple[Fragment, ...], *, answerable: bool = True,
                   threshold: float = QUALITY_REFERENCE,
                   target_fragments: int = TARGET_FRAGMENTS) -> float:
    """Confianza en [0, 1] de un conjunto de fragmentos.

    `answerable=False` (el recuperador declaró ausencia) es 0.0 sin más: no hay
    evidencia que puntuar, y el agente debe leerlo como «prueba otra cosa».
    """
    if not answerable or not fragments:
        return 0.0
    coverage = min(1.0, len(fragments) / max(1, target_fragments))
    return round(_W_QUALITY * _quality(fragments, threshold) + _W_COVERAGE * coverage, 4)


def is_sufficient(confidence: float, floor: float = CONFIDENCE_FLOOR) -> bool:
    """¿La evidencia basta para dejar de recuperar y pasar a sintetizar?"""
    return confidence >= floor
