"""Capa de dominio del GraphRAG de riesgos financieros.

Regla arquitectónica NON-NEGOTIABLE (AD-1, constitución §Restricciones):
este paquete NO importa nada de infraestructura (`qdrant_client`, `neo4j`,
`anthropic`, `langchain`, `ragas`). La flecha de dependencia nunca sale de aquí.
`tests/test_architecture.py` recorre los imports y falla el build si se viola.
"""
