## Guía de extracción

Extrae un grafo de conocimiento del fragmento aplicando estas reglas:

- **Vocabulario cerrado.** Tipos de nodo permitidos: `Concept`, `Model`, `Method`,
  `Regulation`, `Instrument`, `Event`, `Formula`. Tipos de arista permitidos:
  `MEASURES`, `APPLIES_TO`, `COMPUTES`, `INPUT_TO`, `ASSUMES`, `GOVERNED_BY`,
  `DEFINED_IN`. No inventes tipos.
- **Nunca emitas aristas entre tipos de riesgo** (`market`, `credit`, etc.). Las
  relaciones cruzadas entre riesgos son semilla curada del proyecto, no salida
  tuya. Si el texto dice «el riesgo de mercado amplifica el de liquidez», NO
  generes una arista para eso.
- **Nombres canónicos en inglés.** `canonical_name` es el término técnico estándar
  en inglés (p. ej. `Value at Risk`, no `valor en riesgo`). Añade el término en
  español y las siglas al array `aliases` cuando aparezcan.
- **`risk_types`** de cada entidad: uno o más de los ocho tipos, según el contenido
  del fragmento donde aparece. Un concepto puede pertenecer a varios.
- **Fórmulas.** Toda ecuación con significado propio es una entidad `Formula` con
  su LaTeX en `canonical_latex` y `canonicalization: "symbolic"` (o `"textual"` si
  no es parseable). Enlaza la fórmula a lo que computa con `COMPUTES`.
- **Confianza.** Cada arista lleva `confidence` en `[0,1]`: 0.9+ si el texto lo
  afirma explícitamente, 0.6–0.8 si es una inferencia razonable.
- **Parsimonia.** Menos aristas y mejores. No conectes entidades que el fragmento
  no relaciona de verdad. Un grafo más denso no es mejor.

Devuelve exclusivamente el JSON que exige el esquema de salida (`entities`, `edges`).

---

## Ejemplo 1 — Riesgo de mercado (VaR paramétrico)

**Fragmento:**
"The parametric Value at Risk (VaR) at confidence level α over horizon h is
computed under the variance–covariance method as VaR_α = μ + σ · z_α · √h, where
σ is the portfolio volatility and z_α the standard normal quantile. Aggregating a
portfolio requires the covariance matrix Σ, so that σ_p = √(wᵀ Σ w). VaR is the
canonical market-risk measure, though it ignores tail severity beyond the quantile."

**Extracción:**
```json
{
  "entities": [
    {"type": "Concept", "canonical_name": "Value at Risk",
     "risk_types": ["market"], "aliases": ["VaR", "valor en riesgo"]},
    {"type": "Method", "canonical_name": "Variance-Covariance Method",
     "risk_types": ["market"], "aliases": ["varianza-covarianza", "parametric method"]},
    {"type": "Concept", "canonical_name": "Volatility",
     "risk_types": ["market"], "aliases": ["volatilidad", "sigma"]},
    {"type": "Concept", "canonical_name": "Covariance Matrix",
     "risk_types": ["market"], "aliases": ["matriz de covarianzas", "Sigma"]},
    {"type": "Formula", "canonical_name": "Parametric VaR",
     "risk_types": ["market"], "canonical_latex": "\\mathrm{VaR}_{\\alpha} = \\mu + \\sigma z_{\\alpha} \\sqrt{h}",
     "canonicalization": "symbolic"},
    {"type": "Formula", "canonical_name": "Portfolio Volatility",
     "risk_types": ["market"], "canonical_latex": "\\sigma_p = \\sqrt{w^{\\top} \\Sigma w}",
     "canonicalization": "symbolic"}
  ],
  "edges": [
    {"type": "MEASURES", "source": "Value at Risk", "target": "market", "confidence": 0.97},
    {"type": "COMPUTES", "source": "Parametric VaR", "target": "Value at Risk", "confidence": 0.95},
    {"type": "ASSUMES", "source": "Variance-Covariance Method", "target": "Covariance Matrix", "confidence": 0.9},
    {"type": "INPUT_TO", "source": "Volatility", "target": "Value at Risk", "confidence": 0.85},
    {"type": "COMPUTES", "source": "Portfolio Volatility", "target": "Covariance Matrix", "confidence": 0.8}
  ]
}
```

Nota: aunque el texto dice que VaR «ignora la severidad de cola», eso NO genera una
arista hacia otro tipo de riesgo; es una limitación cualitativa, no una relación
del grafo.

---

## Ejemplo 2 — Riesgo de crédito (modelo estructural de Merton)

