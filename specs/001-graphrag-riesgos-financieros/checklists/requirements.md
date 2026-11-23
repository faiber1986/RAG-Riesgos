# Checklist de calidad de la especificación: GraphRAG de Riesgos Financieros

**Propósito**: validar completitud y calidad de la spec antes de planificar.
**Creado**: 2026-07-11
**Feature**: [spec.md](../spec.md)

## Calidad de contenido

- [x] Sin detalles de implementación (lenguajes, frameworks, APIs) — *los FR están a nivel de capacidad; el «cómo» vive en la arquitectura y el plan.*
- [x] Centrado en el valor de usuario y la necesidad de negocio
- [x] Escrito para stakeholders no técnicos — *las tres historias usan personas nombradas (Elena, Marco, Andrés).*
- [x] Todas las secciones obligatorias completadas

## Completitud de requisitos

- [x] No quedan marcadores [NEEDS CLARIFICATION] — *verificado: 0. La spec deriva de un PRD ya validado y clarificado.*
- [x] Los requisitos son verificables e inequívocos — *cada FR tiene consecuencias verificables en el PRD; los IDs se conservan.*
- [x] Los criterios de éxito son medibles — *SM-1..SM-8 con umbrales numéricos.*
- [x] Los criterios de éxito son agnósticos de tecnología — *expresados en resultados de usuario, no en internos del sistema.*
- [x] Todos los escenarios de aceptación están definidos — *Given/When/Then por cada historia.*
- [x] Los casos límite están identificados — *idioma cruzado, chunk multi-tipo, contradicciones, fórmula no parseable, libro duplicado.*
- [x] El alcance está claramente delimitado — *sección Assumptions + fuera de alcance heredados del PRD.*
- [x] Dependencias y supuestos identificados — *construye sobre rag_risk_pipeline; supuestos de coste y de idioma marcados como no medidos.*

## Preparación de la feature

- [x] Todos los requisitos funcionales tienen criterios de aceptación claros — *vía las consecuencias verificables del PRD, trazadas por ID.*
- [x] Los escenarios de usuario cubren los flujos primarios — *P1 verificación con procedencia, P1 consulta cruzada, P2 ingesta con compuerta.*
- [x] La feature cumple los resultados medibles de Success Criteria
- [x] Ningún detalle de implementación se filtra a la especificación

## Notas

- **Tensión conocida (heredada del PRD):** el rigor de «herramienta interna» convive con consumidores no técnicos. Se resuelve como herramienta interna de empresa: extensión media con user journeys reales.
- **Riesgo abierto arrastrado a fases posteriores:** el reparto de intensidad matemática (base del techo de coste, SM-4) no está medido. La compuerta tras el primer libro (Historia 3) lo convierte en dato antes de gastar el 90% restante.
- Todos los ítems pasan. La spec está lista para `/speckit-plan`.
