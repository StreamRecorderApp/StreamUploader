"""Sube las grabaciones pendientes de la cola, un vídeo entero cada vez.

Un vídeo se sube a todas sus plataformas (cada una en su pestaña del navegador)
y solo cuando todas confirman se pasa al siguiente.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
import shutil
from typing import Callable

from core.config_manager import ConfigManager
from core.metadata import Recording
from core.naming import upload_name
from core.queue import UploadQueue
from core.uploaders import build_uploader


def _unique_destination(folder: Path, name: str) -> Path:
    destination = folder / name
    counter = 2
    while destination.exists():
        destination = folder / f"{Path(name).stem} ({counter}){Path(name).suffix}"
        counter += 1
    return destination


class UploadWorker:
    """Un carril de subida: procesa un vídeo completo antes de coger el siguiente."""

    def __init__(
        self,
        config: ConfigManager,
        queue: UploadQueue,
        browser,
        stop: asyncio.Event,
        log: Callable[[str], None] = print,
    ):
        self.config = config
        self.queue = queue
        self.browser = browser
        self.stop = stop
        self.log = log

    async def run(self) -> None:
        while not self.stop.is_set():
            jobs = self.queue.claim_next_video()
            if not jobs:
                try:
                    await asyncio.wait_for(
                        self.stop.wait(),
                        timeout=float(self.config.settings.get("poll_seconds", 5)),
                    )
                except asyncio.TimeoutError:
                    pass
                continue
            await self._process_video(jobs)

    async def _process_video(self, jobs: list[dict]) -> None:
        path = Path(jobs[0]["path"])
        self.log(f"[vídeo] {path.name} · {len(jobs)} plataforma(s)")
        results: list[bool] = []
        for job in jobs:
            try:
                results.append(await self._process(job))
            except Exception as exc:
                self.log(f"[!] Error inesperado con {job['path']} en {job['target']}: {exc}")
                self.queue.mark_error(job["id"], str(exc), retry=False)
                results.append(False)

        if results and all(results):
            self.log(f"[ok] {path.name} subido en todas las plataformas")
        else:
            self.log(f"[!] {path.name} no se completó en todas las plataformas")
        self._settle(path)

    async def _process(self, job: dict) -> bool:
        path = Path(job["path"])
        if not path.is_file():
            self.queue.mark_error(job["id"], "El archivo ya no existe", retry=False)
            return False

        recording = Recording(
            path=path,
            model=job["model"],
            platform=job["platform"],
            recorded_at=datetime.fromisoformat(job["recorded_at"]),
        )
        target = job["target"]
        options = self.config.platform_options(target)

        aliases = self.config.naming.get("aliases") or {}
        final_name = upload_name(
            path,
            root=Path(self.config.paths["watch_dir"]),
            aliases=aliases,
            strip_time=bool(self.config.naming.get("strip_time", True)),
            prefix_folder=bool(self.config.naming.get("prefix_folder", True)),
        )
        extras = {"upload_name": Path(final_name).stem}
        title = recording.format_text(
            str(options.get("title_template") or "{upload_name}"), extras
        ) or path.stem
        description = recording.format_text(
            str(options.get("description_template") or ""), extras
        )
        tags = [str(tag) for tag in (options.get("tags") or [])]

        dry_run = bool(self.config.settings.get("dry_run", True))
        uploader = build_uploader(
            target, options, dry_run=dry_run, log=self.log, session=self.browser
        )

        self.log(f"[>] {path.name} → {uploader.label} «{title}»")
        result = await uploader.upload(recording, title, description, tags)

        if result.ok:
            self.queue.mark_done(job["id"], result.url)
            self.log(f"[ok] {path.name} → {uploader.label}")
            return True

        attempts = int(job.get("attempts") or 0) + 1
        retry = attempts < int(self.config.settings.get("max_attempts", 3))
        self.queue.mark_error(job["id"], result.error or "Error desconocido", retry=retry)
        self.log(
            f"[!] {path.name} falló en {uploader.label}: {result.error} "
            f"({'se reintenta' if retry else 'sin más reintentos'})"
        )
        if retry:
            # Pequeña espera para no reintentar en bucle cerrado.
            await asyncio.sleep(min(30.0, 2.0 ** attempts))
        return False

    def _settle(self, path: Path) -> None:
        """Mueve el archivo cuando ya no queda ninguna subida abierta para él."""
        if self.config.settings.get("dry_run"):
            return
        state = self.queue.closed_state(path)
        if state is None or not path.is_file():
            return

        if state == "error":
            folder = Path(self.config.paths["failed_dir"])
        elif self.config.settings.get("delete_after_upload"):
            path.unlink(missing_ok=True)
            self.log(f"[borrar] {path.name}")
            return
        else:
            folder = Path(self.config.paths["uploaded_dir"])

        folder.mkdir(parents=True, exist_ok=True)
        destination = _unique_destination(folder, path.name)
        shutil.move(str(path), str(destination))
        self.log(f"[mover] {path.name} → {folder}")
