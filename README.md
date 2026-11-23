# RiskRAG — GraphRAG for Financial Risk Management

**Language:** **English** · [Español](README.es.md)

A Retrieval-Augmented Generation system over a curated corpus of financial-risk
literature (textbooks, regulation, technical documents and papers). It combines
**dense vector search** (Qdrant) with a **knowledge graph** (Neo4j) so an analyst
can ask a question in plain language and get an answer **grounded in the corpus,
with document-and-page provenance** — never an improvised one.

Its defining trait is **strict isolation by risk type**: by default a question
about market risk is answered *only* with market-risk material. Isolation is
relaxed only when the user explicitly asks a **cross-risk** question, which then
traverses named causal edges in the graph (e.g. how market losses trigger a
*margin spiral* into liquidity risk).

<p align="center">
  <img src="docs/screenshots/01-home.png" alt="RiskRAG home" width="820">
</p>

---

## Table of contents

- [What it does](#what-it-does)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Repository structure](#repository-structure)
- [How ingestion works](#how-ingestion-works)
- [How querying works](#how-querying-works)
- [Agent design decisions](#agent-design-decisions)
- [The closed ontology](#the-closed-ontology)
- [Multi-provider LLM & cost model](#multi-provider-llm--cost-model)
- [Data stores](#data-stores)
- [Running it](#running-it)
- [Testing](#testing)
- [Design principles](#design-principles)

---

## What it does

- **Ingests** financial PDFs (books, Basel regulation, JP Morgan technical docs,
  academic papers) with fidelity to mathematics — formulas are preserved as LaTeX,
  tables as HTML — via GPU vision models, then cross-checks the extraction with a
  second optical model.
- **Segments** each document into concept-respecting chunks (never splitting an
  equation or a table), tagging every chunk with its `math_intensity` and one or
  more of **8 risk types**.
- **Embeds** every chunk with `BAAI/bge-m3` and stores the vectors in **Qdrant**,
  filterable by risk type.
- **Extracts a knowledge graph** from each chunk with an LLM constrained to a
  **closed ontology** (the taxonomy is fixed by the project, not invented by the
  model), and stores entities and relations in **Neo4j** with mandatory
  provenance back to the source chunk and page.
- **Answers questions** in three modes — *local*, *cross-risk*, and *global* —
  synthesizing a written answer that cites only the retrieved fragments.

The live corpus is **13 books → 10,584 chunks, ~29,500 entities, ~101,600
relations, 53 thematic communities**.

---

## Screenshots

**Local search** — the question is classified (here: `market`), retrieval is
isolated to that risk type, and the synthesized answer cites every source with
document and page:

<p align="center">
  <img src="docs/screenshots/02-market-answer.png" alt="Market-risk answer" width="820">
</p>

**Provenance** — expanding *Sources* shows the exact fragments the answer was
built from, each labeled with its document, page range and risk type:

<p align="center">
  <img src="docs/screenshots/03-market-sources.png" alt="Answer with sources expanded" width="480">
</p>

**Cross-risk query** — the user opts out of isolation to ask how one risk feeds
another. The system surfaces the **named causal mechanisms** it found as graph
edges (`margin_spiral`, `loss_spiral`, `fire_sale`) alongside fragments from both
sides of the corpus:

<p align="center">
  <img src="docs/screenshots/05-cross-risk-dark.png" alt="Cross-risk query, dark mode" width="480">
</p>

---

## Architecture

The codebase follows a **hexagonal (ports & adapters)** design. The `domain`
core holds pure logic and the closed ontology and **imports no vendor SDK**;
everything that talks to the outside world (LLM providers, Qdrant, Neo4j, SQLite)
is an adapter behind a port. This is what lets the same pipeline swap Anthropic
for DeepSeek/Llama without touching business logic.

```mermaid
flowchart TB
    subgraph Ingestion["Ingestion pipeline (pipeline/)"]
        PDF[PDF] --> MinerU["MinerU (GPU)<br/>Markdown + LaTeX"]
        MinerU --> OLM["olmOCR cross-check<br/>divergence detector"]
        OLM --> CHUNK["chunking<br/>math_intensity per chunk"]
        CHUNK --> EMB["bge-m3 embedding<br/>+ zero-shot risk classify"]
        EMB --> GATE["cost gate<br/>(cache-aware projection)"]
        GATE --> GRAPH["graph extraction (LLM)<br/>closed ontology"]
    end

    EMB --> QD[(Qdrant<br/>vectors)]
    GRAPH --> NEO[(Neo4j<br/>knowledge graph)]
    GRAPH --> CACHE[(SQLite<br/>extraction cache)]

    subgraph Query["Agent (agent/) + Retrieval (retrieval/) + Web app (webapp/)"]
        Q[User question] --> PLAN["planner<br/>decompose only if separable"]
        PLAN --> ACT["agent loop (ReAct)<br/>picks the next tool"]
        ACT --> TOOLS{{"tools"}}
        TOOLS --> LOCAL["local_search<br/>(isolated)"]
        TOOLS --> CROSS["cross_risk_traverse<br/>(graph traversal)"]
        TOOLS --> GLOBAL["global_summary<br/>(community summaries)"]
        LOCAL --> CHECK["confidence check"]
        CROSS --> CHECK
        GLOBAL --> CHECK
        CHECK -->|"not enough<br/>+ budget left"| ACT
        CHECK -->|"enough / exhausted"| SYNTH["synthesizer<br/>grounded answer + provenance"]
    end

    QD --> LOCAL
    QD --> CROSS
    NEO --> CROSS
    NEO --> GLOBAL
```

**Layers:**

| Layer | Package | Responsibility |
|---|---|---|
| **Domain** | `domain/` | Pure core: config, closed ontology, contracts, ports, risk filter, confidence rule, cache key. No SDK imports. |
| **Adapters** | `adapters/` | Talk to the outside: LLM providers, Qdrant, Neo4j, SQLite cache. |
| **Pipeline** | `pipeline/` | Ingestion stages, each a pure, testable step. |
| **Retrieval** | `retrieval/` | The three query modes + the router (still usable standalone). |
| **Agent** | `agent/` | LangGraph state machine that decides *how many* retrievals a question needs. The only package allowed to import LangGraph. |
| **Web app** | `webapp/` | FastAPI query UI and ingestion UI. |

The arrow runs `agent/ → retrieval/ → domain/` and never backwards: `retrieval/`
works without the agent, and `domain/` does not know the agent exists. Two
architecture tests fail the build if either rule is broken.

---

## Repository structure

```
rag_risk_pipeline/
├── domain/                     # Hexagonal core — no vendor SDK imports
│   ├── config.py               # Settings + PROVIDERS registry (multi-provider LLM)
│   ├── ontology.py             # Closed taxonomy: 8 risk types, entity/edge types, seeds
│   ├── contracts.py            # Chunk, Fragment, Entity, Edge, RetrievalResult…
│   ├── ports.py                # Interfaces the adapters implement
│   ├── risk_filter.py          # RiskFilter — the isolation primitive
│   └── cache_key.py            # Content-addressed cache key = sha256(text‖model‖ontology)
│
├── adapters/                   # Implementations behind the ports
│   ├── llm/
│   │   ├── chat.py             # Anthropic-native + OpenAI-compatible chat clients
│   │   ├── extractor.py        # Parallel extractor (OpenAI-protocol providers)
│   │   ├── synthesizer.py      # Answer synthesis (the RAG "generation" step)
│   │   ├── factory.py          # Wires the active provider (only place that names a vendor)
│   │   ├── prompt.py           # System prompt (ontology + few-shots + schema)
│   │   └── few_shots.md        # Few-shot examples for graph extraction
│   ├── anthropic/extractor.py  # Batch API extractor (50% discount + prefix cache)
│   ├── qdrant/store.py         # Vector store (upsert + filtered search)
│   ├── neo4j/                  # upsert.py (idempotent MERGE) + bootstrap.py (GDS)
│   └── cache/sqlite.py         # Content-addressed extraction cache (resumable)
│
├── pipeline/                   # Ingestion stages
│   ├── run_mineru.py           # PDF → Markdown (LaTeX formulas, HTML tables) — GPU
│   ├── validate_olmocr.py      # Cross-check vs olmOCR; routes divergences to review
│   ├── pagemap.py              # content_list.json → page index
│   ├── chunking.py             # Atomic-block chunking; math_intensity per chunk
│   ├── classify.py             # Zero-shot risk classifier (cosine vs prototypes)
│   ├── ingest_qdrant.py        # bge-m3 embeddings + Qdrant upsert
│   ├── cost_gate.py            # Cache-aware cost projection + confirmation gate
│   ├── graph_extract.py        # Ontology-constrained graph extraction (cached, resumable)
│   ├── communities.py          # Leiden clustering + community summaries (global mode)
│   ├── orchestrate.py          # End-to-end single-document orchestration
│   └── run_all.py              # Ingest one document with the cost gate (main entry)
│
├── retrieval/                  # The three query modes
│   ├── router.py               # Infers risk type + candidates; still routes standalone
│   ├── local.py                # Isolated dense search with provenance
│   ├── cross_risk.py           # Bidirectional graph traversal between two risk types
│   └── global_.py              # Thematic answers from community summaries
│
├── agent/                      # Multi-step retrieval agent — the only LangGraph island
│   ├── tools.py                # The three modes wrapped as tools with explicit contracts
│   ├── graph.py                # LangGraph StateGraph: plan → act → check → synthesize
│   ├── state.py                # Shared state + evidence accumulation (framework-free)
│   ├── planner.py              # Conditional decomposition (cheap gate, then LLM)
│   ├── policy/
│   │   ├── heuristic.py        # Deterministic escalation ladder (tests + fallback)
│   │   └── llm.py              # ReAct decision by LLM, sanitized and bounded
│   ├── runner.py               # RiskAgent facade — what the web app calls
│   ├── serialize.py            # State → the JSON shape the UI already renders
│   ├── trace.py                # JSONL decision-path tracing (Tracer port)
│   └── factory.py              # Wires policy + planner + tools + tracer
│
├── webapp/                     # FastAPI
│   ├── query.py                # Query UI + /api/query (the main app)
│   ├── app.py                  # Ingestion UI (upload PDF → vector base)
│   └── runner.py               # Reuses pipeline modules for the ingestion UI
│
├── schema/                     # JSON Schemas (strict contracts, additionalProperties:false)
│   ├── chunk_metadata.schema.json
│   ├── graph_node.schema.json
│   └── graph_edge.schema.json
├── seeds/                      # Curated seeds: risk_prototypes.yaml, risk_edges.yaml
└── tests/                      # Pytest suite (no GPU needed for most)
```

Other top-level folders: `docs/` (architecture, PRD, screenshots), `specs/`
(feature specs & contracts), `artifacts/` (per-document ingestion outputs — the
`prepared.jsonl` files hold the embeddings), plus `docker-compose.yml` for Qdrant
and Neo4j.

---

## How ingestion works

Each document is turned into artifacts and then ingested by `pipeline/run_all.py`.
The heavy vision step (OCR) runs on a **free GPU (Google Colab / Kaggle)** because
MinerU and olmOCR require CUDA; embeddings and graph extraction can run locally.

1. **PDF → Markdown** (`run_mineru.py`, GPU): MinerU converts the PDF forcing
   LaTeX for formulas and HTML for tables. A guardrail warns if a mathematical
   document comes out without LaTeX.
2. **Cross-check** (`validate_olmocr.py`): a second vision model (olmOCR) re-reads
   the pages. It is a *divergence detector*, not a judge — where the two disagree,
   the document is flagged for human review rather than silently "corrected".
3. **Chunking** (`pagemap.py` + `chunking.py`): the page map is built and text is
   segmented into atomic blocks that never split an equation or table. Each chunk
   inherits its `section_path` and gets a `math_intensity` of `high | medium | low`
   from its LaTeX density.
4. **Embedding + classification** (`run_all.prepare_chunks`): every chunk is
   embedded once with `bge-m3`; the same vector feeds a **zero-shot risk
   classifier** (cosine similarity against curated prototypes, relative-margin
   selection) that assigns its risk types. Vectors are persisted to
   `prepared.jsonl` so the run is **resumable**.
5. **Cost gate** (`cost_gate.py`): before spending, the pipeline projects the LLM
   cost of graph extraction — **cache-aware**, so it only charges for what is not
   already extracted — and asks for confirmation. A `--dry-run` costs \$0.
6. **Graph extraction** (`graph_extract.py`): each chunk is sent to an LLM whose
   output is constrained to the closed ontology. Results are validated against
   JSON Schema (a second belt), written to a **content-addressed SQLite cache**
   (so re-running never re-pays), and turned into entities and relations with
   **mandatory provenance** (every entity is anchored to its chunk via `DEFINED_IN`).
7. **Upsert**: vectors go to **Qdrant** (`riskrag` collection, payload-indexed by
   risk type); entities and relations go to **Neo4j** via idempotent `MERGE`.
8. **Communities** (`communities.py`): Leiden clustering over the graph plus
   per-community summaries power the *global* query mode.

Because both the embeddings (`prepared.jsonl`) and the extraction (SQLite cache)
are content-addressed and resumable, an interrupted ingestion continues exactly
where it stopped and never re-pays for work already done.

---

## How querying works

`agent/runner.py::RiskAgent.answer` is the entry point. The three retrieval modes
are now **tools** the agent can call, rather than branches inside a router:

| Tool | When | What it does |
|---|---|---|
| **`local_search(risk_type)`** | default | Dense search in Qdrant **isolated** to one risk type; returns fragments with provenance. Isolation is re-checked on the result itself (defense in depth). |
| **`cross_risk_traverse(a, b)`** | user opts in | Traverses `AMPLIFIES` / `TRANSMITS_TO` edges **in both directions** between two risk types, returning the named mechanisms plus fragments from each side (each still retrieved under its own isolation). Falls back to a transitive entity path before declaring "no relationship". |
| **`global_summary(risk_type)`** | thematic questions | Answers from **community summaries** for one risk type. |

The loop around them:

1. **Planner** — a free lexical gate asks "does this question contain genuinely
   separable parts?". For the overwhelming majority the answer is no and **no
   model is called at all**. Only when the gate opens does an LLM decide whether
   to split, and it is instructed to answer "not separable" when in doubt.
2. **Agent loop (ReAct)** — a policy picks the next tool given the question *and
   every observation so far*. The router still runs, but only to infer the risk
   type and candidates; it no longer closes the decision.
3. **Confidence check** — evidence is scored on **quality** (similarity in the
   useful band `[threshold, 1]`) and **coverage** (how many distinct fragments
   support it). Below the floor, the agent loops back and tries another strategy;
   above it, it stops. Accumulated evidence is scored *together*, so two mediocre
   but complementary retrievals can clear a bar neither clears alone — something
   the single-shot router structurally could not do.
4. **Synthesis** — unchanged. The same grounded synthesizer, now fed by possibly
   several retrievals instead of exactly one.

If nothing clears the threshold the system still answers **"I didn't find this in
the corpus"** rather than improvising, and when the agent runs out of budget the
UI says so explicitly instead of passing partial evidence off as a solid answer.

Every run writes one JSON line to `.cache/agent_traces.jsonl`: which tools were
called, with what arguments, why, how many fragments came back, at what
confidence and latency. Any past query can be reconstructed from it.

```bash
# the 5 slowest queries, with their hop count
jq -s 'sort_by(-.total_latency_ms)[:5]
       | .[] | {question, iterations, confidence, total_latency_ms}' \
   .cache/agent_traces.jsonl
```

Two separate LLM roles keep costs honest: **extraction** (`LLM_PROVIDER`) is paid
once per document and cached; **synthesis** (`LLM_SYNTH_PROVIDER`) is paid per
query and defaults to the cheapest provider. The agent's own reasoning reuses the
synthesis provider and shares its cache, so it adds no new key and no new vendor.

Tuning knobs (env vars, no code change): `AGENT_MAX_ITERATIONS` (default 3),
`AGENT_MAX_TOTAL_ITERATIONS` (6), `AGENT_CONFIDENCE_FLOOR` (0.55), `AGENT_TRACE=0`
to disable tracing. Posting `{"agent": false}` to `/api/query` forces the old
single-shot path — that is how the before/after latency comparison is measured
without deploying two versions.

---

## Agent design decisions

**Why ReAct for the retrieval loop.** How many hops a question needs depends on
what the previous hop returned — you cannot know it in advance. The old router
decided *once* and never revisited, which produced two concrete failures:
under-retrieval on questions spanning several risk types, and multi-part
questions answered as one blended retrieval. ReAct is the pattern that matches
"it depends on what you find".

**Why Plan-and-Execute only for decomposition, and only conditionally.** Most
questions are single-topic. Routing every one of them through a planning step
would buy latency and tokens for nothing, so decomposition sits behind a free
lexical gate and stays off the hot path (`RNF-03`).

**Why the decision is a port, not a prompt.** `AgentPolicy` is a `Protocol` in
`domain/ports.py` with two implementations: `LlmPolicy` reasons in production,
`HeuristicPolicy` is deterministic and runs in the test suite — so the agent's
control flow is testable with no network, no keys and no flakiness. The heuristic
also sits behind the LLM as a fallback: if the provider is down or out of credit,
queries degrade to rule-based iteration instead of failing.

**What the agent is *not* allowed to do.** It gained freedom to retrieve more
thoroughly, not freedom to improvise. Three limits are enforced structurally
rather than by instructions in a prompt:

- **Isolation still needs the user's opt-in.** Without `cross_risk=True`,
  `cross_risk_traverse` is not in the catalogue the policy sees — it is not a rule
  the agent can reason its way around, it is a tool that does not exist for it.
  More subtly: while isolated, the agent may switch *tool* (local ↔ global) but
  never *risk type*. Retrieving under a second type because the first search was
  unconvincing would cross risk types through the back door and blend domains the
  user never authorised. A test asserts every store call stays isolated even
  across iterations.
- **The LLM's decisions are sanitized.** The tool must exist in the allowed
  catalogue and risk types must belong to the closed ontology; under isolation the
  risk type is *overwritten* with the inferred one regardless of what the model
  asked for. Illegal or repeated decisions fall through to the heuristic.
- **The loop always terminates.** A per-sub-question budget plus a hard global
  ceiling, and repeated tool calls are dropped rather than spent.

**Why LangGraph is quarantined.** It lives only in `agent/`; `domain/`,
`retrieval/` and `pipeline/` neither import it nor need it. `test_architecture.py`
fails the build if `langgraph`, `langchain_core` or `langsmith` appear anywhere
else, and a second test forbids `retrieval/` and `domain/` from importing `agent/`.
The project has an agent; it is not a LangGraph application.

---

## The closed ontology

The taxonomy is fixed by the project (`domain/ontology.py`), not invented by the
model. The LLM chooses *within* this vocabulary; it can never extend it.

- **8 risk types:** `market`, `credit`, `liquidity`, `operational`, `alm`,
  `counterparty`, `legal`, `generic_rm` (explicit residual class).
- **7 entity types:** `Concept`, `Model`, `Method`, `Regulation`, `Instrument`,
  `Event`, `Formula`.
- **Extracted edges:** `MEASURES`, `APPLIES_TO`, `COMPUTES`, `INPUT_TO`,
  `ASSUMES`, `GOVERNED_BY`, `DEFINED_IN`.
- **Cross-risk edges (curated seeds only):** `AMPLIFIES`, `TRANSMITS_TO` — the
  model never invents relations *between risk types*; those come from
  `seeds/risk_edges.yaml`.

The ontology's fingerprint is part of the cache key, so refining the taxonomy
invalidates only the affected chunks — not the whole corpus.

---

## Multi-provider LLM & cost model

The `PROVIDERS` registry (`domain/config.py`) describes each supported provider as
pure data — routing by *math intensity*, prices, and cost levers (Batch API,
prefix cache) — importing no SDK. Supported today: **Anthropic** (Batch API, 50%
discount, explicit prefix caching), and via the OpenAI protocol **DeepSeek,
OpenAI, Gemini, Groq, and OpenRouter** (incl. GLM and Llama).

- `LLM_PROVIDER` selects the extraction provider; `LLM_MODEL_HIGH/MEDIUM/LOW`
  override the per-intensity routing without touching code.
- `LLM_SYNTH_PROVIDER` selects the (typically cheaper) synthesis provider.
- The **cost gate** projects spend before every ingestion and refuses to spend
  silently; providers with unverified prices trigger a loud warning.

> This repo's corpus was ingested with a deliberate split: the most
> mathematically dense book via Anthropic (Opus/Sonnet/Haiku, Batch API), the rest
> via Llama-3.3-70B through OpenRouter — a ~10× cheaper route for the bulk.

---

## Data stores

| Store | Holds | Notes |
|---|---|---|
| **Qdrant** | Chunk vectors (`bge-m3`, 1024-dim) + payload | Collection `riskrag`, payload-indexed on `risk_types` for `MatchAny` filtering. Upserts are batched (256/req). |
| **Neo4j** | Entities, relations, communities | Idempotent `MERGE`; every edge carries `chunk_id` + `doc_id` provenance. |
| **SQLite** | Extraction cache | Content-addressed (`sha256(text‖model‖ontology)`); makes ingestion resumable and re-runs free. |

Qdrant and Neo4j run locally via `docker-compose.yml`.

---

## Running it

**Prerequisites:** Python 3.12, Docker Desktop, and an `.env` with the API keys of
whichever LLM provider(s) you use (see `domain/config.py` for the variables).

```bash
# 1. Start the vector DB and the graph DB
docker compose up -d               # Qdrant :6333, Neo4j :7687/:7474

# 2. Install dependencies
pip install -r requirements-local.txt

# 3. Ingest a document (offline dry-run first — costs $0)
cd rag_risk_pipeline
python -m pipeline.run_all --doc ../artifacts/<doc_id> --dry-run
python -m pipeline.run_all --doc ../artifacts/<doc_id> --yes

# 4. Launch the query web app
python -m uvicorn webapp.query:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```

The OCR stages (MinerU + olmOCR) require an NVIDIA GPU and are meant to run on
Colab/Kaggle — see `rag_risk_pipeline/notebooks/`. Embeddings (`bge-m3`) run on
CPU, just slower.

There is also an **ingestion web app** (`webapp/app.py`) — a page to upload a PDF,
pick its risk type, and watch progress — which runs the same pipeline behind the
scenes.

---

## Testing

```bash
cd rag_risk_pipeline
python -m pytest -q          # most tests need no GPU and no live services
```

The suite covers chunking, `math_intensity`, JSON-Schema conformance, the
zero-shot classifier, the retrieval modes, the cost gate, the multi-provider
wiring, and the agent (tools, ReAct loop, conditional planner, LLM-policy
guardrails, tracing). The agent tests use doubles throughout — no network, no
LLM, no live stores — so `tests/test_agent.py` runs in about a second:

```bash
python -m pytest tests/test_agent.py tests/test_architecture.py -q
```

`test_architecture.py` is the governance gate: it fails the build if `domain/`
imports infrastructure, if `langgraph` escapes `agent/`, or if `retrieval/` starts
depending on the agent.

---

## Design principles

1. **Isolation by default.** Risk-type isolation is active unless the user
   explicitly opts into a cross-risk query. It is enforced at the query *and*
   re-checked on the result, so it can't leak through the back door.
2. **Mandatory provenance.** Every entity and relation is anchored to the chunk
   and document it came from; the UI cites document and page, never a chunk id.
3. **Closed ontology.** The taxonomy is the project's, not the model's. The LLM
   fills a fixed schema; a second belt (JSON Schema validation) drops anything
   malformed.
4. **No silent spending.** The cost gate projects and confirms before any paid
   call, and is cache-aware so it never re-charges for cached work.
5. **Honesty over fluency.** When the corpus lacks an answer, the system says so
   instead of improvising.

---

*Component-level notes live in [`rag_risk_pipeline/README.md`](rag_risk_pipeline/README.md);
architecture and product docs are in [`docs/`](docs/).*
