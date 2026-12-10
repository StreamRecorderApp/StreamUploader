"""Cola persistente de subidas en SQLite.

Cada fila es una subida: un archivo para una plataforma. El mismo archivo puede
tener varias filas (una por plataforma) y solo se mueve o borra cuando no le
queda ninguna abierta.

La base se migra sola al abrir: las columnas nuevas se añaden a la que ya exista
(``size_bytes``, ``content_hash``, ``done_at``) sin perder la cola.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any

from core.metadata import Recording

STATUSES = ("pending", "uploading", "done", "error", "skipped")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    path         TEXT NOT NULL,
    target       TEXT NOT NULL,
    model        TEXT NOT NULL,
    platform     TEXT NOT NULL,
    recorded_at  TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',
    attempts     INTEGER NOT NULL DEFAULT 0,
    last_error   TEXT,
    url          TEXT,
    size_bytes   INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT,
    done_at      TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    UNIQUE (path, target)
);
CREATE INDEX IF NOT EXISTS uploads_status ON uploads (status, target);
CREATE INDEX IF NOT EXISTS uploads_path ON uploads (path);
-- Huellas de lo ya subido que sobreviven al borrado del historial: así no se
-- vuelve a subir el mismo contenido por haber vaciado la lista.
CREATE TABLE IF NOT EXISTS known_hashes (
    content_hash TEXT PRIMARY KEY,
    path         TEXT NOT NULL,
    done_at      TEXT
);
"""

# Columnas añadidas después de la primera versión. Se crean si faltan, así una
# base antigua (con la cola ya llena) se actualiza sola al arrancar el motor.
_ADDED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("size_bytes", "INTEGER NOT NULL DEFAULT 0"),
    ("content_hash", "TEXT"),
    ("done_at", "TEXT"),
)

