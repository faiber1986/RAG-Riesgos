# RiskRAG Pipeline — PDFs financieros → Markdown validado → Qdrant

Pipeline de ingesta para RAG de gestión de riesgos con **aislamiento estricto por
metadatos**. Convierte PDFs (regulación, papers, libros de texto, reportes) a
Markdown con fidelidad matemática (LaTeX), valida la extracción con un segundo
modelo óptico, segmenta respetando límites conceptuales y carga a una base
vectorial filtrable por tipo de riesgo.

```
PDF ──MinerU──▶ Markdown(LaTeX+HTML) ──olmOCR cross-check──▶ chunking ──▶ Qdrant
                        │                       │                │
                    -f -t flags          detector de          math_intensity
                  (formula/tabla)        divergencia          dinámico por chunk
```

## ⚠️ Restricción de hardware (léelo primero)

MinerU y olmOCR son modelos de visión que **requieren GPU NVIDIA con CUDA**. Una
**GPU integrada (iGPU Intel/AMD) no ejecuta CUDA** — no es una limitación de
velocidad, es incompatibilidad. Rutas gratuitas viables:

| Opción | GPU | Límite | Notas |
|---|---|---|---|
| **Google Colab (free)** | T4 16 GB | sesiones ~3-4h, se corta por inactividad | olmOCR-2-7B-FP8 entra ajustado en 16 GB |
| **Kaggle Notebooks** | T4×2 / P100 16 GB | 30h GPU/semana | Sesiones más largas y estables que Colab free |

Recomendación: **desarrolla y valida en Colab/Kaggle**, y corre Qdrant + embeddings
(bge-m3) donde quieras — bge-m3 sí funciona en CPU, solo más lento. Es decir:
la parte pesada (OCR) va en la nube gratuita; la ingesta puede quedarse local.

Ver `notebooks/colab_pipeline.ipynb`.

## Componentes

| Archivo | Rol |
|---|---|
| `pipeline/run_mineru.py` | Conversión PDF→MD forzando `-f` (fórmulas LaTeX) y `-t` (tablas HTML). Guardarraíl que avisa si un doc matemático sale sin LaTeX. |
| `pipeline/validate_olmocr.py` | Validación cruzada. Métricas **separadas**: Levenshtein sobre texto normalizado + comparación **estructural** de LaTeX. Enruta a revisión manual. |
| `pipeline/latex_utils.py` | Densidad LaTeX, clasificación `math_intensity`, y equivalencia de LaTeX (canónica + sympy). |
| `pipeline/chunking.py` | Segmentación por bloques atómicos; no parte ecuaciones ni tablas; hereda `section_path`; calcula `math_intensity` por chunk. |
| `pipeline/ingest_qdrant.py` | Embeddings bge-m3 + upsert con payload indexes para metadata filtering. |
| `pipeline/orchestrate.py` | End-to-end de un documento con validación de JSON Schema en cada chunk. |
| `schema/chunk_metadata.schema.json` | Contrato estricto (`additionalProperties:false`) de cada chunk. |

## Uso

```bash
pip install -r requirements.txt

# 1. Un documento completo, end-to-end:
python pipeline/orchestrate.py libro_var.pdf \
    --risk-type market --source-type textbook --lang es \
    --qdrant-url http://localhost:6333

# 2. Sin ingestar (solo generar payloads.json validados):
python pipeline/orchestrate.py basilea.pdf \
    --risk-type credit --source-type regulation

# 3. Solo validación de un MD ya generado:
python pipeline/validate_olmocr.py --mineru-md doc.md --pdf doc.pdf
```

## Decisiones de diseño que debes conocer

**1. olmOCR no es un juez, es un detector.** olmOCR es otro VLM que interpreta la
página; no es ground-truth. Cuando discrepa de MinerU, el pipeline **no decide
quién tiene razón** — marca el documento para revisión humana. Si esperabas
validación automática "aprobada/rechazada" sin humano en el loop, ese es un punto
ciego: para matemática de riesgo la revisión humana del material `high` es
inevitable al principio.

**2. Levenshtein sobre LaTeX crudo es una trampa.** `$\frac{a}{b}$` y `$\dfrac{a}{b}$`
son idénticos matemáticamente pero tienen distancia de edición grande. Por eso el
texto se compara **sin** las expresiones (normalizado) y la matemática se compara
por **estructura canónica** (+ sympy). No subas el umbral de texto esperando que
capture errores de fórmula: no lo hará.

**3. `math_intensity` es por chunk, no por documento.** Un libro de VaR tiene
capítulos densos y prólogos cualitativos. El valor se recalcula por bloque según
`latex_density`. Umbrales en `latex_utils.py` (`HIGH_DENSITY=0.18`,
`MEDIUM_DENSITY=0.04`) — **calíbralos con tus propios documentos**; los que puse
son un punto de partida razonable, no verdad revelada.

**4. El aislamiento real está en la query, no solo en el payload.** Guardar
`risk_type` no aísla nada si al consultar no filtras por él. `ingest_qdrant.search()`
**obliga** el filtro por `risk_type`. Si construyes tu propio retriever, replica
esa obligación o perderás el aislamiento contra el que diseñaste todo esto.

## Web de ingesta (subir PDF → base vectorial)

`webapp/` es una app FastAPI: una página para subir el PDF, elegir `risk_type` y
`source_type`, y ver el progreso en vivo. El backend ejecuta el mismo pipeline
(`webapp/runner.py` reutiliza los módulos de `pipeline/`).

```bash
pip install -r requirements.txt
cd webapp
# Local sin GPU, solo para ver la UI:
DEMO=1 uvicorn app:app --host 0.0.0.0 --port 8000
# Con GPU + Qdrant:
QDRANT_URL=http://localhost:6333 uvicorn app:app --host 0.0.0.0 --port 8000
```

Variables: `QDRANT_URL` (si se omite, guarda `payloads.json` a disco), `DEMO=1`
(modo sin GPU con Markdown de ejemplo), `WORK_ROOT` (carpeta de trabajo).

**Para procesar PDFs reales necesitas GPU** → usa `notebooks/colab_webapp.ipynb`:
levanta la web en Colab (T4) y la expone con ngrok para abrirla desde tu navegador.
La app funciona igual, solo que el servidor corre en la nube gratuita.

Endpoints: `GET /` (UI), `POST /api/ingest`, `GET /api/status/{job_id}`, `GET /api/jobs`.

> El embedder cae a un modo `hash-demo(NO-PROD)` si `FlagEmbedding` no está
> instalado — sirve para probar la UI, **no** para producción. Con bge-m3 instalado
> usa el embedder real automáticamente.

## Verificación

`tests/test_pipeline.py` valida el chunking, el cálculo de `math_intensity` y la
conformidad de payloads con el JSON Schema sin necesidad de GPU.
