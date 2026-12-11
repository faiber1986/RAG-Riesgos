"""Página de consulta con procedencia legible (T027, FR-16, FR-17, §honestidad).

Un analista no técnico pregunta en español y recibe una respuesta que cita el
**Documento y el rango de páginas** (no un chunk_id). Si ningún fragmento supera
el umbral, la app declara «No encontré esto en el corpus» en vez de improvisar.

Hay dos caminos de respuesta, ambos puros y testeables:

  - `answer_query_agentic` — el camino por defecto. El agente (`agent/`) decide
    cuántas recuperaciones necesita la pregunta y devuelve, además del contrato
    de siempre, la ruta de decisión que siguió.
  - `answer_query` — el camino de un solo disparo de toda la vida. Se conserva
    intacto: sirve de reserva si el agente no está cableado y es la referencia
    contra la que se mide la latencia añadida (`{"agent": false}` en el POST).

El retriever, el router y el agente se cablean de forma perezosa (sin abrir
conexiones al importar).
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))
sys.path.insert(0, str(_PKG / "pipeline"))

# Cableado perezoso: se construye en el primer request (o se inyecta en tests).
_ROUTER = None
_RETRIEVER = None
_CROSS = None
_GLOBAL = None
_SYNTH = None
_AGENT = None
_QDRANT_PROBE = None
_NEO4J_PROBE = None


def _fragments_json(result) -> list[dict]:
    return [
        {
            "document_title": f.document_title,
            "pages": (f"pág. {f.page_start}" if f.page_start == f.page_end
                      else f"págs. {f.page_start}–{f.page_end}"),
            "page_start": f.page_start,
            "page_end": f.page_end,
            "risk_types": list(f.risk_types),
            "text": f.text,
        }
        for f in result.fragments
    ]


def _with_answer(resp: dict, query: str, synthesizer) -> dict:
    """Añade una respuesta sintetizada (generación del RAG) si hay synthesizer.
    La síntesis se funda solo en los fragmentos ya recuperados."""
    if synthesizer is not None and resp.get("fragments"):
        ans = synthesizer.synthesize(query, resp["fragments"], resp.get("mechanisms"))
        if ans:
            resp["answer"] = ans
    return resp


def answer_query(query: str, cross_risk: bool, router, retriever,
                 cross_retriever=None, global_retriever=None, synthesizer=None) -> dict:
    """Enruta y recupera; devuelve un dict JSON con procedencia legible.

    `retriever` sirve el modo local; `cross_retriever` (opcional) el cruzado
    (US2). El modo global llega después; si no hay retriever para un modo, se
    responde con honestidad en vez de fingir.
    """
    if not query or not query.strip():
        return {"answerable": False, "message": "Escribe una pregunta.", "fragments": []}

    decision = router.route(query, cross_risk=cross_risk)

    if decision.mode == "cross_risk":
        if cross_retriever is None or not decision.cross_types:
            return {"answerable": False, "mode": "cross_risk",
                    "message": "Consulta cruzada no disponible.", "fragments": []}
        a, b = decision.cross_types
        result = cross_retriever.retrieve(query, a, b)
        if not result.answerable:
            return {
                "answerable": False, "mode": "cross_risk",
                "risk_types_touched": list(result.risk_types_touched),
                "message": f"No encontré una relación entre «{a}» y «{b}» en el corpus.",
                "fragments": [],
            }
        return _with_answer({
            "answerable": True, "mode": "cross_risk",
            "risk_types_touched": list(result.risk_types_touched),
            "mechanisms": [
                {"source": e.source, "type": e.type, "target": e.target,
                 "mechanism": e.mechanism}
                for e in result.edges_traversed
            ],
            "fragments": _fragments_json(result),
        }, query, synthesizer)

    if decision.mode == "global":
        if global_retriever is None:
            return {"answerable": False, "mode": "global",
                    "message": "Búsqueda global no disponible.", "fragments": []}
        result = global_retriever.retrieve(query, decision.risk_filter)
        if not result.answerable:
            return {"answerable": False, "mode": "global",
                    "inferred_risk_type": decision.inferred_risk_type,
                    "message": "No hay resúmenes temáticos para ese tipo de riesgo en el corpus.",
                    "fragments": []}
        return _with_answer({"answerable": True, "mode": "global",
                "inferred_risk_type": decision.inferred_risk_type,
                "risk_types_touched": list(result.risk_types_touched),
                "fragments": _fragments_json(result)}, query, synthesizer)

    result = retriever.retrieve(query, decision.risk_filter)
    if not result.answerable:
        return {
            "answerable": False,
            "mode": result.mode_used,
            "inferred_risk_type": decision.inferred_risk_type,
            "suggests_cross": decision.suggests_cross,
            "message": "No encontré esto en el corpus.",
            "fragments": [],
        }

    return _with_answer({
        "answerable": True,
        "mode": result.mode_used,
        "inferred_risk_type": decision.inferred_risk_type,
        "suggests_cross": decision.suggests_cross,
        "risk_types_touched": list(result.risk_types_touched),
        "fragments": _fragments_json(result),
    }, query, synthesizer)


def answer_query_agentic(query: str, cross_risk: bool, agent) -> dict:
    """Camino agéntico: el agente decide cuántas recuperaciones hacen falta.

    Devuelve el MISMO contrato que `answer_query` (modo, fragmentos con
    procedencia legible, mensaje honesto ante la ausencia) más un bloque
    `agent` con la ruta de decisión. `answer_query` se conserva intacta: los
    tres modos siguen existiendo por separado y sirven de camino de reserva si
    el agente no está cableado (no-goal §4 del SPEC).
    """
    return agent.answer(query, cross_risk=cross_risk)


def _build():
    """Construye los tres recuperadores contra los stores vivos (perezoso)."""
    from qdrant_client import QdrantClient
    from neo4j import GraphDatabase

    from domain.config import Settings
    from pipeline.classify import ZeroShotRiskClassifier
    from pipeline.ingest_qdrant import get_model, embed  # reutilizado
    from adapters.qdrant.store import QdrantVectorStore
    from adapters.neo4j.upsert import Neo4jGraphStore
    from adapters.cache.sqlite import SqliteCache
    from adapters.llm.factory import build_synthesizer
    from retrieval.local import LocalRetriever
    from retrieval.cross_risk import CrossRiskRetriever
    from retrieval.global_ import GlobalRetriever
    from retrieval.router import QueryRouter

    settings = Settings.load()
    model = get_model()
    embed_fn = lambda texts: embed(model, texts)          # noqa: E731
    classifier = ZeroShotRiskClassifier(embed_fn)
    vs = QdrantVectorStore(QdrantClient(url=settings.qdrant_url, timeout=60.0), "riskrag", embed_fn)
    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password.reveal()))
    gs = Neo4jGraphStore(driver)
    # Síntesis con el modelo barato del proveedor activo, con caché de respuestas:
    # la misma pregunta sobre los mismos fragmentos no se re-factura (este es el
    # gasto que se paga cada día, a diferencia de la ingesta).
    cache = SqliteCache(settings.cache_db_path)
    synth = build_synthesizer(settings, cache=cache)

    router = QueryRouter(classifier)
    local = LocalRetriever(vs)
    cross = CrossRiskRetriever(vs, gs)
    glob = GlobalRetriever(gs)

    # El agente razona y descompone con el mismo modelo barato de la síntesis:
    # ni un proveedor nuevo ni una clave nueva. Comparte la caché, así que una
    # decisión ya tomada sobre la misma pregunta no se vuelve a facturar.
    from agent.factory import build_agent
    from agent.trace import build_tracer
    from adapters.llm.chat import build_chat
    from webapp.telemetry import METRICS, PrometheusMetricsTracer

    synth_settings = settings.for_synthesis()
    METRICS.build_info.set(
        1.0,
        version=settings.app_version,
        synth_provider=synth_settings.provider.name,
    )
    try:
        agent_chat = build_chat(synth_settings)
        agent_model = synth_settings.model_for_synthesis()
    except Exception:                                  # noqa: BLE001
        # Sin proveedor: el agente sigue en pie con la política determinista.
        agent_chat, agent_model = None, ""
    tracer = build_tracer(extra_tracers=(PrometheusMetricsTracer(METRICS),))
    agent = build_agent(router, local, cross, glob, synth, chat=agent_chat,
                        model=agent_model, cache=cache, tracer=tracer)
    return (router, local, cross, glob, synth, agent)


def set_components(router, local, cross=None, glob=None, synth=None, agent=None) -> None:
    """Inyección para tests / arranque explícito."""
    global _ROUTER, _RETRIEVER, _CROSS, _GLOBAL, _SYNTH, _AGENT
    _ROUTER, _RETRIEVER, _CROSS, _GLOBAL, _SYNTH = router, local, cross, glob, synth
    _AGENT = agent


def set_readiness_probes(qdrant_probe=None, neo4j_probe=None) -> None:
    """Inyección de sondas de conectividad para tests unitarios de `/readyz`."""
    global _QDRANT_PROBE, _NEO4J_PROBE
    _QDRANT_PROBE, _NEO4J_PROBE = qdrant_probe, neo4j_probe


def _corpus_stats() -> dict:
    """Tamaño del corpus para la cabecera de la UI. Tolera stores caídos."""
    from qdrant_client import QdrantClient
    from neo4j import GraphDatabase
    from domain.config import Settings
    s = Settings.load()
    out = {"chunks": None, "entities": None, "edges": None, "communities": None}
    try:
        out["chunks"] = QdrantClient(url=s.qdrant_url, timeout=60.0).get_collection("riskrag").points_count
    except Exception:
        pass
    try:
        drv = GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password.reveal()))
        with drv.session() as ses:
            out["entities"] = ses.run("MATCH (n) WHERE n.canonical_name IS NOT NULL RETURN count(n) AS c").single()["c"]
            out["edges"] = ses.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            out["communities"] = ses.run("MATCH (c:Community) RETURN count(c) AS c").single()["c"]
        drv.close()
    except Exception:
        pass
    return out


def _register_routes(app):
    import asyncio
    import time
    from fastapi import Request
    from fastapi.responses import HTMLResponse, JSONResponse, Response
    from domain.config import Settings
    from webapp.telemetry import METRICS, PROMETHEUS_CONTENT_TYPE, check_readiness

    _KNOWN_PATHS = {"/", "/api/query", "/api/stats", "/healthz", "/health", "/readyz", "/metrics"}

    @app.middleware("http")
    async def _prometheus_http_middleware(request: Request, call_next):
        started = time.perf_counter()
        raw_path = request.url.path
        norm_path = raw_path if raw_path in _KNOWN_PATHS else "/other"
        response = await call_next(request)
        if norm_path != "/metrics":
            METRICS.record_http(
                request.method,
                norm_path,
                response.status_code,
                time.perf_counter() - started,
            )
        return response

    @app.get("/healthz")
    @app.get("/health")
    async def healthz():
        s = Settings.load()
        synth_prov = s.synth_provider_name or s.provider.name
        METRICS.build_info.set(1.0, version=s.app_version, synth_provider=synth_prov)
        return JSONResponse({
            "status": "ok",
            "service": "riskrag-webapp",
            "version": s.app_version,
            "synth_provider": synth_prov,
        })

    @app.get("/readyz")
    async def readyz():
        code, body = await asyncio.to_thread(
            check_readiness, _QDRANT_PROBE, _NEO4J_PROBE, METRICS
        )
        return JSONResponse(body, status_code=code)

    @app.get("/metrics")
    async def metrics_endpoint():
        s = Settings.load()
        synth_prov = s.synth_provider_name or s.provider.name
        METRICS.build_info.set(1.0, version=s.app_version, synth_provider=synth_prov)
        return Response(content=METRICS.render_prometheus(), media_type=PROMETHEUS_CONTENT_TYPE)

    @app.post("/api/query")
    async def api_query(payload: dict):
        global _ROUTER, _RETRIEVER, _CROSS, _GLOBAL, _SYNTH, _AGENT
        if _ROUTER is None:
            (_ROUTER, _RETRIEVER, _CROSS, _GLOBAL, _SYNTH,
             _AGENT) = await asyncio.to_thread(_build)
        q = payload.get("query", "")
        cross = bool(payload.get("cross_risk", False))
        # `agent: false` en el payload fuerza el camino de un solo disparo. Es
        # la palanca con la que se mide el antes/después de latencia (RNF-02)
        # sin tener que desplegar dos versiones.
        if _AGENT is not None and payload.get("agent", True):
            res = await asyncio.to_thread(answer_query_agentic, q, cross, _AGENT)
        else:
            t0 = time.perf_counter()
            res = await asyncio.to_thread(
                answer_query, q, cross, _ROUTER, _RETRIEVER, _CROSS, _GLOBAL, _SYNTH
            )
            METRICS.record_query_run(
                mode=str(res.get("mode") or "local"),
                risk_type=str(res.get("inferred_risk_type") or "unknown"),
                answerable=bool(res.get("answerable")),
                cross_risk=cross,
                latency_seconds=time.perf_counter() - t0,
                fragments_count=len(res.get("fragments") or []),
            )
        return JSONResponse(res)

    @app.get("/api/stats")
    async def api_stats():
        res = await asyncio.to_thread(_corpus_stats)
        return JSONResponse(res)

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return _PAGE

    return app


# La app solo se construye si FastAPI está instalado; answer_query no lo necesita
# (higiene hexagonal: la lógica no depende del framework web).
try:
    from fastapi import FastAPI

    app = _register_routes(FastAPI(title="RiskRAG — Consulta"))
except ImportError:  # pragma: no cover
    app = None


_PAGE = """<!doctype html><html lang=es><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>RiskRAG</title>
<style>
 :root{
   --bg:#f6f7f9; --card:#ffffff; --text:#1a1d21; --muted:#666e78; --border:#e3e6ea;
   --accent:#2563eb; --accent-t:#fff; --prov:#0a7d43; --chip:#eef1f5; --chip-t:#42505f;
   --hint-bg:#fff7e6; --hint-b:#f0c869; --hint-t:#8a5a00; --mech-bg:#eef4ff; --mech-b:#c7dbff;
   --shadow:0 1px 3px rgba(0,0,0,.06);
 }
 :root[data-theme=dark]{
   --bg:#0e1116; --card:#171b22; --text:#e6e9ee; --muted:#9aa4b0; --border:#2a3038;
   --accent:#3b82f6; --accent-t:#fff; --prov:#3fce86; --chip:#232a33; --chip-t:#aeb8c4;
   --hint-bg:#2a2410; --hint-b:#5c4d1a; --hint-t:#e8c86a; --mech-bg:#141f36; --mech-b:#26406e;
   --shadow:0 1px 3px rgba(0,0,0,.4);
 }
 @media (prefers-color-scheme:dark){
   :root:not([data-theme=light]){
     --bg:#0e1116; --card:#171b22; --text:#e6e9ee; --muted:#9aa4b0; --border:#2a3038;
     --accent:#3b82f6; --prov:#3fce86; --chip:#232a33; --chip-t:#aeb8c4;
     --hint-bg:#2a2410; --hint-b:#5c4d1a; --hint-t:#e8c86a; --mech-bg:#141f36; --mech-b:#26406e;
     --shadow:0 1px 3px rgba(0,0,0,.4);
   }
 }
 *{box-sizing:border-box}
 body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;
   background:var(--bg);color:var(--text);line-height:1.5}
 .wrap{max-width:860px;margin:0 auto;padding:1.2rem 1rem 3rem}
 header{display:flex;align-items:flex-start;justify-content:space-between;gap:1rem;flex-wrap:wrap}
 h1{font-size:1.35rem;margin:.2rem 0 .1rem} .sub{color:var(--muted);font-size:.9rem;margin:0}
 .ctrls{display:flex;gap:.4rem;align-items:center}
 .toggle{border:1px solid var(--border);background:var(--card);color:var(--text);border-radius:8px;
   padding:.4rem .6rem;font-size:.85rem;cursor:pointer;box-shadow:var(--shadow)}
 .toggle:hover{border-color:var(--accent)}
 .stats{color:var(--muted);font-size:.8rem;margin:.7rem 0 0;display:flex;gap:1rem;flex-wrap:wrap}
 .stats b{color:var(--text)}
 .searchbar{display:flex;gap:.5rem;margin:1.1rem 0 .5rem}
 input[type=text]{flex:1;padding:.7rem .9rem;font-size:1rem;border:1px solid var(--border);
   border-radius:10px;background:var(--card);color:var(--text);box-shadow:var(--shadow)}
 input[type=text]:focus{outline:2px solid var(--accent);border-color:var(--accent)}
 .btn{padding:.7rem 1.2rem;font-size:1rem;border:0;border-radius:10px;background:var(--accent);
   color:var(--accent-t);cursor:pointer;font-weight:600}
 .btn:disabled{opacity:.6;cursor:wait}
 .opt{font-size:.88rem;color:var(--muted);display:flex;align-items:center;gap:.4rem}
 .opt input{accent-color:var(--accent)}
 .sugg{margin:.7rem 0 0;display:flex;flex-wrap:wrap;gap:.4rem;align-items:center}
 .sugg .lbl{font-size:.8rem;color:var(--muted);margin-right:.1rem}
 .sugg button{border:1px solid var(--border);background:var(--card);color:var(--text);
   border-radius:999px;padding:.32rem .7rem;font-size:.82rem;cursor:pointer;box-shadow:var(--shadow)}
 .sugg button:hover{border-color:var(--accent);color:var(--accent)}
 #out{margin-top:1.2rem}
 .frag{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:.9rem 1rem;
   margin:.7rem 0;box-shadow:var(--shadow)}
 .prov{font-size:.82rem;color:var(--prov);font-weight:600;margin-bottom:.35rem;display:flex;
   align-items:center;gap:.35rem}
 .txt{white-space:pre-wrap;font-size:.95rem}
 .chips{margin-top:.5rem;display:flex;gap:.35rem;flex-wrap:wrap}
 .chip{background:var(--chip);color:var(--chip-t);font-size:.72rem;padding:.15rem .5rem;border-radius:999px}
 .badge{display:inline-block;font-size:.72rem;font-weight:600;padding:.15rem .55rem;border-radius:999px;
   background:var(--mech-bg);color:var(--accent);border:1px solid var(--mech-b)}
 .answer{background:var(--card);border:1px solid var(--accent);border-left:4px solid var(--accent);
   border-radius:12px;padding:.9rem 1.1rem;margin:.5rem 0 1rem;box-shadow:var(--shadow);
   white-space:pre-wrap;font-size:1rem}
 .answer h3{margin:0 0 .45rem;font-size:.72rem;text-transform:uppercase;letter-spacing:.05em;color:var(--accent)}
 details.sources{margin-top:.9rem;border:1px solid var(--border);border-radius:12px;
   background:var(--card);box-shadow:var(--shadow);overflow:hidden}
 details.sources>summary{cursor:pointer;padding:.65rem .95rem;font-size:.78rem;color:var(--muted);
   text-transform:uppercase;letter-spacing:.05em;list-style:none;user-select:none;font-weight:600}
 details.sources>summary::-webkit-details-marker{display:none}
 details.sources>summary::before{content:'▸';color:var(--accent);display:inline-block;
   margin-right:.45rem;transition:transform .15s}
 details.sources[open]>summary::before{transform:rotate(90deg)}
 details.sources[open]>summary{border-bottom:1px solid var(--border)}
 .srcbody{padding:.1rem .95rem .5rem}
 .srcbody .frag:first-child{margin-top:.6rem}
 .msg{background:var(--hint-bg);border:1px solid var(--hint-b);color:var(--hint-t);
   padding:.9rem 1rem;border-radius:10px}
 .hint{background:var(--hint-bg);border:1px solid var(--hint-b);color:var(--hint-t);
   padding:.6rem .9rem;border-radius:10px;font-size:.85rem;margin-bottom:.7rem}
 .mechs{background:var(--mech-bg);border:1px solid var(--mech-b);border-radius:12px;
   padding:.8rem 1rem;margin:.6rem 0}
 .mechs h3{margin:0 0 .5rem;font-size:.9rem;color:var(--accent)}
 .mech{font-size:.9rem;margin:.25rem 0}
 .mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.85rem}
 .meta{color:var(--muted);font-size:.82rem;margin:.2rem 0 .8rem}
 .load{color:var(--muted);display:flex;align-items:center;gap:.5rem}
 .spin{width:14px;height:14px;border:2px solid var(--border);border-top-color:var(--accent);
   border-radius:50%;animation:sp .7s linear infinite}
 @keyframes sp{to{transform:rotate(360deg)}}
