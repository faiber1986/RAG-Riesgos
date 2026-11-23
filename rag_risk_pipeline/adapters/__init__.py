"""Adaptadores: la única capa que toca infraestructura (AD-1).

Importan `domain/` (dominio + puertos) y lo satisfacen contra Qdrant, Neo4j,
la API de Anthropic y SQLite. El dominio nunca importa este paquete.
"""
