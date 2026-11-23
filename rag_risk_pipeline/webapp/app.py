"""
app.py
Web (FastAPI) para subir un PDF y crear la base vectorial.

Flujo:
  GET  /              -> pagina de subida
  POST /api/ingest    -> recibe PDF + metadatos, lanza job en background
  GET  /api/status/{job_id} -> progreso y resultado (polling)
  GET  /api/jobs      -> lista de jobs de la sesion

Ejecutar (donde hay GPU, ej. Colab):
  uvicorn app:app --host 0.0.0.0 --port 8000
Variables de entorno:
  QDRANT_URL   (ej. http://localhost:6333)  -> si no se define, se guarda a disco
  DEMO=1       -> fuerza modo demo (sin MinerU/olmOCR), util para probar UI
"""

from __future__ import annotations
import os
import shutil
import threading
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse

import runner

app = FastAPI(title="RiskRAG Ingest")

WORK_ROOT = Path(os.environ.get("WORK_ROOT", "./web_work"))
WORK_ROOT.mkdir(parents=True, exist_ok=True)
QDRANT_URL = os.environ.get("QDRANT_URL") or None
FORCE_DEMO = os.environ.get("DEMO") == "1"

RISK_TYPES = ["market", "credit", "liquidity", "operational",
              "alm", "counterparty", "legal", "generic_rm"]
SOURCE_TYPES = ["regulation", "academic_paper", "technical_doc",
                "textbook", "corporate_report"]

JOBS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _set(job_id, **kw):
    with _LOCK:
        JOBS[job_id].update(kw)


def _progress(job_id):
    def cb(stage, percent, message):
        _set(job_id, stage=stage, percent=percent, message=message)
    return cb


def _worker(job_id, pdf_path, meta, demo):
    try:
        result = runner.run_job(pdf_path, meta, WORK_ROOT / job_id,
                                _progress(job_id), demo=demo, qdrant_url=QDRANT_URL)
        _set(job_id, status="completed", percent=100, result=result)
    except Exception as e:
        _set(job_id, status="error", message=str(e),
             traceback=traceback.format_exc())


@app.post("/api/ingest")
async def ingest(
    pdf: UploadFile = File(...),
    risk_type: str = Form(...),
    source_type: str = Form(...),
    lang: str = Form("es"),
    skip_olmocr: bool = Form(False),
    demo: bool = Form(False),
):
    if risk_type not in RISK_TYPES:
        raise HTTPException(400, f"risk_type invalido: {risk_type}")
    if source_type not in SOURCE_TYPES:
        raise HTTPException(400, f"source_type invalido: {source_type}")

    job_id = uuid.uuid4().hex[:12]
    job_dir = WORK_ROOT / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = job_dir / pdf.filename
    with pdf_path.open("wb") as f:
        shutil.copyfileobj(pdf.file, f)

    meta = {"risk_type": risk_type, "source_type": source_type,
            "lang": lang, "skip_olmocr": skip_olmocr}
    with _LOCK:
        JOBS[job_id] = {"job_id": job_id, "status": "running", "stage": "queued",
                        "percent": 0, "message": "En cola...",
                        "source_file": pdf.filename, "risk_type": risk_type}

    threading.Thread(target=_worker,
                     args=(job_id, pdf_path, meta, demo or FORCE_DEMO),
                     daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/status/{job_id}")
def status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "job no encontrado")
    return JSONResponse(job)


@app.get("/api/jobs")
def jobs():
    with _LOCK:
        return list(JOBS.values())