</style></head><body><div class=wrap>
<header>
 <div><h1>RiskRAG</h1><p class=sub data-i18n=subtitle></p></div>
 <div class=ctrls>
   <button class=toggle id=langBtn onclick=toggleLang()></button>
   <button class=toggle id=themeBtn onclick=toggleTheme()></button>
 </div>
</header>
<div class=stats id=stats></div>
<div class=searchbar>
 <input id=q type=text autofocus>
 <button class=btn id=goBtn onclick=go()></button>
</div>
<label class=opt><input type=checkbox id=cross> <span data-i18n=crossLabel></span></label>
<div class=sugg id=sugg></div>
<div id=out></div>
</div>
<script>
const I18N={
 es:{lang:'EN',subtitle:'Consulta el grafo de riesgos financieros — 13 libros, con procedencia.',
   placeholder:'p. ej. ¿cómo el riesgo de mercado amplifica el de liquidez?',search:'Buscar',
   crossLabel:'Consulta cruzada (renuncia explícita al aislamiento por tipo de riesgo)',
   searching:'Buscando…',notFound:'No encontré esto en el corpus.',
   notFoundCross:(a,b)=>`No encontré una relación entre «${a}» y «${b}» en el corpus.`,
   crossHint:'Esta pregunta parece cruzar tipos de riesgo. Marca «Consulta cruzada» para permitirlo.',
   modeLocal:'Búsqueda local',modeCross:'Consulta cruzada',modeGlobal:'Búsqueda global',
   mechanisms:'Mecanismos (aristas del grafo, ambos sentidos)',types:'tipos',
   answer:'Respuesta',sources:'Fuentes',
   suggestLabel:'Prueba con:',
   suggest:['¿Cómo el riesgo de mercado amplifica el de liquidez?',
     '¿Qué es el riesgo de crédito de contraparte?',
     '¿Cómo se mide el Value at Risk (VaR)?',
     '¿Qué relación hay entre riesgo operacional y riesgo reputacional?',
     '¿Cómo afecta el riesgo de tasa de interés a un banco?'],
   inferred:'tipo de riesgo inferido',empty:'Escribe una pregunta.',
   decisionPath:'Ruta de decisión del agente',
   agentHops:(n)=>n===1?'1 recuperación':`${n} recuperaciones`,
   agentConf:'confianza',
   exhausted:'Se agotó el presupuesto de búsqueda: esta es la mejor evidencia que encontré, no una respuesta plenamente respaldada.',
   decomposedLbl:'Pregunta descompuesta en:',
   stepFrags:(n)=>`${n} fragmentos`,
   stats:(s)=>`<span><b>${s.chunks??'—'}</b> fragmentos</span><span><b>${s.entities??'—'}</b> entidades</span><span><b>${s.edges??'—'}</b> relaciones</span><span><b>${s.communities??'—'}</b> comunidades</span>`},
 en:{lang:'ES',subtitle:'Query the financial-risk graph — 13 books, with provenance.',
   placeholder:'e.g. how does market risk amplify liquidity risk?',search:'Search',
   crossLabel:'Cross-risk query (explicit opt-out of risk-type isolation)',
   searching:'Searching…',notFound:'I did not find this in the corpus.',
   notFoundCross:(a,b)=>`I found no relationship between "${a}" and "${b}" in the corpus.`,
   crossHint:'This question seems to cross risk types. Check "Cross-risk query" to allow it.',
   modeLocal:'Local search',modeCross:'Cross-risk query',modeGlobal:'Global search',
   mechanisms:'Mechanisms (graph edges, both directions)',types:'types',
   answer:'Answer',sources:'Sources',
   suggestLabel:'Try:',
   suggest:['How does market risk amplify liquidity risk?',
     'What is counterparty credit risk?',
     'How is Value at Risk (VaR) measured?',
     'How are operational risk and reputational risk related?',
     'How does interest-rate risk affect a bank?'],
   inferred:'inferred risk type',empty:'Type a question.',
   decisionPath:'Agent decision path',
   agentHops:(n)=>n===1?'1 retrieval':`${n} retrievals`,
   agentConf:'confidence',
   exhausted:'Search budget exhausted: this is the best evidence I found, not a fully supported answer.',
   decomposedLbl:'Question decomposed into:',
   stepFrags:(n)=>`${n} fragments`,
   stats:(s)=>`<span><b>${s.chunks??'—'}</b> fragments</span><span><b>${s.entities??'—'}</b> entities</span><span><b>${s.edges??'—'}</b> relations</span><span><b>${s.communities??'—'}</b> communities</span>`}
};
let lang=localStorage.getItem('lang')||'es';
function t(k){return I18N[lang][k]}
function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML}
function applyLang(){
 lang=localStorage.getItem('lang')||'es';
 document.documentElement.lang=lang;
 document.getElementById('langBtn').textContent=I18N[lang].lang;
 document.querySelectorAll('[data-i18n]').forEach(e=>e.textContent=t(e.dataset.i18n));
 document.getElementById('q').placeholder=t('placeholder');
 document.getElementById('goBtn').textContent=t('search');
 renderSuggestions();
}
function renderSuggestions(){
 const box=document.getElementById('sugg'); box.innerHTML='';
 const lbl=document.createElement('span'); lbl.className='lbl'; lbl.textContent=t('suggestLabel');
 box.appendChild(lbl);
 for(const s of (t('suggest')||[])){
   const b=document.createElement('button'); b.type='button'; b.textContent=s;
   b.onclick=()=>{document.getElementById('q').value=s;go();};
   box.appendChild(b);
 }
}
function toggleLang(){localStorage.setItem('lang',lang==='es'?'en':'es');applyLang();}
function applyTheme(){
 const th=localStorage.getItem('theme');
 if(th)document.documentElement.dataset.theme=th; else delete document.documentElement.dataset.theme;
 const dark=th? th==='dark' : matchMedia('(prefers-color-scheme:dark)').matches;
 document.getElementById('themeBtn').textContent=dark?'☀︎':'☾';
}
function toggleTheme(){
 const cur=localStorage.getItem('theme')|| (matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light');
 localStorage.setItem('theme',cur==='dark'?'light':'dark');applyTheme();
}
async function loadStats(){
 try{const s=await (await fetch('/api/stats')).json();
   document.getElementById('stats').innerHTML=I18N[lang].stats(s);}catch(e){}
}
async function go(){
 const q=document.getElementById('q').value.trim();
 const cross=document.getElementById('cross').checked;
 const out=document.getElementById('out'), btn=document.getElementById('goBtn');
 if(!q){out.innerHTML='<div class=msg>'+esc(t('empty'))+'</div>';return;}
 out.innerHTML='<div class=load><span class=spin></span>'+esc(t('searching'))+'</div>';
 btn.disabled=true;
 let d; try{
   d=await (await fetch('/api/query',{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify({query:q,cross_risk:cross})})).json();
 }catch(e){out.innerHTML='<div class=msg>Error: '+esc(String(e))+'</div>';btn.disabled=false;return;}
 btn.disabled=false; render(d,cross);
}
function modeName(m){return m==='cross_risk'?t('modeCross'):m==='global'?t('modeGlobal'):t('modeLocal')}
function render(d,cross){
 const out=document.getElementById('out'); let h='';
 if(d.suggests_cross && !cross) h+='<div class=hint>'+esc(t('crossHint'))+'</div>';
 // cabecera de modo: con agente puede haber MÁS de una estrategia usada
 h+='<div class=meta>';
 for(const m of (d.modes_used&&d.modes_used.length?d.modes_used:[d.mode]))
   h+='<span class=badge>'+esc(modeName(m))+'</span> ';
 if(d.inferred_risk_type) h+='· '+esc(t('inferred'))+': <b>'+esc(d.inferred_risk_type)+'</b>';
 if(d.agent&&d.agent.iterations)
   h+=' · '+esc(t('agentHops')(d.agent.iterations))+
      (d.agent.confidence!=null?' · '+esc(t('agentConf'))+' '+d.agent.confidence.toFixed(2):'');
 h+='</div>';
 if(!d.answerable){
   let msg=t('notFound');
   if(d.mode==='cross_risk' && d.risk_types_touched && d.risk_types_touched.length>=2)
     msg=t('notFoundCross')(d.risk_types_touched[0],d.risk_types_touched[1]);
   // La ruta de decisión se muestra TAMBIÉN aquí: cuando no se encontró nada,
   // saber qué se intentó es justo lo que dice si falta corpus o falló la
   // estrategia. Ocultarla en el caso negativo dejaba ciego el caso más útil.
   out.innerHTML=h+'<div class=msg>'+esc(msg)+'</div>'+decisionPath(d);return;
 }
 // el agente avisa cuando agotó el presupuesto: evidencia parcial NO se
 // presenta como si fuera una respuesta bien respaldada (§honestidad)
 if(d.agent&&d.agent.exhausted) h+='<div class=hint>'+esc(t('exhausted'))+'</div>';
 // respuesta sintetizada (generación del RAG), fundada en los fragmentos
 if(d.answer){h+='<div class=answer><h3>'+esc(t('answer'))+'</h3>'+esc(d.answer)+'</div>';}
 if(d.mechanisms && d.mechanisms.length){
   h+='<div class=mechs><h3>'+esc(t('mechanisms'))+'</h3>';
   for(const m of d.mechanisms) h+='<div class=mech><span class=mono>'+esc(m.source)+
     ' →<sup>'+esc(m.type)+'</sup> '+esc(m.target)+'</span> · <b>'+esc(m.mechanism||'')+'</b></div>';
   h+='</div>';
 }
 const frags=d.fragments||[];
 if(frags.length){
   h+='<details class=sources><summary>'+esc(t('sources'))+' ('+frags.length+')</summary><div class=srcbody>';
   for(const f of frags){
     h+='<div class=frag><div class=prov>📄 '+esc(f.document_title)+' — '+esc(f.pages)+'</div>'+
       '<div class=txt>'+esc(f.text)+'</div><div class=chips>';
     for(const rt of (f.risk_types||[])) h+='<span class=chip>'+esc(rt)+'</span>';
     h+='</div></div>';
   }
   h+='</div></details>';
 }
 h+=decisionPath(d);
 out.innerHTML=h;
}
// ruta de decisión del agente (RF-05): qué herramienta, por qué y con qué
// resultado, en orden. Es lo que permite reconstruir cualquier consulta.
function decisionPath(d){
 const ag=d.agent;
 if(!(ag&&ag.steps&&ag.steps.length)) return '';
 let h='<details class=sources><summary>'+esc(t('decisionPath'))+' ('+
   esc(t('agentHops')(ag.iterations))+')</summary><div class=srcbody>';
 if(ag.decomposed&&ag.sub_questions.length){
   h+='<div class=mech><b>'+esc(t('decomposedLbl'))+'</b></div>';
   for(const s of ag.sub_questions) h+='<div class=mech>· '+esc(s)+'</div>';
 }
 for(const s of ag.steps){
   const args=Object.values(s.args||{}).join(' + ');
   h+='<div class=frag><div class=prov>'+s.step+'. <span class=mono>'+esc(s.tool)+
      '('+esc(args)+')</span></div>';
   if(s.reason) h+='<div class=txt>'+esc(s.reason)+'</div>';
   h+='<div class=chips><span class=chip>'+esc(t('stepFrags')(s.fragments))+'</span>'+
      '<span class=chip>'+esc(t('agentConf'))+' '+s.confidence.toFixed(2)+'</span>'+
      '<span class=chip>'+Math.round(s.latency_ms)+' ms</span>'+
      (s.error?'<span class=chip>⚠ '+esc(s.error)+'</span>':'')+'</div></div>';
 }
 return h+'</div></details>';
}
document.getElementById('q').addEventListener('keydown',e=>{if(e.key==='Enter')go();});
applyTheme(); applyLang(); loadStats();
</script></body></html>"""
