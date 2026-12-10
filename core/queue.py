"""Cola persistente de subidas en SQLite.

Cada fila es una subida: un archivo para una plataforma. El mismo archivo puede
tener varias filas (una por plataforma) y solo se mueve o borra cuando no le
queda ninguna abierta.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any

from core.metadata import Recording

STATUSES = ("pending", "uploading", "done", "error", "skipped")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    path        TEXT NOT NULL,
    target      TEXT NOT NULL,
    model       TEXT NOT NULL,
    platform    TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    attempts    INTEGER NOT NULL DEFAULT 0,
    last_error  TEXT,
    url         TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (path, target)
);
CREATE INDEX IF NOT EXISTS uploads_status ON uploads (status, target);
CREATE INDEX IF NOT EXISTS uploads_path ON uploads (path);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UploadQueue:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        connection = self._connect()
        try:
            connection.executescript(_SCHEMA)
            connection.commit()
        finally:
            connection.close()

    # ------------------------------------------------------------ SQLite

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _write(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            connection = self._connect()
            try:
                cursor = connection.execute(sql, params)
                connection.commit()
                return cursor.rowcount
            finally:
                connection.close()

    def _read(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            connection = self._connect()
            try:
                return connection.execute(sql, params).fetchall()
            finally:
                connection.close()

    # ------------------------------------------------------------ cola

    def add(self, recording: Recording, targets: list[str]) -> int:
        """Encola el archivo para cada plataforma. Devuelve cuántas filas son nuevas."""
        now = _now()
        added = 0
        for target in targets:
            added += self._write(
                "INSERT OR IGNORE INTO uploads "
                "(path, target, model, platform, recorded_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(recording.path),
                    target,
                    recording.model,
                    recording.platform,
                    recording.recorded_at.isoformat(),
                    now,
                    now,
                ),
            )
        return added

    def has_path(self, path: Path) -> bool:
        return bool(self._read("SELECT 1 FROM uploads WHERE path = ? LIMIT 1", (str(path),)))

    def claim_next_video(self) -> list[dict[str, Any]] | None:
        """Coge todas las subidas pendientes del vídeo más antiguo.

        Así un vídeo se sube a todas sus plataformas antes de pasar al siguiente.
        Las filas que fallen y se reintenten volverán a la cola como pendientes.
        """
        with self._lock:
            connection = self._connect()
            try:
                row = connection.execute(
                    "SELECT path FROM uploads WHERE status = 'pending' ORDER BY id LIMIT 1"
                ).fetchone()
                if row is None:
                    return None
                path = row["path"]
                jobs = connection.execute(
                    "SELECT * FROM uploads WHERE path = ? AND status = 'pending' ORDER BY id",
                    (path,),
                ).fetchall()
                now = _now()
                connection.executemany(
                    "UPDATE uploads SET status = 'uploading', updated_at = ? WHERE id = ?",
                    [(now, job["id"]) for job in jobs],
                )
                connection.commit()
                return [dict(job) | {"status": "uploading"} for job in jobs]
            finally:
                connection.close()

    def mark_done(self, upload_id: int, url: str | None) -> None:
        self._write(
            "UPDATE uploads SET status = 'done', url = ?, last_error = NULL, updated_at = ? WHERE id = ?",
            (url, _now(), upload_id),
        )

    def mark_error(self, upload_id: int, error: str, retry: bool) -> None:
        self._write(
            "UPDATE uploads SET status = ?, attempts = attempts + 1, last_error = ?, updated_at = ? WHERE id = ?",
            ("pending" if retry else "error", str(error)[:2000], _now(), upload_id),
        )

    def retry(self, upload_id: int) -> bool:
        return (
            self._write(
                "UPDATE uploads SET status = 'pending', updated_at = ? "
                "WHERE id = ? AND status IN ('error', 'skipped')",
                (_now(), upload_id),
            )
            > 0
        )

    def skip(self, upload_id: int) -> bool:
        return (
            self._write(
                "UPDATE uploads SET status = 'skipped', updated_at = ? "
                "WHERE id = ? AND status IN ('pending', 'error')",
                (_now(), upload_id),
            )
            > 0
        )

    def reset_stale(self) -> int:
        """Al arrancar, las subidas que quedaron a medias vuelven a la cola."""
        return self._write(
            "UPDATE uploads SET status = 'pending', updated_at = ? WHERE status = 'uploading'",
            (_now(),),
        )

    def requeue_simulated(self) -> int:
        """Devuelve a la cola las subidas que solo se simularon en modo prueba.

        El modo prueba las marcaba como 'done' con una URL file:///, así que al
        pasar a subidas reales nunca se volverían a procesar.
        """
        return self._write(
            "UPDATE uploads SET status = 'pending', attempts = 0, url = NULL, last_error = NULL, updated_at = ? "
            "WHERE status = 'done' AND url LIKE 'file:///%'",
            (_now(),),
        )

    def closed_state(self, path: Path) -> str | None:
        """None si quedan subidas abiertas; 'error' si alguna falló; 'done' si acabaron todas."""
        rows = self._read(
            "SELECT status, COUNT(*) AS n FROM uploads WHERE path = ? GROUP BY status",
            (str(path),),
        )
        counts = {row["status"]: row["n"] for row in rows}
        if not counts:
            return None
        if counts.get("pending") or counts.get("uploading"):
            return None
        return "error" if counts.get("error") else "done"

    # ------------------------------------------------------------ consultas

    def stats(self) -> dict[str, int]:
        counts = {status: 0 for status in STATUSES}
        for row in self._read("SELECT status, COUNT(*) AS n FROM uploads GROUP BY status"):
            counts[row["status"]] = row["n"]
        counts["total"] = sum(counts[status] for status in STATUSES)
        return counts

    def list(self, status: str | None = None, limit: int = 200) -> list[dict]:
        if status in STATUSES:
            rows = self._read(
                "SELECT * FROM uploads WHERE status = ? ORDER BY id DESC LIMIT ?",
                (status, limit),
            )
        else:
            rows = self._read("SELECT * FROM uploads ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]