@app.get("/", response_class=HTMLResponse)
def index():
    opts_risk = "".join(f'<option value="{r}">{r}</option>' for r in RISK_TYPES)
    opts_src = "".join(f'<option value="{s}">{s}</option>' for s in SOURCE_TYPES)
    qdrant_note = (f"Qdrant: <code>{QDRANT_URL}</code>" if QDRANT_URL
                   else "Sin QDRANT_URL: los chunks se guardan a disco (payloads.json).")
    return INDEX_HTML.replace("{{RISK}}", opts_risk)\
                     .replace("{{SRC}}", opts_src)\
                     .replace("{{QDRANT}}", qdrant_note)


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RiskRAG - Ingesta de PDF</title>
<style>
  :root { --bg:#0f1117; --card:#1a1d29; --line:#2a2f42; --fg:#e7e9f0;
          --muted:#9aa3b8; --accent:#5b8cff; --ok:#3ecf8e; --warn:#f5a623; --err:#ff6b6b; }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.5 system-ui,Segoe UI,Roboto,sans-serif;
         background:var(--bg); color:var(--fg); }
  .wrap { max-width:720px; margin:0 auto; padding:32px 20px 60px; }
  h1 { font-size:22px; margin:0 0 4px; }
  .sub { color:var(--muted); margin:0 0 24px; font-size:13px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px;
          padding:22px; margin-bottom:18px; }
  label { display:block; font-size:13px; color:var(--muted); margin:14px 0 6px; }
  select, input[type=text] { width:100%; padding:10px 12px; border-radius:9px;
          border:1px solid var(--line); background:#12141d; color:var(--fg); font-size:14px; }
  .file { border:1.5px dashed var(--line); border-radius:11px; padding:22px; text-align:center;
          cursor:pointer; transition:.15s; }
  .file:hover { border-color:var(--accent); }
  .file input { display:none; }
  .row { display:flex; gap:14px; } .row>div { flex:1; }
  .check { display:flex; align-items:center; gap:8px; margin-top:14px; color:var(--muted); font-size:13px; }
  button { margin-top:20px; width:100%; padding:12px; border:0; border-radius:10px;
           background:var(--accent); color:#fff; font-size:15px; font-weight:600; cursor:pointer; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  .bar { height:8px; background:#12141d; border-radius:99px; overflow:hidden; margin:14px 0 8px; }
  .bar>i { display:block; height:100%; width:0; background:var(--accent); transition:width .3s; }
  .stage { font-size:13px; color:var(--muted); }
  .kv { display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid var(--line); font-size:13px; }
  .kv:last-child { border:0; } .kv b { font-weight:600; }
  .pill { padding:2px 9px; border-radius:99px; font-size:12px; }
  .pill.ok { background:rgba(62,207,142,.15); color:var(--ok); }
  .pill.warn { background:rgba(245,166,35,.15); color:var(--warn); }
  .hidden { display:none; }
  code { background:#12141d; padding:1px 6px; border-radius:5px; font-size:12px; }
  .note { color:var(--muted); font-size:12px; margin-top:10px; }
</style></head>
<body><div class="wrap">
  <h1>RiskRAG · Ingesta de PDF a base vectorial</h1>
  <p class="sub">PDF financiero &rarr; MinerU (LaTeX) &rarr; validacion olmOCR &rarr; chunking &rarr; Qdrant. {{QDRANT}}</p>

  <div class="card" id="formCard">
    <div class="file" id="drop">
      <input type="file" id="pdf" accept="application/pdf">
      <div id="dropText">Haz clic o arrastra un PDF aqui</div>
    </div>
    <div class="row">
      <div><label>Tipo de riesgo</label><select id="risk">{{RISK}}</select></div>
      <div><label>Tipo de fuente</label><select id="src">{{SRC}}</select></div>
    </div>
    <div class="row">
      <div><label>Idioma</label>
        <select id="lang"><option value="es">es</option><option value="en">en</option></select></div>
      <div><label>&nbsp;</label>
        <label class="check"><input type="checkbox" id="skip"> Omitir validacion olmOCR (mas rapido)</label></div>
    </div>
    <label class="check"><input type="checkbox" id="demo"> Modo demo (sin GPU, Markdown de ejemplo)</label>
    <button id="go" disabled>Procesar e ingestar</button>
    <p class="note">Nota: MinerU y olmOCR requieren GPU. Sin GPU, usa el modo demo o ejecuta este servidor en Colab.</p>
  </div>

  <div class="card hidden" id="progCard">
    <div class="stage" id="stage">Iniciando...</div>
    <div class="bar"><i id="fill"></i></div>
    <div class="stage" id="msg"></div>
  </div>

  <div class="card hidden" id="resCard"></div>

<script>
const $ = s => document.querySelector(s);
let file = null;
const drop = $('#drop'), pdf = $('#pdf');
drop.onclick = () => pdf.click();
pdf.onchange = e => setFile(e.target.files[0]);
drop.ondragover = e => { e.preventDefault(); drop.style.borderColor = '#5b8cff'; };
drop.ondragleave = () => drop.style.borderColor = '';
drop.ondrop = e => { e.preventDefault(); drop.style.borderColor=''; setFile(e.dataTransfer.files[0]); };
function setFile(f){ if(!f) return; file=f; $('#dropText').textContent='📄 '+f.name; $('#go').disabled=false; }

$('#go').onclick = async () => {
  if(!file) return;
  $('#go').disabled = true;
  const fd = new FormData();
  fd.append('pdf', file);
  fd.append('risk_type', $('#risk').value);
  fd.append('source_type', $('#src').value);
  fd.append('lang', $('#lang').value);
  fd.append('skip_olmocr', $('#skip').checked);
  fd.append('demo', $('#demo').checked);
  $('#progCard').classList.remove('hidden');
  $('#resCard').classList.add('hidden');
  const r = await fetch('/api/ingest', {method:'POST', body:fd});
  if(!r.ok){ $('#stage').textContent='Error: '+(await r.text()); return; }
  const {job_id} = await r.json();
  poll(job_id);
};

async function poll(id){
  const r = await fetch('/api/status/'+id);
  const j = await r.json();
  $('#fill').style.width = (j.percent||0)+'%';
  $('#stage').textContent = '['+(j.stage||'')+'] '+(j.percent||0)+'%';
  $('#msg').textContent = j.message||'';
  if(j.status==='completed'){ showResult(j.result); $('#go').disabled=false; return; }
  if(j.status==='error'){ $('#stage').textContent='❌ Error'; $('#msg').textContent=j.message; $('#go').disabled=false; return; }
  setTimeout(()=>poll(id), 1200);
}

function showResult(res){
  const dist = Object.entries(res.math_intensity_dist||{}).map(([k,v])=>k+':'+v).join('  ');
  const vs = res.validation_status;
  const pill = vs==='flagged_manual_review' ? '<span class="pill warn">'+vs+'</span>'
             : '<span class="pill ok">'+vs+'</span>';
  $('#resCard').innerHTML =
    '<div class="kv"><span>Documento</span><b>'+res.source_file+'</b></div>'+
    '<div class="kv"><span>doc_id</span><code>'+res.doc_id+'</code></div>'+
    '<div class="kv"><span>Chunks</span><b>'+res.n_chunks+'</b></div>'+
    '<div class="kv"><span>Validacion</span>'+pill+'</div>'+
    '<div class="kv"><span>Similitud texto</span><b>'+(res.text_similarity??'-')+'</b></div>'+
    '<div class="kv"><span>Math status</span><b>'+(res.math_status??'-')+'</b></div>'+
    '<div class="kv"><span>math_intensity</span><b>'+dist+'</b></div>'+
    '<div class="kv"><span>Embedder</span><b>'+res.embedder+'</b></div>'+
    '<div class="kv"><span>Ingestados a Qdrant</span><b>'+res.ingested_to_qdrant+'</b></div>';
  $('#resCard').classList.remove('hidden');
}
</script>
</div></body></html>
"""
