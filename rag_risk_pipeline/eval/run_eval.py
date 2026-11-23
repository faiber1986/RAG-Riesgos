"""Evaluación reproducible del GraphRAG contra el baseline (T039).

Responde la única pregunta que importa del proyecto: **¿el grafo aporta algo, o
bastaba con la búsqueda densa?** Para eso corre las mismas preguntas del
Conjunto de Oro por dos sistemas —GraphRAG y `VectorOnlyRetriever` (AD-13)— y
compara.

Dos capas de medida, deliberadamente separadas:

**1. Determinista (gratis, siempre).** No usa juez ni LLM. Aprovecha que el
Conjunto de Oro guarda el `chunk_id` de cada referencia, así que la recuperación
se comprueba por IDENTIDAD y no por parecido: o el chunk esperado salió, o no.
De aquí salen SM-1, SM-3, SM-6 y SM-8. Un número que no depende de un juez es un
número que no se mueve entre ejecuciones.

**2. RAGAS con juez (opt-in, `--judge`, gasta tokens).** `faithfulness`,
`context_recall` y `context_precision` con Sonnet vía LangChain. Mide lo que la
capa determinista no puede: si la respuesta redactada se sostiene sobre los
fragmentos o se los inventa (FR-19, SM-2). LangChain y RAGAS solo se importan
aquí dentro y solo en este modo (AD-12): `test_architecture` falla el build si
aparecen fuera de `eval/`.

Sobre la honestidad de la comparación (FR-20):

- El baseline va **sin filtro** en las cruzadas, con todo el corpus a la vista.
- El GraphRAG infiere el par de tipos con su **router real**, no con el par que
  el Conjunto de Oro conoce. Pasarle la respuesta sería inclinar la balanza a
  favor de lo que se quiere demostrar; si el router se equivoca, eso es un fallo
  del sistema y debe contarlo. Los desajustes se reportan como diagnóstico.
- Ambos comparten sintetizador, umbral y presupuesto de fragmentos. La única
  diferencia entre las dos columnas es el grafo.

Uso:
    python rag_risk_pipeline/eval/run_eval.py                # determinista (gratis)
    python rag_risk_pipeline/eval/run_eval.py --judge        # + RAGAS (gasta tokens)
    python rag_risk_pipeline/eval/run_eval.py --sm8-only     # solo el reparto de tipos
    python rag_risk_pipeline/eval/run_eval.py --only X01,X02

Salida por consola y JSON en `artifacts/eval/`. Código de salida 1 si falla
algún criterio primario: así sirve de compuerta y no solo de informe.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

# La consola de Windows llega en cp1252 y se come los acentos del informe. El
# informe ES el producto de este script: que salga ilegible no es cosmético.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import yaml  # noqa: E402

from domain.contracts import RetrievalResult  # noqa: E402
from domain.ontology import RESIDUAL_RISK_TYPE  # noqa: E402
from retrieval.vector_baseline import VectorOnlyRetriever  # noqa: E402

_GOLDEN = Path(__file__).resolve().parent / "golden_set.yaml"
_OUT_DIR = _PKG.parent / "artifacts" / "eval"

# Umbrales de los Success Criteria (spec.md §Success Criteria). Viven aquí como
# constantes con nombre para que el informe diga "SM-3: 0,21 ≥ 0,15 ✓" y no
# obligue a nadie a recordar cuál era el listón.
SM1_BOTH_SIDES_MIN = 0.90       # fragmentos de ambos tipos en cruzadas
SM2_FAITHFULNESS_MIN = 0.90     # fidelidad (requiere --judge)
SM3_GRAPH_OVER_BASELINE = 0.15  # ventaja absoluta en recuperación cruzada
SM6_DISCOVERED_EDGES_MIN = 0.30 # aristas descubiertas por el LLM, no sembradas
SM8_GENERIC_RM_MAX = 0.40       # fracción del corpus en la clase residual


# --- Conjunto de Oro -----------------------------------------------------

def load_golden(path: Path = _GOLDEN) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def expected_chunks(q: dict) -> set[str]:
    return {e["chunk_id"] for e in q.get("expected", [])}


# --- Ejecución de una pregunta ------------------------------------------

def route_once(router, q: dict):
    """Una sola clasificación por pregunta, compartida por las dos columnas.

    Que ambos sistemas partan de la MISMA decisión del router es lo que hace que
    la diferencia entre columnas sea el grafo y no el clasificador. Si cada uno
    enrutase por su cuenta, un acierto del router en una y un fallo en la otra
    se contarían como mérito del grafo.
    """
    return router.route(q["question"], cross_risk=(q["mode"] == "cross"))


def ask_graphrag(components, q: dict, decision=None) -> RetrievalResult:
    """Camino real del sistema: el router decide, no el Conjunto de Oro."""
    router, local, cross, glob = components
    cross_risk = q["mode"] == "cross"
    decision = decision if decision is not None else route_once(router, q)

    if cross_risk:
        pair = decision.cross_types or ()
        if len(pair) < 2:
            return RetrievalResult(answerable=False, mode_used="cross_risk")
        return cross.retrieve(q["question"], pair[0], pair[1])
    if q["mode"] == "global" and glob is not None:
        return glob.retrieve(q["question"], decision.risk_filter)
    return local.retrieve(q["question"], decision.risk_filter)


def ask_baseline(baseline: VectorOnlyRetriever, q: dict, decision=None) -> RetrievalResult:
    """El baseline, con el aislamiento que le corresponde según AD-13.

    En cruzadas va SIN filtro —para que pueda devolver ambos lados y tenga
    opción real de ganar (FR-20)—; en locales va CON él, usando el tipo que
    infirió el mismo router que sirvió al GraphRAG. Dejarlo sin filtro también
    en locales le regalaría recall: acertaría el pasaje incluso cuando el
    clasificador se equivoca, y la comparación pasaría a medir "filtrar o no"
    en vez de "grafo o no".
    """
    mode = {"cross": "cross_risk", "global": "global", "local": "local"}[q["mode"]]
    if mode == "cross_risk":
        return baseline.retrieve(q["question"], mode=mode, cross_risk=True)
    risk_type = getattr(decision, "inferred_risk_type", None) if decision else None
    return baseline.retrieve(q["question"], mode=mode, risk_type=risk_type)


# --- Métricas deterministas ---------------------------------------------

def provenance_recall(result: RetrievalResult, expected: set[str]) -> float | None:
    """Fracción de los chunks esperados que el sistema recuperó, por identidad.

    `None` cuando no hay referencia con la que comparar (preguntas no
    respondibles): promediarlo como 0 castigaría por no encontrar lo que no
    existe. Si el sistema devuelve fragmentos sin `chunk_id` (un resumen de
    comunidad), esos no cuentan como acierto: no son el chunk pedido.
    """
    if not expected:
        return None
    got = {f.chunk_id for f in result.fragments if f.chunk_id}
    return len(got & expected) / len(expected)


def both_sides(result: RetrievalResult, pair: list[str]) -> bool:
    """SM-1: ¿hay fragmentos de LOS DOS tipos del par?"""
    tipos = {rt for f in result.fragments for rt in f.risk_types}
    return all(rt in tipos for rt in pair)


def discovered_edge_ratio(results: list[RetrievalResult]) -> tuple[float | None, int, int]:
    """SM-6: fracción de aristas NO sembradas entre las que sostienen respuestas.

    Devuelve (ratio, descubiertas, total). `None` si no hubo ni una arista: no es
    un 0% —que significaría "todas sembradas"—, es ausencia de medida, y
    confundirlos haría pasar por dato lo que es un vacío.
    """
    edges = [e for r in results for e in r.edges_traversed]
    if not edges:
        return None, 0, 0
    descubiertas = sum(1 for e in edges if not e.seeded)
    return descubiertas / len(edges), descubiertas, len(edges)


def _mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


# --- SM-8: reparto de tipos en el corpus ---------------------------------

def corpus_distribution(vector_store=None) -> tuple[dict[str, float], int, str]:
    """Reparto de `primary_risk_type` sobre el corpus (SM-8).

    Consume `pipeline.classify.distribution`, el mismo reporte que emite T021, en
    vez de recontar por su cuenta: si la definición de "reparto" cambia, cambia
    en un solo sitio. Prefiere Qdrant —es el corpus que el sistema consulta de
    verdad— y cae a los artefactos locales de ingesta si no hay store vivo.
    """
    from classify import distribution

    payloads: list[dict] = []
    origen = "qdrant"
    if vector_store is not None:
        payloads = [p for p in _scroll_payloads(vector_store)]
    if not payloads:
        origen = "artifacts"
        for f in sorted((_PKG.parent / "artifacts").glob("*/prepared.jsonl")):
            with f.open(encoding="utf-8") as fh:
                payloads.extend(json.loads(line)["payload"] for line in fh)
    if not payloads:
        return {}, 0, "sin datos"
    # `distribution` exige la clave; un chunk sin clasificar cuenta como residual,
    # que es lo que es.
    normalizados = [{"primary_risk_type": p.get("primary_risk_type") or RESIDUAL_RISK_TYPE}
                    for p in payloads]
    return distribution(normalizados), len(normalizados), origen


def _scroll_payloads(vector_store):
    """Recorre los payloads de la colección sin traerse los vectores."""
    client = getattr(vector_store, "_client", None)
    nombre = getattr(vector_store, "_collection", None)
    if client is None or nombre is None:
        return
    offset = None
    while True:
        puntos, offset = client.scroll(collection_name=nombre, limit=1000,
                                       offset=offset, with_payload=True,
                                       with_vectors=False)
        for p in puntos:
            yield p.payload or {}
        if offset is None:
            return


# --- RAGAS (opt-in) ------------------------------------------------------

def run_ragas(muestras: list[dict], modelo_juez: str, api_key: str) -> dict:
    """`faithfulness`, `context_recall` y `context_precision` con juez Sonnet.

    Importa LangChain y RAGAS aquí dentro a propósito: fuera de esta función el
    proyecto no los necesita, y `--judge` es lo único que justifica instalarlos
    (AD-12).
    """
    from datasets import Dataset
    from langchain_anthropic import ChatAnthropic
    from ragas import evaluate
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import context_precision, context_recall, faithfulness

    juez = LangchainLLMWrapper(ChatAnthropic(model=modelo_juez, api_key=api_key,
                                             temperature=0.0, timeout=120))
    ds = Dataset.from_list(muestras)
    resultado = evaluate(
        ds,
        metrics=[faithfulness, context_recall, context_precision],
        llm=juez,
        # Sin embeddings propios: las tres métricas elegidas son de juicio, no
        # de similitud. Pasar un embedder invitaría a métricas que no se piden.
        raise_exceptions=False,
    )
    # RAGAS ha movido de sitio el agregado entre versiones; se prueban las dos
    # formas conocidas antes de rendirse, porque perder el resultado de una
    # corrida que YA se pagó por un cambio de API sería absurdo.
    for extraer in (lambda r: dict(r), lambda r: dict(r._repr_dict)):
        try:
            return {k: float(v) for k, v in extraer(resultado).items()
                    if isinstance(v, (int, float))}
        except Exception:                              # noqa: BLE001
            continue
    return {"error": "no se pudo leer el agregado de RAGAS", "repr": repr(resultado)[:500]}


# --- Cableado ------------------------------------------------------------

def build_systems(con_sintetizador: bool):
    """Cablea stores vivos, los tres retrievers, el baseline y el sintetizador.

    Duplica parte del cableado de `scripts/bench_agent.py` a propósito: aquel
    mide latencia y no quiere sintetizador; extraer un builder común los ataría,
    y el día que uno cambie de forma el otro se rompería sin motivo.
    """
    from neo4j import GraphDatabase
    from qdrant_client import QdrantClient

    from adapters.cache.sqlite import SqliteCache
    from adapters.llm.chat import build_chat
    from adapters.llm.synthesizer import AnswerSynthesizer
    from adapters.neo4j.upsert import Neo4jGraphStore
    from adapters.qdrant.store import QdrantVectorStore
    from classify import ZeroShotRiskClassifier
    from domain.config import Settings
    from ingest_qdrant import embed, get_model
    from retrieval.cross_risk import CrossRiskRetriever
    from retrieval.global_ import GlobalRetriever
    from retrieval.local import LocalRetriever
    from retrieval.router import QueryRouter

    settings = Settings.load()
    print("· cargando bge-m3 y abriendo los stores…", flush=True)
    modelo = get_model()
    embed_fn = lambda texts: embed(modelo, texts)          # noqa: E731

    vs = QdrantVectorStore(QdrantClient(url=settings.qdrant_url, timeout=60.0),
                           "riskrag", embed_fn)
    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password.reveal()))
    gs = Neo4jGraphStore(driver)

    componentes = (QueryRouter(ZeroShotRiskClassifier(embed_fn)),
                   LocalRetriever(vs), CrossRiskRetriever(vs, gs), GlobalRetriever(gs))
    baseline = VectorOnlyRetriever(vs)

    synth = None
    if con_sintetizador:
        ss = settings.for_synthesis()
        synth = AnswerSynthesizer(build_chat(ss), ss.model_for_synthesis(),
                                  cache=SqliteCache(settings.cache_db_path))
    return componentes, baseline, vs, synth, settings


def _fragment_dicts(result: RetrievalResult) -> list[dict]:
    return [{"document_title": f.document_title,
             "pages": f"pp. {f.page_start}-{f.page_end}",
             "text": f.text}
            for f in result.fragments]


# --- Informe -------------------------------------------------------------

def evaluate_all(golden: dict, componentes, baseline, synth=None,
                 solo: set[str] | None = None) -> dict:
    """Corre las dos columnas sobre el Conjunto de Oro y agrega las métricas."""
    preguntas = [q for q in golden["questions"] if not solo or q["id"] in solo]
    filas: list[dict] = []
    cruzadas_graph: list[RetrievalResult] = []

    for i, q in enumerate(preguntas, 1):
        # Cada pregunta son dos recuperaciones (y con --judge, dos síntesis).
        # Sin esta línea el script pasa minutos mudo y parece colgado.
        print(f"  [{i:>2}/{len(preguntas)}] {q['id']} · {q['mode']:<6} "
              f"{q['question'][:58]}", flush=True)
        esperados = expected_chunks(q)
        decision = route_once(componentes[0], q)
        g = ask_graphrag(componentes, q, decision)
        b = ask_baseline(baseline, q, decision)
        fila = {
            "id": q["id"], "mode": q["mode"],
            "answerable_esperado": q.get("answerable", True),
            "graphrag": {
                "answerable": g.answerable,
                "recall": provenance_recall(g, esperados),
                "n_fragmentos": len(g.fragments),
                "aristas": len(g.edges_traversed),
                "tipos": list(g.risk_types_touched),
            },
            "baseline": {
                "answerable": b.answerable,
                "recall": provenance_recall(b, esperados),
                "n_fragmentos": len(b.fragments),
                "aristas": len(b.edges_traversed),
                "tipos": list(b.risk_types_touched),
            },
        }
        if q["mode"] == "cross":
            par = q["risk_pair"]
            fila["graphrag"]["ambos_lados"] = both_sides(g, par)
            fila["baseline"]["ambos_lados"] = both_sides(b, par)
            # Diagnóstico: el router pudo inferir otro par. No se corrige —el
            # sistema es el que es—, pero un SM-3 malo con muchos desajustes
            # apunta al clasificador, no al grafo.
            fila["par_esperado"] = par
            fila["par_inferido"] = list(g.risk_types_touched)
            cruzadas_graph.append(g)
        if synth is not None:
            # La pregunta y su referencia viajan con la fila: el juez las
            # necesita y aparearlas después por posición se rompería en cuanto
            # `--only` filtre el conjunto.
            fila["pregunta"] = q["question"]
            fila["ground_truth"] = q["ground_truth"]
            for nombre, res in (("graphrag", g), ("baseline", b)):
                frags = _fragment_dicts(res)
                fila[nombre]["answer"] = (
                    synth.synthesize(q["question"], frags) if frags else None)
                fila[nombre]["contexts"] = [f["text"] for f in frags]
        filas.append(fila)

    return {"filas": filas, "resumen": _resumir(filas, cruzadas_graph)}


def _resumir(filas: list[dict], cruzadas_graph: list[RetrievalResult]) -> dict:
    cruz = [f for f in filas if f["mode"] == "cross"]
    respondibles = [f for f in filas if f["answerable_esperado"]]
    no_respondibles = [f for f in filas if not f["answerable_esperado"]]

    recall_cruz_g = _mean([f["graphrag"]["recall"] for f in cruz])
    recall_cruz_b = _mean([f["baseline"]["recall"] for f in cruz])
    ratio, descubiertas, total_aristas = discovered_edge_ratio(cruzadas_graph)

    return {
        "n_preguntas": len(filas),
        "recall_procedencia": {
            "graphrag": _mean([f["graphrag"]["recall"] for f in respondibles]),
            "baseline": _mean([f["baseline"]["recall"] for f in respondibles]),
        },
        "sm1_ambos_lados": (
            sum(1 for f in cruz if f["graphrag"].get("ambos_lados")) / len(cruz)
            if cruz else None),
        "sm3_ventaja_cruzada": (
            None if recall_cruz_g is None or recall_cruz_b is None
            else recall_cruz_g - recall_cruz_b),
        "sm3_detalle": {"graphrag": recall_cruz_g, "baseline": recall_cruz_b},
        "sm6_aristas_descubiertas": ratio,
        "sm6_detalle": {"descubiertas": descubiertas, "total": total_aristas},
        "abstencion_correcta": (
            sum(1 for f in no_respondibles if not f["graphrag"]["answerable"])
            / len(no_respondibles) if no_respondibles else None),
        "par_mal_inferido": sum(
            1 for f in cruz if set(f.get("par_esperado", [])) - set(f.get("par_inferido", []))),
    }


def _linea(etiqueta: str, valor, umbral=None, mayor_es_mejor=True) -> str:
    if valor is None:
        return f"  {etiqueta:<34} sin datos"
    marca = ""
    if umbral is not None:
        ok = valor >= umbral if mayor_es_mejor else valor <= umbral
        marca = f"  {'PASA' if ok else 'FALLA'} (listón {umbral:.2f})"
    return f"  {etiqueta:<34} {valor:.3f}{marca}"


def imprimir_informe(reporte: dict, sm8: tuple[dict, int, str]) -> list[str]:
    """Imprime y devuelve la lista de criterios primarios incumplidos."""
    r = reporte["resumen"]
    fallos: list[str] = []

    print("\n=== Recuperación (determinista, por chunk_id) ===")
    print(_linea("recall procedencia · GraphRAG", r["recall_procedencia"]["graphrag"]))
    print(_linea("recall procedencia · baseline", r["recall_procedencia"]["baseline"]))

    print("\n=== Criterios primarios ===")
    print(_linea("SM-1 fragmentos de ambos lados", r["sm1_ambos_lados"], SM1_BOTH_SIDES_MIN))
    print(_linea("SM-3 ventaja del grafo (cruzadas)", r["sm3_ventaja_cruzada"],
                 SM3_GRAPH_OVER_BASELINE))
    print(f"       grafo {r['sm3_detalle']['graphrag']} vs baseline {r['sm3_detalle']['baseline']}")
    print(_linea("SM-6 aristas descubiertas", r["sm6_aristas_descubiertas"],
                 SM6_DISCOVERED_EDGES_MIN))
    print(f"       {r['sm6_detalle']['descubiertas']}/{r['sm6_detalle']['total']} aristas")

    dist, n, origen = sm8
    generic = dist.get(RESIDUAL_RISK_TYPE, 0.0)
    print(f"\n=== SM-8 · reparto de tipos ({n} chunks, fuente: {origen}) ===")
    print(_linea(f"fracción {RESIDUAL_RISK_TYPE}", generic, SM8_GENERIC_RM_MAX,
                 mayor_es_mejor=False))
    for tipo, frac in sorted(dist.items(), key=lambda kv: -kv[1]):
        print(f"    {tipo:<14} {frac:6.1%}")

    print("\n=== Diagnóstico ===")
    print(f"  abstención correcta en las no respondibles: {r['abstencion_correcta']}")
    print(f"  cruzadas con el par mal inferido por el router: {r['par_mal_inferido']}")

    for nombre, valor, umbral, mayor in (
            ("SM-1", r["sm1_ambos_lados"], SM1_BOTH_SIDES_MIN, True),
            ("SM-3", r["sm3_ventaja_cruzada"], SM3_GRAPH_OVER_BASELINE, True),
            ("SM-6", r["sm6_aristas_descubiertas"], SM6_DISCOVERED_EDGES_MIN, True),
            ("SM-8", generic if n else None, SM8_GENERIC_RM_MAX, False)):
        if valor is None:
            continue
        if not (valor >= umbral if mayor else valor <= umbral):
            fallos.append(nombre)
    return fallos


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluación GraphRAG vs baseline (T039)")
    ap.add_argument("--judge", action="store_true",
                    help="añade RAGAS con juez Sonnet (gasta tokens)")
    ap.add_argument("--sm8-only", action="store_true",
                    help="solo el reparto de tipos del corpus; no consulta nada")
    ap.add_argument("--only", default="", help="ids concretos separados por coma")
    ap.add_argument("--out", default="", help="ruta del JSON de salida")
    args = ap.parse_args(argv)

    if args.sm8_only:
        dist, n, origen = corpus_distribution(None)
        generic = dist.get(RESIDUAL_RISK_TYPE, 0.0)
        print(f"{n} chunks (fuente: {origen})")
        for tipo, frac in sorted(dist.items(), key=lambda kv: -kv[1]):
            print(f"  {tipo:<14} {frac:6.1%}")
        print(_linea(f"SM-8 fracción {RESIDUAL_RISK_TYPE}", generic,
                     SM8_GENERIC_RM_MAX, mayor_es_mejor=False))
        return 0 if generic <= SM8_GENERIC_RM_MAX else 1

    golden = load_golden()
    solo = {x.strip() for x in args.only.split(",") if x.strip()}
    inicio = time.perf_counter()
    componentes, baseline, vs, synth, _ = build_systems(con_sintetizador=args.judge)
    reporte = evaluate_all(golden, componentes, baseline, synth, solo or None)

    if args.judge:
        # El juez se ancla a Sonnet de Anthropic aunque la ingesta o la síntesis
        # corran en otro proveedor: si el juez cambia entre ejecuciones, las
        # cifras dejan de ser comparables y la evaluación deja de ser
        # reproducible, que es justo lo que FR-19 pide.
        from domain.config import Settings

        juez_settings = Settings.load(provider="anthropic")
        modelo_juez = juez_settings.model_for("medium")
        clave_juez = juez_settings.require_api_key()
        for sistema in ("graphrag", "baseline"):
            sub = [{"question": f["pregunta"], "answer": f[sistema]["answer"],
                    "contexts": f[sistema]["contexts"],
                    "ground_truth": f["ground_truth"]}
                   for f in reporte["filas"] if f[sistema].get("answer")]
            if sub:
                reporte.setdefault("ragas", {})[sistema] = run_ragas(
                    sub, modelo_juez, clave_juez)
        print("\n=== RAGAS (juez) ===")
        print(json.dumps(reporte.get("ragas", {}), indent=2, ensure_ascii=False))

    fallos = imprimir_informe(reporte, corpus_distribution(vs))
    reporte["duracion_s"] = round(time.perf_counter() - inicio, 1)
    reporte["fallos"] = fallos

    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destino = Path(args.out) if args.out else _OUT_DIR / f"report-{marca}.json"
    destino.write_text(json.dumps(reporte, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nInforme: {destino}")

    if fallos:
        print(f"CRITERIOS INCUMPLIDOS: {', '.join(fallos)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