**Fragmento:**
"Merton (1974) models corporate equity as a call option on the firm's assets V
with strike equal to the face value of debt D maturing at T. Default occurs when
V_T < D. The probability of default is PD = Φ(−d₂), with d₂ =
(ln(V/D) + (r − σ²/2)T) / (σ√T). This structural approach links credit risk to
the firm's asset volatility σ and leverage, and underlies later models such as
KMV. Expected loss is then EL = PD · LGD · EAD."

**Extracción:**
```json
{
  "entities": [
    {"type": "Model", "canonical_name": "Merton Model",
     "risk_types": ["credit"], "aliases": ["modelo de Merton", "structural model"]},
    {"type": "Concept", "canonical_name": "Probability of Default",
     "risk_types": ["credit"], "aliases": ["PD", "probabilidad de incumplimiento"]},
    {"type": "Concept", "canonical_name": "Loss Given Default",
     "risk_types": ["credit"], "aliases": ["LGD", "severidad"]},
    {"type": "Concept", "canonical_name": "Exposure at Default",
     "risk_types": ["credit"], "aliases": ["EAD", "exposición al incumplimiento"]},
    {"type": "Concept", "canonical_name": "Expected Loss",
     "risk_types": ["credit"], "aliases": ["EL", "pérdida esperada"]},
    {"type": "Event", "canonical_name": "Default",
     "risk_types": ["credit"], "aliases": ["incumplimiento", "impago"]},
    {"type": "Instrument", "canonical_name": "Corporate Debt",
     "risk_types": ["credit"], "aliases": ["deuda corporativa", "bond"]},
    {"type": "Formula", "canonical_name": "Merton Distance to Default d2",
     "risk_types": ["credit"], "canonical_latex": "d_2 = \\frac{\\ln(V/D) + (r - \\sigma^2/2)T}{\\sigma \\sqrt{T}}",
     "canonicalization": "symbolic"},
    {"type": "Formula", "canonical_name": "Expected Loss Decomposition",
     "risk_types": ["credit"], "canonical_latex": "EL = PD \\cdot LGD \\cdot EAD",
     "canonicalization": "symbolic"},
    {"type": "Model", "canonical_name": "KMV Model",
     "risk_types": ["credit"], "aliases": ["KMV"]}
  ],
  "edges": [
    {"type": "APPLIES_TO", "source": "Merton Model", "target": "credit", "confidence": 0.97},
    {"type": "MEASURES", "source": "Probability of Default", "target": "credit", "confidence": 0.95},
    {"type": "COMPUTES", "source": "Merton Distance to Default d2", "target": "Probability of Default", "confidence": 0.9},
    {"type": "INPUT_TO", "source": "Probability of Default", "target": "Expected Loss", "confidence": 0.95},
    {"type": "INPUT_TO", "source": "Loss Given Default", "target": "Expected Loss", "confidence": 0.95},
    {"type": "INPUT_TO", "source": "Exposure at Default", "target": "Expected Loss", "confidence": 0.95},
    {"type": "COMPUTES", "source": "Expected Loss Decomposition", "target": "Expected Loss", "confidence": 0.92},
    {"type": "ASSUMES", "source": "Merton Model", "target": "Corporate Debt", "confidence": 0.85},
    {"type": "EXTENDS", "source": "KMV Model", "target": "Merton Model", "confidence": 0.0}
  ]
}
```

Corrección importante: `EXTENDS` NO está en el vocabulario permitido. La forma
correcta de expresar que KMV se apoya en Merton es omitir esa arista o, si el
texto lo justifica, usar `ASSUMES`. Nunca introduzcas un tipo de arista fuera del
enum, aunque el texto sugiera una relación que no encaja: es preferible no emitir
la arista.

---

## Ejemplo 3 — Riesgo de liquidez y regulación

**Fragmento:**
"Under Basel III, the Liquidity Coverage Ratio (LCR) requires banks to hold enough
high-quality liquid assets (HQLA) to survive a 30-day stress. LCR = HQLA /
(net cash outflows over 30 days) ≥ 100%. Complementarily, the Net Stable Funding
Ratio (NSFR) addresses structural funding over a one-year horizon. A funding
shortfall can force a fire sale of assets at depressed prices."

