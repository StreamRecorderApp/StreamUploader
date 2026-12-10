"""Vigila la carpeta de origen y encola las grabaciones terminadas.

Un archivo se encola cuando su nombre encaja con el de StreamRecorder y su
tamaño no cambia durante ``stable_seconds`` (así no se sube un render a medias).
"""
from __future__ import annotations

from pathlib import Path
import time
from typing import Callable

from core.config_manager import ConfigManager
from core.fingerprint import content_hash
from core.metadata import parse_recording
from core.queue import UploadQueue


def _is_inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


class Watcher:
    def __init__(
        self,
        config: ConfigManager,
        queue: UploadQueue,
        targets: Callable[[], list[str]],
        log: Callable[[str], None] = print,
        on_closed: Callable[[Path], None] | None = None,
    ):
        self.config = config
        self.queue = queue
        self._targets = targets if callable(targets) else (lambda: list(targets))  # type: ignore[arg-type]
        self.log = log
        # Para archivar al momento los duplicados que no se van a subir.
        self.on_closed = on_closed
        self._seen: dict[Path, tuple[int, float]] = {}

    def scan_once(self) -> int:
        """Una pasada por la carpeta. Devuelve cuántas subidas nuevas ha encolado."""
        paths = self.config.paths
        watch_dir = Path(paths["watch_dir"])
        if not watch_dir.is_dir():
            return 0

        excluded = [Path(paths["uploaded_dir"]), Path(paths["failed_dir"])]
        stable_seconds = float(self.config.settings.get("stable_seconds", 15))
        targets = self._targets()
        now = time.monotonic()
        added = 0

        for path in sorted(watch_dir.rglob("*")):
            if not path.is_file():
                continue
            if any(_is_inside(path, folder) for folder in excluded):
                continue
            recording = parse_recording(path)
            if recording is None:
                continue
            if self.queue.has_path(path):
                # Si ya estaba en la cola y no le queda nada abierto (por ejemplo,
                # un duplicado detectado justo antes de cerrar el motor), se archiva.
                if self.on_closed is not None:
                    self.on_closed(path)
                self._seen.pop(path, None)
                continue

            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size <= 0:
                continue

            previous = self._seen.get(path)
            if previous is None or previous[0] != size:
                self._seen[path] = (size, now)
                continue
            if now - previous[1] < stable_seconds:
                continue

            self._seen.pop(path, None)
            if not targets:
                continue
            digest = content_hash(path)
            duplicate = self.queue.find_uploaded_by_hash(digest, path)
            if duplicate:
                count = self.queue.add(
                    recording,
                    targets,
                    size_bytes=size,
                    content_hash=digest,
                    status="skipped",
                    error=f"Duplicado de {Path(duplicate).name}",
                )
                if count:
                    added += count
                    self.log(
                        f"[=] {path.name} es idéntico a {Path(duplicate).name}, ya subido: "
                        "se marca como saltado"
                    )
                    if self.on_closed is not None:
                        self.on_closed(path)
                continue
            count = self.queue.add(recording, targets, size_bytes=size, content_hash=digest)
            if count:
                added += count
                self.log(f"[+] {path.name} → {count} subida(s) en cola ({', '.join(targets)})")

        for path in list(self._seen):
            if not path.exists():
                self._seen.pop(path, None)
        return added
