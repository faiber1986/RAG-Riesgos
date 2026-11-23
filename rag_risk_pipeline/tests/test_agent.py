"""Tests del agente: herramientas, bucle ReAct, planificador y garantías.

Todo con dobles: sin red, sin LLM, sin stores. La política determinista
(`HeuristicPolicy`) hace que el bucle sea reproducible, que es justo la razón de
que la decisión sea un puerto y no una llamada incrustada en un nodo.

Lo que estos tests protegen, en orden de importancia:
  1. El aislamiento por tipo de riesgo NO se suelta sin opt-in, ni siquiera
     cuando el agente itera o cuando la política LLM lo pide (principio I).
  2. El agente hace más de una llamada cuando la primera no basta (RF-03) y
     ninguna cuando la primera basta (RNF-03).
  3. El bucle termina siempre (RF-04).
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PKG))

from agent.factory import build_toolbox
from agent.planner import QuestionPlanner, looks_separable
from agent.policy import HeuristicPolicy, LlmPolicy
from agent.runner import RiskAgent
from domain.confidence import CONFIDENCE_FLOOR, EVIDENCE_FLOOR, score_evidence
from domain.contracts import TOOL_CROSS, TOOL_LOCAL, Fragment, ToolCall
from domain.risk_filter import RiskFilter
from retrieval.cross_risk import CrossRiskRetriever
from retrieval.global_ import GlobalRetriever
from retrieval.local import LocalRetriever


# --- Dobles -------------------------------------------------------------
class FakeVectorStore:
    """Doble de Qdrant que aplica el RiskFilter de verdad (no cosmético)."""

    def __init__(self, corpus):
        self._corpus = corpus
        self.calls: list[RiskFilter] = []

    def search(self, query, top_k, risk_filter):
        self.calls.append(risk_filter)
        out = [c for c in self._corpus
               if not risk_filter.active or risk_filter.admits(tuple(c["payload"]["risk_types"]))]
        return sorted(out, key=lambda h: -h["score"])[:top_k]


class FakeGraphStore:
    def __init__(self, edges=(), path=(), communities=()):
        self._edges, self._path, self._comms = list(edges), list(path), list(communities)

    def cross_risk_edges(self, a, b):
        return [e for e in self._edges
                if {e["source"], e["target"]} == {a, b}]

    def entity_path(self, a, b, max_hops=4):
        return list(self._path)

    def communities_by_risk_type(self, risk_type, level=0):
        return [c for c in self._comms if c["dominant_risk_type"] == risk_type]


def _chunk(score, risk_type, text, page):
    return {"id": f"{risk_type}{page}", "score": score,
            "payload": {"risk_types": [risk_type], "text": text,
                        "source_file": f"{risk_type}.pdf", "page_start": page,
                        "page_end": page}}


# Corpus con una zona FUERTE (market) y una zona DÉBIL (credit): un solo
# fragmento apenas sobre el umbral, que no debe alcanzar el suelo de confianza.
#
# El score de WEAK se expresa RELATIVO a `EVIDENCE_FLOOR`, no como un número
# fijo. La intención del fixture es "admisible pero justo", y con un 0.34 escrito
# a mano dejó de serlo en cuanto el piso se calibró de 0.30 a 0.56: el test
# empezó a fallar por la constante, no por el agente.
STRONG = [_chunk(0.92, "market", "VaR paramétrico", 10),
          _chunk(0.88, "market", "volatilidad implícita", 11),
          _chunk(0.85, "market", "backtesting de VaR", 12),
          _chunk(0.81, "market", "stress testing", 13)]
WEAK = [_chunk(round(EVIDENCE_FLOOR + 0.04, 4), "credit", "una nota suelta sobre LGD", 5)]
COMMUNITIES = [{"community_id": 7, "size": 12, "dominant_risk_type": "credit",
                "summary": "Resumen temático de riesgo de crédito."}]


def _toolbox(corpus, *, graph=None, communities=()):
    vs = FakeVectorStore(corpus)
    gs = graph or FakeGraphStore(communities=communities)
    return build_toolbox(LocalRetriever(vs), CrossRiskRetriever(vs, gs),
                         GlobalRetriever(gs)), vs


def _run(toolbox, question, *, cross=False, inferred="market", candidates=None,
         policy=None, planner=None, synthesizer=None, max_iterations=3):
    agent = RiskAgent(_FakeRouter(inferred, candidates or (inferred,)), toolbox,
                      policy or HeuristicPolicy(), planner, synthesizer,
                      max_iterations=max_iterations)
    return agent.answer(question, cross_risk=cross)


class _FakeRouter:
    def __init__(self, inferred, candidates):
        self._inferred, self._candidates = inferred, candidates

    def route(self, query, cross_risk=False, risk_type=None):
        from retrieval.router import RouteDecision

        rf = RiskFilter.crossing() if cross_risk else RiskFilter.isolated(self._inferred)
        return RouteDecision("cross_risk" if cross_risk else "local", rf,
                             inferred_risk_type=self._inferred,
                             cross_types=tuple(self._candidates[:2]) if cross_risk else None)

    def candidate_types(self, query, k=2):
        return tuple(self._candidates[:k])


# --- Fase 1: las herramientas envuelven sin cambiar el comportamiento ----
def test_tool_local_devuelve_lo_mismo_que_el_recuperador_directo():
    """Acceptance de la Fase 1: misma salida que la llamada directa de hoy."""
    vs = FakeVectorStore(STRONG)
    retriever = LocalRetriever(vs)
    directo = retriever.retrieve("VaR", RiskFilter.isolated("market"), top_k=8)

    toolbox, _ = _toolbox(STRONG)
    obs = toolbox.invoke(ToolCall(TOOL_LOCAL, "VaR", risk_type="market"))

    assert obs.answerable is directo.answerable
    assert [f.text for f in obs.fragments] == [f.text for f in directo.fragments]
    assert obs.risk_types_touched == directo.risk_types_touched


def test_tool_no_lanza_ante_un_store_roto():
    """RF-04: un fallo vuelve como observación, no como excepción: el agente
    tiene que poder probar otra estrategia."""

    class Roto:
        def retrieve(self, *a, **k):
            raise RuntimeError("qdrant caído")

    obs = build_toolbox(Roto()).invoke(ToolCall(TOOL_LOCAL, "x", risk_type="market"))
    assert obs.answerable is False and obs.confidence == 0.0
    assert "qdrant caído" in obs.error


def test_tool_valida_sus_argumentos():
    toolbox, _ = _toolbox(STRONG)
    assert "exige risk_type" in toolbox.invoke(ToolCall(TOOL_LOCAL, "x")).error
    assert "dos tipos distintos" in toolbox.invoke(
        ToolCall(TOOL_CROSS, "x", type_a="market", type_b="market")).error


def test_catalogo_oculta_cross_sin_opt_in():
    """Principio I: sin opt-in, la herramienta cruzada no existe para el agente."""
    toolbox, _ = _toolbox(STRONG)
    assert TOOL_CROSS not in toolbox.names(cross_risk_allowed=False)
    assert TOOL_CROSS in toolbox.names(cross_risk_allowed=True)
    # Y aunque una política mal implementada la pida, se rechaza.
    obs = toolbox.invoke(ToolCall(TOOL_CROSS, "x", type_a="market", type_b="credit"),
                         cross_risk_allowed=False)
    assert obs.answerable is False and "opt-in" in obs.error


# --- Confianza ----------------------------------------------------------
def test_confianza_evidencia_fuerte_supera_el_umbral():
    frags = tuple(Fragment("d", 1, 1, "t", ("market",), score=s)
                  for s in (0.92, 0.88, 0.85, 0.81))
    assert score_evidence(frags) >= CONFIDENCE_FLOOR


def test_confianza_evidencia_debil_no_supera_el_umbral():
    frags = (Fragment("d", 1, 1, "t", ("credit",), score=0.34),)
    assert score_evidence(frags) < CONFIDENCE_FLOOR


def test_confianza_cero_si_no_hay_evidencia():
    assert score_evidence((), answerable=False) == 0.0


# --- Fase 2: el bucle ReAct ---------------------------------------------
def test_una_sola_llamada_cuando_la_primera_basta():
    """RNF-03: el caso común sigue siendo un solo disparo."""
    toolbox, vs = _toolbox(STRONG)
    resp = _run(toolbox, "¿cómo se mide el VaR?", inferred="market")
    assert resp["answerable"] is True
    assert resp["agent"]["iterations"] == 1
    assert resp["agent"]["tools_used"] == ["local_search"]


def test_segunda_llamada_cuando_la_primera_no_convence():
    """RF-03: evidencia floja -> el agente prueba otra estrategia."""
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    resp = _run(toolbox, "¿qué es la LGD?", inferred="credit")
    assert resp["agent"]["iterations"] >= 2
    # La segunda estrategia es global sobre el MISMO tipo (no otro tipo).
    assert resp["agent"]["tools_used"] == ["local_search", "global_summary"]
    assert {s["args"].get("risk_type") for s in resp["agent"]["steps"]} == {"credit"}


def test_bajo_aislamiento_el_agente_nunca_cambia_de_tipo_de_riesgo():
    """Principio I, la garantía central: iterar no puede convertirse en cruzar.

    El corpus tiene market fuerte y credit débil. Preguntando por credit sin
    opt-in, el agente itera pero JAMÁS puede tocar market: ni una llamada al
    store con otro filtro, ni un fragmento de market en la respuesta.
    """
    toolbox, vs = _toolbox(WEAK + STRONG, communities=COMMUNITIES)
    resp = _run(toolbox, "¿qué es la LGD?", inferred="credit",
                candidates=("credit", "market"))
    assert resp["agent"]["iterations"] >= 2                 # sí iteró
    for rf in vs.calls:                                     # y todo el rato aislado
        assert rf.active and rf.allowed == ("credit",)
    tipos = {rt for f in resp["fragments"] for rt in f["risk_types"]}
    assert tipos <= {"credit"}


def test_cross_risk_explicito_permite_explorar_pares():
    """Con opt-in el agente sí explora: recorrido + ambos lados si hace falta."""
    graph = FakeGraphStore(edges=[{"type": "AMPLIFIES", "source": "market",
                                   "target": "liquidity", "mechanism": "fire sales"}])
    vs = FakeVectorStore(WEAK)                              # evidencia floja a propósito
    toolbox = build_toolbox(LocalRetriever(vs), CrossRiskRetriever(vs, graph),
                            GlobalRetriever(graph))
    resp = _run(toolbox, "¿cómo el mercado amplifica la liquidez?", cross=True,
                inferred="market", candidates=("market", "liquidity", "credit"))
    assert resp["agent"]["iterations"] >= 2
    assert resp["agent"]["tools_used"][0] == "cross_risk_traverse"


def test_el_bucle_siempre_termina_y_respeta_el_presupuesto():
    """RF-04: sin evidencia suficiente jamás, el agente para y no cuelga."""
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    resp = _run(toolbox, "¿qué es la LGD?", inferred="credit", max_iterations=3)
    assert resp["agent"]["iterations"] <= 3
    assert resp["agent"]["exhausted"] is True               # se avisa de que no convence


def test_sin_evidencia_responde_no_encontrado_en_vez_de_improvisar():
    """RF-06 / SM-C3: la honestidad ante la ausencia no cambia."""
    toolbox, _ = _toolbox([_chunk(0.05, "credit", "ruido", 1)])
    resp = _run(toolbox, "¿qué es la LGD?", inferred="credit")
    assert resp["answerable"] is False
    assert resp["fragments"] == [] and "No encontré" in resp["message"]


def test_la_evidencia_se_acumula_entre_iteraciones_sin_duplicar():
    """SPEC §6: cada nodo lee el historial completo; una página repetida por dos
    herramientas cuenta una sola vez."""
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    resp = _run(toolbox, "¿qué es la LGD?", inferred="credit")
    claves = [(f["document_title"], f["page_start"], f["text"][:40])
              for f in resp["fragments"]]
    assert len(claves) == len(set(claves))
    # Y la evidencia final incluye lo aportado por AMBAS herramientas.
    assert len(resp["fragments"]) > 1


# --- Política LLM: los cinturones ---------------------------------------
class _FakeChat:
    """Chat que devuelve lo que se le dicte, o revienta si `boom=True`."""

    def __init__(self, replies, boom=False):
        self._replies = list(replies)
        self._boom = boom
        self.calls = 0

    def complete(self, **kwargs):
        self.calls += 1
        if self._boom:
            raise RuntimeError("sin saldo")
        return self._replies.pop(0) if self._replies else '{"action":"answer"}'


def test_politica_llm_no_puede_cambiar_de_tipo_bajo_aislamiento():
    """El modelo pide 'market'; el saneamiento lo fuerza al tipo inferido."""
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    chat = _FakeChat(['{"action":"call_tool","tool":"local_search","risk_type":"market"}'])
    policy = LlmPolicy(chat, "m", toolbox)
    from domain.contracts import PolicyContext

    ctx = PolicyContext("q", "credit", ("credit",), (), 0, 3, 0.0, False)
    call = policy.decide(ctx)
    assert call is not None and call.risk_type == "credit"


def test_politica_llm_degrada_a_la_heuristica_si_el_proveedor_falla():
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    policy = LlmPolicy(_FakeChat([], boom=True), "m", toolbox)
    from domain.contracts import PolicyContext

    ctx = PolicyContext("q", "credit", ("credit",), (), 0, 3, 0.0, False)
    call = policy.decide(ctx)
    assert call is not None and call.tool == TOOL_LOCAL       # la heurística respondió


def test_politica_llm_rechaza_herramienta_fuera_del_catalogo():
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    chat = _FakeChat(['{"action":"call_tool","tool":"borrar_el_grafo"}'])
    policy = LlmPolicy(chat, "m", toolbox)
    from domain.contracts import PolicyContext

    ctx = PolicyContext("q", "credit", ("credit",), (), 0, 3, 0.0, False)
    call = policy.decide(ctx)
    assert call is None or call.tool in toolbox.names(False)


def test_politica_llm_no_se_llama_si_el_presupuesto_esta_agotado():
    """No se paga por una decisión que no puede cambiar nada (RF-04)."""
    toolbox, _ = _toolbox(WEAK)
    chat = _FakeChat([])
    from domain.contracts import PolicyContext

    ctx = PolicyContext("q", "credit", ("credit",), (), 3, 3, 0.0, False)
    assert LlmPolicy(chat, "m", toolbox).decide(ctx) is None
    assert chat.calls == 0


# --- Fase 3: planificador condicional ------------------------------------
def test_la_compuerta_no_se_abre_para_preguntas_de_un_solo_tema():
    """RF-02 / RNF-03: sin marcas de separabilidad, cero coste de planificación."""
    assert looks_separable("¿Cómo se mide el Value at Risk?") is False
    assert looks_separable("¿cómo el riesgo de mercado amplifica el de liquidez?") is False


def test_la_compuerta_se_abre_ante_dos_preguntas():
    assert looks_separable("¿Qué es el VaR? ¿Y cómo se calcula la LGD en crédito?")
    assert looks_separable(
        "Explica el riesgo operacional y además dime qué dice el corpus sobre ALM")


def test_el_planificador_no_llama_al_modelo_si_la_compuerta_no_se_abre():
    chat = _FakeChat(['{"separable":true,"sub_questions":["a","b"]}'])
    assert QuestionPlanner(chat, "m").plan("¿Cómo se mide el VaR?") == []
    assert chat.calls == 0


def test_el_planificador_respeta_un_no_separable_del_modelo():
    chat = _FakeChat(['{"separable":false}'])
    subs = QuestionPlanner(chat, "m").plan(
        "¿Qué es el VaR? ¿Y cómo se relaciona con la volatilidad?")
    assert subs == [] and chat.calls == 1


def test_una_pregunta_multiparte_se_descompone_y_se_recupera_por_separado():
    """Acceptance de la Fase 3: cada parte se busca por su cuenta."""
    toolbox, vs = _toolbox(STRONG + WEAK, communities=COMMUNITIES)
    chat = _FakeChat(['{"separable":true,"sub_questions":'
                      '["¿Cómo se mide el VaR de mercado?",'
                      ' "¿Qué es la LGD en riesgo de crédito?"]}'])
    resp = _run(toolbox, "¿Qué es el VaR? ¿Y además qué es la LGD en crédito?",
                inferred="market", planner=QuestionPlanner(chat, "m"))
    agente = resp["agent"]
    assert agente["decomposed"] is True and len(agente["sub_questions"]) == 2
    # Cada sub-pregunta generó al menos una recuperación propia.
    consultadas = {s["query"] for s in agente["steps"]}
    assert consultadas == set(agente["sub_questions"])


# --- Fase 4: observabilidad ---------------------------------------------
def test_la_traza_reconstruye_la_ruta_de_decision_completa():
    """Acceptance de la Fase 4."""
    toolbox, _ = _toolbox(WEAK, communities=COMMUNITIES)
    resp = _run(toolbox, "¿qué es la LGD?", inferred="credit")
    pasos = resp["agent"]["steps"]
    assert pasos, "sin pasos no hay nada que reconstruir"
    for i, s in enumerate(pasos, 1):
        assert s["step"] == i
        assert s["tool"] and s["query"]
        assert s["reason"], "cada llamada dice por qué se hizo"
        assert isinstance(s["fragments"], int) and s["confidence"] >= 0.0
        assert s["latency_ms"] >= 0.0


def test_el_tracer_escribe_una_linea_por_consulta(tmp_path):
    from agent.trace import JsonlTracer, build_record

    path = tmp_path / "traces.jsonl"
    tracer = JsonlTracer(path)
    tracer.record(build_record(run_id="abc", question="q", cross_risk=False,
                               response={"answerable": True, "agent": {"iterations": 2}},
                               started=0.0))
    tracer.record(build_record(run_id="def", question="q2", cross_risk=True,
                               response={"answerable": False, "agent": {}}, started=0.0))
    lineas = path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lineas) == 2
    import json

    assert json.loads(lineas[0])["run_id"] == "abc"
    assert json.loads(lineas[1])["cross_risk_allowed"] is True


def test_un_tracer_roto_no_rompe_la_consulta():
    from agent.trace import JsonlTracer

    tracer = JsonlTracer(Path("/ruta/que/no/existe/\0/x.jsonl"))
    tracer.record({"a": 1})            # no debe lanzar


# --- Compatibilidad del contrato con la webapp ---------------------------
def test_la_respuesta_conserva_la_forma_que_la_ui_ya_renderiza():
    toolbox, _ = _toolbox(STRONG)
    resp = _run(toolbox, "¿cómo se mide el VaR?", inferred="market")
    assert resp["mode"] == "local"                     # nombre de modo de siempre
    for f in resp["fragments"]:
        assert {"document_title", "pages", "page_start", "page_end",
                "risk_types", "text"} <= set(f)
