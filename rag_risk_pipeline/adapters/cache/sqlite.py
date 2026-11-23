"""Caché direccionada por contenido en SQLite (T018, AD-7, AD-11).

Implementa el puerto `Cache`. La clave la calcula `domain.cache_key`
(sha256 de texto ‖ modelo ‖ hash-de-ontología). Los resultados se **persisten
al llegar** (commit inmediato): un lote interrumpido se reanuda sin re-facturar
el trabajo ya pagado. Corregir la ontología y relanzar solo re-extrae los chunks
cuya clave cambió.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path


class SqliteCache:
    """Cache por clave de contenido. No requiere infraestructura externa."""

    def __init__(self, db_path: str | Path) -> None:
        self._path = str(db_path)
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False para usarla desde el poller del Batch.
        self._con = sqlite3.connect(self._path, check_same_thread=False)
        self._con.execute(
            "CREATE TABLE IF NOT EXISTS extract_cache ("
            " key TEXT PRIMARY KEY,"
            " value TEXT NOT NULL,"
            " created_at TEXT DEFAULT (datetime('now'))"
            ")"
        )
        self._con.commit()

    def get(self, key: str) -> dict | None:
        row = self._con.execute(
            "SELECT value FROM extract_cache WHERE key = ?", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, value: dict) -> None:
        # Persiste al llegar: INSERT OR REPLACE + commit inmediato (AD-11).
        self._con.execute(
            "INSERT OR REPLACE INTO extract_cache (key, value) VALUES (?, ?)",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self._con.commit()

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None

    def __len__(self) -> int:
        return self._con.execute("SELECT COUNT(*) FROM extract_cache").fetchone()[0]

    def close(self) -> None:
        self._con.close()