**Extracción:**
```json
{
  "entities": [
    {"type": "Concept", "canonical_name": "Liquidity Coverage Ratio",
     "risk_types": ["liquidity"], "aliases": ["LCR", "ratio de cobertura de liquidez"]},
    {"type": "Concept", "canonical_name": "Net Stable Funding Ratio",
     "risk_types": ["liquidity", "alm"], "aliases": ["NSFR", "coeficiente de financiación estable neta"]},
    {"type": "Concept", "canonical_name": "High-Quality Liquid Assets",
     "risk_types": ["liquidity"], "aliases": ["HQLA", "activos líquidos de alta calidad"]},
    {"type": "Regulation", "canonical_name": "Basel III",
     "risk_types": ["generic_rm", "liquidity"], "aliases": ["Basilea III"]},
    {"type": "Event", "canonical_name": "Fire Sale",
     "risk_types": ["liquidity", "market"], "aliases": ["venta forzada", "liquidación forzosa"]},
    {"type": "Formula", "canonical_name": "Liquidity Coverage Ratio Formula",
     "risk_types": ["liquidity"], "canonical_latex": "\\mathrm{LCR} = \\frac{\\text{HQLA}}{\\text{net outflows}_{30d}} \\geq 1",
     "canonicalization": "symbolic"}
  ],
  "edges": [
    {"type": "MEASURES", "source": "Liquidity Coverage Ratio", "target": "liquidity", "confidence": 0.95},
    {"type": "GOVERNED_BY", "source": "Liquidity Coverage Ratio", "target": "Basel III", "confidence": 0.97},
    {"type": "GOVERNED_BY", "source": "Net Stable Funding Ratio", "target": "Basel III", "confidence": 0.97},
    {"type": "INPUT_TO", "source": "High-Quality Liquid Assets", "target": "Liquidity Coverage Ratio", "confidence": 0.9},
    {"type": "COMPUTES", "source": "Liquidity Coverage Ratio Formula", "target": "Liquidity Coverage Ratio", "confidence": 0.93}
  ]
}
```

Nota: el texto menciona que un déficit de financiación puede forzar un *fire sale*
que deprime precios (un puente hacia el riesgo de mercado). NO se emite una arista
`liquidity → market`: esa relación cruzada es semilla del proyecto. `Fire Sale`
puede llevar ambos `risk_types`, pero eso es una propiedad del nodo, no una arista.

---

## Ejemplo 4 — Riesgo de contraparte (CVA y wrong-way risk)

**Fragmento:**
"Counterparty credit risk in derivatives is captured by the Credit Valuation
Adjustment (CVA), the market value of counterparty default risk. Potential Future
Exposure (PFE) profiles the exposure over time. Wrong-way risk arises when
exposure is positively correlated with the counterparty's default probability.
Basel III's SA-CCR standardises the exposure computation, and netting sets plus
collateral mitigate it."

**Extracción:**
```json
{
  "entities": [
    {"type": "Concept", "canonical_name": "Credit Valuation Adjustment",
     "risk_types": ["counterparty", "credit"], "aliases": ["CVA", "ajuste de valoración del crédito"]},
    {"type": "Concept", "canonical_name": "Potential Future Exposure",
     "risk_types": ["counterparty"], "aliases": ["PFE", "exposición futura potencial"]},
    {"type": "Concept", "canonical_name": "Wrong-Way Risk",
     "risk_types": ["counterparty", "credit"], "aliases": ["riesgo de correlación adversa"]},
    {"type": "Regulation", "canonical_name": "SA-CCR",
     "risk_types": ["counterparty"], "aliases": ["standardised approach for counterparty credit risk"]},
    {"type": "Concept", "canonical_name": "Netting Set",
     "risk_types": ["counterparty"], "aliases": ["conjunto de compensación"]},
    {"type": "Instrument", "canonical_name": "Collateral",
     "risk_types": ["counterparty"], "aliases": ["colateral", "garantía"]}
  ],
  "edges": [
    {"type": "MEASURES", "source": "Credit Valuation Adjustment", "target": "counterparty", "confidence": 0.95},
    {"type": "GOVERNED_BY", "source": "Potential Future Exposure", "target": "SA-CCR", "confidence": 0.9},
    {"type": "INPUT_TO", "source": "Potential Future Exposure", "target": "Credit Valuation Adjustment", "confidence": 0.85}
  ]
}
```

---

## Ejemplo 5 — Riesgo operativo (enfoque de distribución de pérdidas)

**Fragmento:**
"Operational risk is the risk of loss from inadequate or failed internal
processes, people and systems, or from external events, including legal risk but
excluding strategic and reputational risk. The Loss Distribution Approach (LDA)
models the aggregate loss L over one year as a compound distribution: the
frequency N follows a Poisson law and each severity X_i a heavy-tailed law such as
lognormal, so L = Σ_{i=1}^{N} X_i. Capital is the 99.9% Value at Risk of L. Basel
II's Advanced Measurement Approach (AMA) permitted internal models before the
standardised approach replaced it."