_SCHEMA_VERSION = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UploadQueue:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        connection = self._connect()
        try:
            self._migrate(connection)
        finally:
            connection.close()

    # ------------------------------------------------------------ SQLite

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        connection.executescript(_SCHEMA)
        existing = {row["name"] for row in connection.execute("PRAGMA table_info(uploads)")}
        for name, definition in _ADDED_COLUMNS:
            if name not in existing:
                connection.execute(f"ALTER TABLE uploads ADD COLUMN {name} {definition}")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS uploads_hash ON uploads (content_hash)"
        )
        # Los informes necesitan saber cuándo terminó cada subida: las antiguas
        # solo tienen updated_at, que para una fila terminada es eso mismo.
        connection.execute(
            "UPDATE uploads SET done_at = updated_at WHERE status = 'done' AND done_at IS NULL"
        )
        connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        connection.commit()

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

    def add(
        self,
        recording: Recording,
        targets: list[str],
        size_bytes: int = 0,
        content_hash: str | None = None,
        status: str = "pending",
        error: str | None = None,
    ) -> int:
        """Encola el archivo para cada plataforma. Devuelve cuántas filas son nuevas."""
        if status not in STATUSES:
            raise ValueError(f"Estado inválido: {status}")
        now = _now()
        added = 0
        for target in targets:
            added += self._write(
                "INSERT OR IGNORE INTO uploads "
                "(path, target, model, platform, recorded_at, status, last_error, "
                " size_bytes, content_hash, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(recording.path),
                    target,
                    recording.model,
                    recording.platform,
                    recording.recorded_at.isoformat(),
                    status,
                    error,
                    int(size_bytes or 0),
                    content_hash,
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
        now = _now()
        self._write(
            "UPDATE uploads SET status = 'done', url = ?, last_error = NULL, "
            "done_at = ?, updated_at = ? WHERE id = ?",
            (url, now, now, upload_id),
        )

    def mark_error(self, upload_id: int, error: str, retry: bool) -> None:
        self._write(
            "UPDATE uploads SET status = ?, attempts = attempts + 1, last_error = ?, "
            "updated_at = ? WHERE id = ?",
            ("pending" if retry else "error", str(error)[:2000], _now(), upload_id),
        )

    def mark_skipped(self, upload_id: int, reason: str) -> None:
        self._write(
            "UPDATE uploads SET status = 'skipped', last_error = ?, updated_at = ? WHERE id = ?",
            (str(reason)[:2000], _now(), upload_id),
        )

    def release(self, upload_ids: list[int]) -> int:
        """Devuelve a pendientes unas subidas sin contar un intento (cancelar, sesión)."""
        if not upload_ids:
            return 0
        marks = ",".join("?" * len(upload_ids))
        return self._write(
            f"UPDATE uploads SET status = 'pending', updated_at = ? WHERE id IN ({marks})",
            (_now(), *upload_ids),
        )

    def retry(self, upload_id: int) -> bool:
        return (
            self._write(
                "UPDATE uploads SET status = 'pending', attempts = 0, updated_at = ? "
                "WHERE id = ? AND status IN ('error', 'skipped')",
                (_now(), upload_id),
            )
            > 0
        )

    def retry_path(self, path: Path) -> int:
        return self._write(
            "UPDATE uploads SET status = 'pending', attempts = 0, updated_at = ? "
            "WHERE path = ? AND status IN ('error', 'skipped')",
            (_now(), str(path)),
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

    def skip_path(self, path: Path) -> int:
        return self._write(
            "UPDATE uploads SET status = 'skipped', updated_at = ? "
            "WHERE path = ? AND status IN ('pending', 'error')",
            (_now(), str(path)),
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
            "UPDATE uploads SET status = 'pending', attempts = 0, url = NULL, "
            "last_error = NULL, done_at = NULL, updated_at = ? "
            "WHERE status = 'done' AND url LIKE 'file:///%'",
            (_now(),),
        )

    def clear_history(self) -> int:
        """Borra las subidas terminadas (hechas o saltadas) y conserva sus huellas.

        Las que están en cola, subiéndose o con error no se tocan: siguen en la
        lista para poder reintentarlas. Devuelve cuántas filas se borraron.
        """
        with self._lock:
            connection = self._connect()
            try:
                connection.execute(
                    "INSERT OR IGNORE INTO known_hashes (content_hash, path, done_at) "
                    "SELECT content_hash, path, done_at FROM uploads "
                    "WHERE status = 'done' AND content_hash IS NOT NULL AND content_hash <> ''"
                )
                cursor = connection.execute(
                    "DELETE FROM uploads WHERE status IN ('done', 'skipped')"
                )
                connection.commit()
                return cursor.rowcount
            finally:
                connection.close()

    def repath(self, old: Path, new: Path) -> int:
        """Actualiza la ruta de todas las filas al mover el archivo.

        Sin esto, reintentar un vídeo que se movió a ``failed_dir`` fallaba con
        «El archivo ya no existe».
        """
        try:
            return self._write(
                "UPDATE uploads SET path = ?, updated_at = ? WHERE path = ?",
                (str(new), _now(), str(old)),
            )
        except sqlite3.IntegrityError:
            # Ya había una fila con el destino: se deja la original y se avisa.
            return 0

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

    # ------------------------------------------------------------ huellas

    def set_hash(self, path: Path, digest: str) -> int:
        if not digest:
            return 0
        return self._write(
            "UPDATE uploads SET content_hash = ? WHERE path = ?", (digest, str(path))
        )

    def backfill_sizes(self, limit: int = 2000) -> int:
        """Rellena el tamaño de las filas antiguas que se encolaron sin él."""
        rows = self._read(
            "SELECT id, path FROM uploads WHERE size_bytes = 0 LIMIT ?", (int(limit),)
        )
        updated = 0
        for row in rows:
            try:
                size = Path(row["path"]).stat().st_size
            except OSError:
                continue
            if size > 0:
                self._write(
                    "UPDATE uploads SET size_bytes = ? WHERE id = ?", (size, row["id"])
                )
                updated += 1
        return updated

    def find_uploaded_by_hash(self, digest: str, exclude: Path) -> str | None:
        """Ruta de otro vídeo ya subido con el mismo contenido, si existe."""
        if not digest:
            return None
        row = self._read(
            "SELECT path FROM ("
            "  SELECT path FROM uploads WHERE content_hash = ? AND path <> ? AND status = 'done'"
            "  UNION ALL"
            "  SELECT path FROM known_hashes WHERE content_hash = ? AND path <> ?"
            ") LIMIT 1",
            (digest, str(exclude), digest, str(exclude)),
        )
        return row[0]["path"] if row else None

    # ------------------------------------------------------------ consultas

    def stats(self) -> dict[str, int]:
        counts = {status: 0 for status in STATUSES}
        for row in self._read("SELECT status, COUNT(*) AS n FROM uploads GROUP BY status"):
            counts[row["status"]] = row["n"]
        counts["total"] = sum(counts[status] for status in STATUSES)
        # Datos ya subidos: la barra inferior lo muestra sin pedir el informe.
        row = self._read(
            "SELECT COALESCE(SUM(size_bytes), 0) AS bytes FROM uploads WHERE status = 'done'"
        )
        counts["bytes"] = int(row[0]["bytes"] or 0) if row else 0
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

    # ------------------------------------------------------------ vista por vídeo

    @staticmethod
    def _video_filter(status: str | None, search: str | None) -> tuple[str, list]:
        where: list[str] = []
        params: list = []
        term = (search or "").strip().lower()
        if term:
            where.append("(lower(path) LIKE ? OR lower(model) LIKE ?)")
            like = f"%{term}%"
            params.extend([like, like])
        having: list[str] = []
        if status == "active":
            having.append("SUM(status IN ('pending','uploading')) > 0")
        elif status == "error":
            having.append("SUM(status = 'error') > 0")
        elif status == "done":
            having.append(
                "SUM(status IN ('pending','uploading','error')) = 0 AND SUM(status = 'done') > 0"
            )
        elif status == "skipped":
            having.append("SUM(status IN ('pending','uploading','error','done')) = 0")
        grouped = "FROM uploads"
        if where:
            grouped += " WHERE " + " AND ".join(where)
        grouped += " GROUP BY path"
        if having:
            grouped += " HAVING " + " AND ".join(having)
        return grouped, params

    @staticmethod
    def _state(counts: dict[str, int]) -> str:
        if counts.get("uploading"):
            return "uploading"
        if counts.get("pending"):
            return "pending"
        if counts.get("error"):
            return "error"
        if counts.get("done"):
            return "done"
        return "skipped"

    def videos(
        self,
        status: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Una fila por vídeo (todas sus plataformas juntas), con búsqueda y páginas."""
        limit = max(1, min(500, int(limit)))
        offset = max(0, int(offset))
        grouped, params = self._video_filter(status, search)

        total_row = self._read(
            f"SELECT COUNT(*) AS n FROM (SELECT path {grouped})", tuple(params)
        )
        total = int(total_row[0]["n"]) if total_row else 0

        rows = self._read(
            f"""
            SELECT path, MIN(id) AS first_id, MAX(model) AS model,
                   MAX(platform) AS platform, MIN(recorded_at) AS recorded_at,
                   MAX(size_bytes) AS size_bytes,
                   SUM(status = 'done') AS done, SUM(status = 'error') AS error,
                   SUM(status = 'pending') AS pending, SUM(status = 'uploading') AS uploading,
                   SUM(status = 'skipped') AS skipped, COUNT(*) AS total,
                   MAX(updated_at) AS updated_at, MAX(done_at) AS done_at
            {grouped}
            ORDER BY CASE WHEN SUM(status IN ('pending','uploading')) > 0 THEN 0
                          WHEN SUM(status = 'error') > 0 THEN 1 ELSE 2 END,
                     CASE WHEN SUM(status IN ('pending','uploading')) > 0 THEN MIN(id) ELSE 0 END,
                     MAX(updated_at) DESC
            LIMIT ? OFFSET ?
            """,
            tuple([*params, limit, offset]),
        )

        paths = [row["path"] for row in rows]
        targets: dict[str, list[dict]] = {}
        if paths:
            marks = ",".join("?" * len(paths))
            for row in self._read(
                "SELECT path, target, status, attempts, last_error, url "
                f"FROM uploads WHERE path IN ({marks}) ORDER BY id",
                tuple(paths),
            ):
                targets.setdefault(row["path"], []).append(dict(row))

        items: list[dict] = []
        for row in rows:
            counts = {
                "total": int(row["total"]),
                "done": int(row["done"]),
                "error": int(row["error"]),
                "pending": int(row["pending"]),
                "uploading": int(row["uploading"]),
                "skipped": int(row["skipped"]),
            }
            items.append(
                {
                    "path": row["path"],
                    "id": int(row["first_id"]),
                    "model": row["model"],
                    "platform": row["platform"],
                    "recorded_at": row["recorded_at"],
                    "size_bytes": int(row["size_bytes"] or 0),
                    "counts": counts,
                    "state": self._state(counts),
                    "targets": targets.get(row["path"], []),
                    "updated_at": row["updated_at"],
                    "done_at": row["done_at"],
                }
            )
        return {"videos": items, "total": total, "offset": offset, "limit": limit}

    def video_stats(self) -> dict[str, int]:
        """Contadores de vídeos (no de subidas) para los filtros de la interfaz."""
        rows = self._read(
            "SELECT path, SUM(status = 'pending') AS pending, "
            "SUM(status = 'uploading') AS uploading, SUM(status = 'error') AS error, "
            "SUM(status = 'done') AS done, SUM(status = 'skipped') AS skipped "
            "FROM uploads GROUP BY path"
        )
        counts = {"total": len(rows), "active": 0, "uploading": 0, "error": 0, "done": 0, "skipped": 0}
        for row in rows:
            if row["pending"] or row["uploading"]:
                counts["active"] += 1
            if row["uploading"]:
                counts["uploading"] += 1
            if row["error"]:
                counts["error"] += 1
            elif not (row["pending"] or row["uploading"]):
                if row["done"]:
                    counts["done"] += 1
                else:
                    counts["skipped"] += 1
        return counts

    # ------------------------------------------------------------ informes

    def report(self, days: int = 30) -> dict[str, Any]:
        days = max(1, min(365, int(days)))
        since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        since_iso = since.isoformat(timespec="seconds")

        daily = [
            {"day": row["day"], "done": int(row["done"]), "bytes": int(row["bytes"] or 0)}
            for row in self._read(
                "SELECT substr(done_at, 1, 10) AS day, COUNT(*) AS done, "
                "COALESCE(SUM(size_bytes), 0) AS bytes FROM uploads "
                "WHERE status = 'done' AND done_at IS NOT NULL AND done_at >= ? "
                "GROUP BY day ORDER BY day",
                (since_iso,),
            )
        ]

        platforms = [
            {
                "target": row["target"],
                "done": int(row["done"]),
                "error": int(row["error"]),
                "pending": int(row["pending"]),
                "bytes": int(row["bytes"] or 0),
            }
            for row in self._read(
                "SELECT target, SUM(status = 'done') AS done, "
                "SUM(status = 'error') AS error, SUM(status = 'pending') AS pending, "
                "COALESCE(SUM(CASE WHEN status = 'done' THEN size_bytes ELSE 0 END), 0) AS bytes "
                "FROM uploads GROUP BY target ORDER BY target"
            )
        ]

        totals = self._read(
            "SELECT SUM(status = 'done') AS done, SUM(status = 'error') AS error, "
            "SUM(status = 'pending') AS pending, SUM(status = 'uploading') AS uploading, "
            "COALESCE(SUM(CASE WHEN status = 'done' THEN size_bytes ELSE 0 END), 0) AS bytes, "
            "COUNT(DISTINCT CASE WHEN status = 'done' THEN path END) AS videos "
            "FROM uploads"
        )[0]

        week_iso = (datetime.now(timezone.utc) - timedelta(days=6)).isoformat(timespec="seconds")
        week = self._read(
            "SELECT COUNT(*) AS n FROM uploads WHERE status = 'done' AND done_at >= ?",
            (week_iso,),
        )[0]

        return {
            "days": days,
            "daily": daily,
            "platforms": platforms,
            "totals": {
                "done": int(totals["done"] or 0),
                "error": int(totals["error"] or 0),
                "pending": int(totals["pending"] or 0),
                "uploading": int(totals["uploading"] or 0),
                "bytes": int(totals["bytes"] or 0),
                "videos": int(totals["videos"] or 0),
                "week": int(week["n"] or 0),
            },
        }
