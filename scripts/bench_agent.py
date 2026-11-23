"""Banco de latencia: router de un disparo vs. agente (RNF-02 del SPEC agéntico).

Responde la pregunta que el SPEC exige documentar: **cuánto cuesta en tiempo
haber pasado de decidir una vez a decidir varias**, y si el caso común sigue
siendo tan barato como antes (RNF-03).

Mide tres configuraciones sobre los MISMOS stores vivos y las mismas preguntas:

  A. `single`     — router + una recuperación. El comportamiento de antes.
  B. `agent-heur` — bucle del agente con política determinista. Aísla el coste
                    de ITERAR, sin ninguna llamada extra a un LLM.
  C. `agent-llm`  — bucle del agente con política LLM y planificador. La latencia
                    real de producción, incluidas las llamadas de decisión.

La síntesis se excluye de las tres: es idéntica en todas (mismo sintetizador,
mismos fragmentos) y su latencia —dominada por el proveedor— enmascararía por
completo la diferencia que se quiere medir. Se cronometra aparte, una vez, para
poder situar el resto en contexto.

Uso:
    python scripts/bench_agent.py                 # A y B (gratis)
    python scripts/bench_agent.py --llm           # A, B y C (gasta tokens)
    python scripts/bench_agent.py --repeats 5

Nota sobre la caché: el sintetizador y la política comparten la caché SQLite por
contenido. Una segunda pasada sobre las mismas preguntas mediría aciertos de
caché, no latencia real, así que `--repeats` cronometra la recuperación (que no
se cachea) y el modo `--llm` avisa de que la primera pasada es la representativa.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent / "rag_risk_pipeline"
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))


# Preguntas representativas de cada forma de consulta. La etiqueta `cross` marca
# el opt-in explícito del usuario: sin él, el agente no puede cruzar tipos.
QUESTIONS = [
    # --- Un solo tema: el caso común, el que NO debe encarecerse (RNF-03) ---
    ("simple", "¿Cómo se calcula el Value at Risk?", False),
    ("simple", "¿Qué es el riesgo de crédito de contraparte?", False),
    ("simple", "What is the liquidity coverage ratio under Basel III?", False),
    ("simple", "¿Qué es la duración modificada de un bono?", False),
    ("simple", "How is expected shortfall different from VaR?", False),
    # --- Temática: debería resolverse por resúmenes de comunidad ---
    ("global", "¿Qué dice el corpus sobre el riesgo operacional?", False),
    ("global", "Resume los temas principales del riesgo de liquidez.", False),
    # --- Cruzada con opt-in: donde el agente puede dar más de un salto ---
    ("cross", "¿Cómo el riesgo de mercado amplifica el de liquidez?", True),
    ("cross", "How does liquidity risk transmit into operational risk?", True),
    ("cross", "¿Cómo se propaga el riesgo de contraparte al riesgo de crédito?", True),
    # --- Multi-parte: la que dispara la descomposición ---
    ("multi", "¿Qué es el VaR? ¿Y además qué es la LGD en riesgo de crédito?", False),
]


def build_everything(with_llm: bool):
    """Cablea los stores vivos una sola vez y devuelve las tres configuraciones."""
    from qdrant_client import QdrantClient
    from neo4j import GraphDatabase

    from adapters.cache.sqlite import SqliteCache
    from adapters.llm.chat import build_chat
    from adapters.neo4j.upsert import Neo4jGraphStore
    from adapters.qdrant.store import QdrantVectorStore
    from domain.config import Settings
    from pipeline.classify import ZeroShotRiskClassifier
    from pipeline.ingest_qdrant import embed, get_model
    from retrieval.cross_risk import CrossRiskRetriever
    from retrieval.global_ import GlobalRetriever
    from retrieval.local import LocalRetriever
    from retrieval.router import QueryRouter

    settings = Settings.load()
    print("· cargando bge-m3 (fuera de la medición)…", flush=True)
    model = get_model()
    embed_fn = lambda texts: embed(model, texts)          # noqa: E731
    classifier = ZeroShotRiskClassifier(embed_fn)

    vs = QdrantVectorStore(QdrantClient(url=settings.qdrant_url, timeout=60.0),
                           "riskrag", embed_fn)
    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password.reveal()))
    gs = Neo4jGraphStore(driver)

    router = QueryRouter(classifier)
    local, cross, glob = LocalRetriever(vs), CrossRiskRetriever(vs, gs), GlobalRetriever(gs)

    from agent.factory import build_agent

    cache = SqliteCache(settings.cache_db_path)
    # Sin sintetizador a propósito: se mide la RECUPERACIÓN, no la generación.
    agents = {"agent-heur": build_agent(router, local, cross, glob, None,
                                        use_llm_policy=False)}
    if with_llm:
        ss = settings.for_synthesis()
        agents["agent-llm"] = build_agent(router, local, cross, glob, None,
                                          chat=build_chat(ss),
                                          model=ss.model_for_synthesis(), cache=cache)
    return router, local, cross, glob, agents, settings


def run_single(query, cross_risk, router, local, cross, glob) -> dict:
    """El camino de antes: una clasificación, una recuperación."""
    from webapp.query import answer_query

    return answer_query(query, cross_risk, router, local, cross, glob, None)


def timed(fn, *args) -> tuple[float, dict]:
    t0 = time.perf_counter()
    out = fn(*args)
    return (time.perf_counter() - t0) * 1000, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true",
                    help="incluye la configuración con política LLM (gasta tokens)")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--out", default="docs/bench_agent.json")
    args = ap.parse_args()

    router, local, cross, glob, agents, settings = build_everything(args.llm)

    print("· calentando conexiones (fuera de la medición)…", flush=True)
    run_single("¿qué es el VaR?", False, router, local, cross, glob)
    for a in agents.values():
        a.answer("¿qué es el VaR?", cross_risk=False)

    configs = ["single", *agents]
    rows: list[dict] = []
    for kind, q, cr in QUESTIONS:
        print(f"\n[{kind}] {q}", flush=True)
        for cfg in configs:
            samples, last = [], None
            for _ in range(args.repeats):
                if cfg == "single":
                    ms, last = timed(run_single, q, cr, router, local, cross, glob)
                else:
                    ms, last = timed(agents[cfg].answer, q, cr)
                samples.append(ms)
            ag = (last or {}).get("agent", {})
            row = {
                "kind": kind, "question": q, "cross_risk": cr, "config": cfg,
                "median_ms": round(statistics.median(samples), 1),
                "min_ms": round(min(samples), 1), "max_ms": round(max(samples), 1),
                "answerable": bool((last or {}).get("answerable")),
                "iterations": ag.get("iterations", 1),
                "tools": ag.get("tools_used") or [(last or {}).get("mode")],
                "confidence": ag.get("confidence"),
                "decomposed": ag.get("decomposed", False),
            }
            rows.append(row)
            print(f"    {cfg:<11} {row['median_ms']:>8.1f} ms  "
                  f"hops={row['iterations']}  ok={row['answerable']}  "
                  f"{'/'.join(str(t) for t in row['tools'] if t)}", flush=True)

    # --- Coste de la síntesis, medido aparte para dar contexto -------------
    synth_ms = None
    if args.llm:
        from adapters.cache.sqlite import SqliteCache
        from adapters.llm.factory import build_synthesizer

        synth = build_synthesizer(settings, cache=SqliteCache(settings.cache_db_path))
        res = run_single("¿Cómo se calcula el Value at Risk?", False,
                         router, local, cross, glob)
        if res.get("fragments"):
            t0 = time.perf_counter()
            synth.synthesize("¿Cómo se calcula el Value at Risk?", res["fragments"])
            synth_ms = round((time.perf_counter() - t0) * 1000, 1)
            print(f"\n· síntesis (1 llamada, sin caché): {synth_ms} ms", flush=True)

    summary = summarize(rows, synth_ms)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"rows": rows, "summary": summary}, ensure_ascii=False,
                              indent=2), encoding="utf-8")
    print_summary(summary, synth_ms)
    print(f"\n· detalle en {out}")
    return 0


def summarize(rows, synth_ms) -> dict:
    """Mediana por (tipo de pregunta, configuración)."""
    out: dict = {}
    for r in rows:
        out.setdefault(r["kind"], {}).setdefault(r["config"], []).append(r)
    summary = {}
    for kind, by_cfg in out.items():
        summary[kind] = {
            cfg: {
                "median_ms": round(statistics.median([x["median_ms"] for x in xs]), 1),
                "mean_hops": round(statistics.mean([x["iterations"] for x in xs]), 2),
                "answerable": sum(x["answerable"] for x in xs),
                "n": len(xs),
            }
            for cfg, xs in by_cfg.items()
        }
    summary["_synthesis_ms"] = synth_ms
    return summary


def print_summary(summary, synth_ms) -> None:
    print("\n" + "=" * 74)
    print(f"{'tipo':<8} {'config':<12} {'mediana ms':>11} {'saltos':>8} {'respondidas':>12}")
    print("-" * 74)
    for kind, by_cfg in summary.items():
        if kind.startswith("_"):
            continue
        for cfg, s in by_cfg.items():
            print(f"{kind:<8} {cfg:<12} {s['median_ms']:>11.1f} {s['mean_hops']:>8.2f} "
                  f"{s['answerable']:>7}/{s['n']}")
    if synth_ms:
        print("-" * 74)
        print(f"síntesis (excluida de todo lo anterior): {synth_ms} ms por consulta")
    print("=" * 74)


if __name__ == "__main__":
    raise SystemExit(main())