**Extracción:**
```json
{
  "entities": [
    {"type": "Concept", "canonical_name": "Operational Risk",
     "risk_types": ["operational"], "aliases": ["riesgo operativo", "riesgo operacional"]},
    {"type": "Method", "canonical_name": "Loss Distribution Approach",
     "risk_types": ["operational"], "aliases": ["LDA", "enfoque de distribución de pérdidas"]},
    {"type": "Concept", "canonical_name": "Loss Frequency",
     "risk_types": ["operational"], "aliases": ["frecuencia de pérdidas"]},
    {"type": "Concept", "canonical_name": "Loss Severity",
     "risk_types": ["operational"], "aliases": ["severidad de pérdidas"]},
    {"type": "Method", "canonical_name": "Advanced Measurement Approach",
     "risk_types": ["operational"], "aliases": ["AMA"]},
    {"type": "Regulation", "canonical_name": "Basel II",
     "risk_types": ["operational", "generic_rm"], "aliases": ["Basilea II"]},
    {"type": "Formula", "canonical_name": "Aggregate Operational Loss",
     "risk_types": ["operational"], "canonical_latex": "L = \\sum_{i=1}^{N} X_i",
     "canonicalization": "symbolic"}
  ],
  "edges": [
    {"type": "APPLIES_TO", "source": "Loss Distribution Approach", "target": "operational", "confidence": 0.95},
    {"type": "COMPUTES", "source": "Aggregate Operational Loss", "target": "Operational Risk", "confidence": 0.85},
    {"type": "INPUT_TO", "source": "Loss Frequency", "target": "Operational Risk", "confidence": 0.85},
    {"type": "INPUT_TO", "source": "Loss Severity", "target": "Operational Risk", "confidence": 0.85},
    {"type": "GOVERNED_BY", "source": "Advanced Measurement Approach", "target": "Basel II", "confidence": 0.9}
  ]
}
```

Nota: la definición menciona que el riesgo operativo «incluye el riesgo legal».
Eso NO genera una arista `operational → legal` (relación entre tipos de riesgo, es
semilla). Se refleja dando a la entidad `Operational Risk` el `risk_types` que
corresponda, no con una arista.

## Ejemplo 6 — ALM (riesgo de tipo de interés del balance)

**Fragmento:**
"Asset–liability management addresses interest-rate risk in the banking book
(IRRBB). The duration gap measures the mismatch between the duration of assets and
liabilities: D_gap = D_A − (L/A)·D_L. A positive gap means a rise in rates lowers
economic value of equity. Convexity refines the linear duration approximation for
larger rate moves. Net interest income (NII) sensitivity complements the economic
value perspective."

**Extracción:**
```json
{
  "entities": [
    {"type": "Concept", "canonical_name": "Interest Rate Risk in the Banking Book",
     "risk_types": ["alm"], "aliases": ["IRRBB", "riesgo de tipo de interés del balance"]},
    {"type": "Concept", "canonical_name": "Duration Gap",
     "risk_types": ["alm"], "aliases": ["brecha de duración", "D_gap"]},
    {"type": "Concept", "canonical_name": "Duration",
     "risk_types": ["alm", "market"], "aliases": ["duración"]},
    {"type": "Concept", "canonical_name": "Convexity",
     "risk_types": ["alm", "market"], "aliases": ["convexidad"]},
    {"type": "Concept", "canonical_name": "Net Interest Income",
     "risk_types": ["alm"], "aliases": ["NII", "margen de intereses"]},
    {"type": "Formula", "canonical_name": "Duration Gap Formula",
     "risk_types": ["alm"], "canonical_latex": "D_{gap} = D_A - \\frac{L}{A} D_L",
     "canonicalization": "symbolic"}
  ],
  "edges": [
    {"type": "MEASURES", "source": "Duration Gap", "target": "alm", "confidence": 0.9},
    {"type": "COMPUTES", "source": "Duration Gap Formula", "target": "Duration Gap", "confidence": 0.92},
    {"type": "INPUT_TO", "source": "Duration", "target": "Duration Gap", "confidence": 0.88},
    {"type": "INPUT_TO", "source": "Convexity", "target": "Interest Rate Risk in the Banking Book", "confidence": 0.7}
  ]
}
```

---

Estos seis ejemplos fijan el estándar en los principales tipos de riesgo (mercado,
crédito, liquidez, contraparte, operativo, ALM): entidades con nombre canónico en
inglés y alias en español, fórmulas en LaTeX enlazadas por `COMPUTES`, aristas
parsimoniosas con confianza calibrada, tipos de nodo y de arista siempre dentro del
enum cerrado, y **cero aristas entre tipos de riesgo** (esas son semilla del
proyecto, nunca salida de la extracción). Ante la duda entre emitir una arista de
tipo dudoso o no emitirla, no la emitas: menos aristas y mejores.
