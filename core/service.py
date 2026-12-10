"""Junta configuración, cola, vigilante y subidas en un solo motor."""
from __future__ import annotations

import asyncio
from pathlib import Path

from core.browser_session import BrowserSession
from core.config_manager import ConfigManager
from core.control import EngineControl
from core.log_buffer import LogBuffer
from core.queue import UploadQueue
from core.uploaders import UPLOADERS
from core.watcher import Watcher
from core.worker import UploadWorker, settle_file


class UpdaterService:
    def __init__(self, data_dir: Path, logs: LogBuffer):
        self.data_dir = Path(data_dir)
        self.logs = logs
        self.config = ConfigManager(self.data_dir).load()
        self.queue = UploadQueue(self.data_dir / "uploads.sqlite3")
        self.queue.reset_stale()
        if not self.config.settings.get("dry_run", True):
            simulated = self.queue.requeue_simulated()
            if simulated:
                self.log(f"[cola] {simulated} subida(s) simuladas vuelven a la cola para subirlas de verdad")
        self.browser = BrowserSession(
            log=self.log,
            headless=bool(self.config.settings.get("headless_browser", False)),
        )
        self.control = EngineControl()
        self.stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task] = []

    def log(self, message: str) -> None:
        print(message, flush=True)

    # ------------------------------------------------------------ ciclo de vida

    def start(self) -> None:
        watcher = Watcher(
            self.config,
            self.queue,
            self.config.enabled_targets,
            log=self.log,
            on_closed=lambda path: settle_file(self.config, self.queue, path, self.log),
        )
        self._tasks.append(asyncio.create_task(self._watch_loop(watcher)))
        # En segundo plano: completa el tamaño de las filas antiguas para los informes.
        self._tasks.append(asyncio.create_task(self._backfill_sizes()))
        lanes = max(1, int(self.config.settings.get("max_parallel_uploads", 1)))
        for _ in range(lanes):
            worker = UploadWorker(
                self.config,
                self.queue,
                self.browser,
                self.stop_event,
                log=self.log,
                control=self.control,
            )
            self._tasks.append(asyncio.create_task(worker.run()))

    async def _watch_loop(self, watcher: Watcher) -> None:
        while not self.stop_event.is_set():
            try:
                await asyncio.to_thread(watcher.scan_once)
            except Exception as exc:
                self.log(f"[!] Error revisando la carpeta: {exc}")
            try:
                await asyncio.wait_for(
                    self.stop_event.wait(),
                    timeout=float(self.config.settings.get("poll_seconds", 5)),
                )
            except asyncio.TimeoutError:
                pass

    async def _backfill_sizes(self) -> None:
        try:
            updated = await asyncio.to_thread(self.queue.backfill_sizes)
        except Exception as exc:
            self.log(f"[!] No se pudieron leer algunos tamaños: {exc}")
            return
        if updated:
            self.log(f"[cola] {updated} vídeo(s) antiguos con su tamaño ya calculado")

    def request_stop(self) -> None:
        self.stop_event.set()
        self.control.resume()

    async def wait(self) -> None:
        await self.stop_event.wait()

    async def stop(self) -> None:
        self.request_stop()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self.browser.close()

    async def open_browser(self, platform: str) -> dict:
        """Abre la pestaña de una plataforma para iniciar sesión o mirar la web."""
        options = self.config.platform_options(platform)
        profile = str(options.get("user_data_dir") or "").strip()
        if not profile:
            raise ValueError(f"Elige primero la carpeta del perfil de {platform}")
        uploader_class = UPLOADERS.get(platform)
        if uploader_class is None:
            raise ValueError(f"Plataforma desconocida: {platform}")
        uploader = uploader_class(options)
        url = await self.browser.open(
            platform,
            profile,
            uploader.upload_page_url() or None,
            channel=str(options.get("browser_channel") or "msedge"),
        )
        return {"platform": platform, "url": url}

    # ------------------------------------------------------------ control

    def cancel(self) -> dict:
        if self.control.request_cancel():
            self.log("[control] Cancelación pedida para la subida en curso")
        return self.control.snapshot()

    def resume(self) -> dict:
        self.control.resume()
        self.log("[control] Cola reanudada")
        return self.control.snapshot()

    def retry_video(self, path: str) -> int:
        original = Path(path)
        target = self._locate(original) or original
        if str(target) != str(original):
            # Filas antiguas apuntaban a la carpeta de origen aunque el archivo ya
            # se hubiera movido: se corrige la ruta antes de reintentar.
            self.queue.repath(original, target)
            self.log(f"[cola] Ruta corregida: {target}")
        return self.queue.retry_path(target)

    def _locate(self, path: Path) -> Path | None:
        """Devuelve el archivo pedido, buscándolo por nombre si se movió de carpeta."""
        if path.is_file():
            return path
        for folder in (self.config.paths["uploaded_dir"], self.config.paths["failed_dir"]):
            base = Path(folder)
            if not base.is_dir():
                continue
            direct = base / path.name
            if direct.is_file():
                return direct
            try:
                found = next(
                    (candidate for candidate in base.rglob(path.name) if candidate.is_file()),
                    None,
                )
            except OSError:
                found = None
            if found is not None:
                return found
        return None

    def skip_video(self, path: str) -> int:
        return self.queue.skip_path(Path(path))

    def clear_history(self) -> int:
        removed = self.queue.clear_history()
        if removed:
            self.log(f"[cola] Historial borrado: {removed} subida(s)")
        return removed

    # ------------------------------------------------------------ configuración y estado

    def update_config(self, data: dict) -> dict:
        was_dry_run = bool(self.config.settings.get("dry_run", True))
        result = self.config.update(data)
        if was_dry_run and not bool(self.config.settings.get("dry_run", True)):
            simulated = self.queue.requeue_simulated()
            if simulated:
                self.log(f"[cola] {simulated} subida(s) simuladas vuelven a la cola para subirlas de verdad")
        self.log("[config] Configuración actualizada")
        return result

    def status(self) -> dict:
        result = {
            "running": not self.stop_event.is_set(),
            "data_dir": str(self.data_dir),
            "watch_dir": self.config.paths["watch_dir"],
            "uploaded_dir": self.config.paths["uploaded_dir"],
            "failed_dir": self.config.paths["failed_dir"],
            "dry_run": bool(self.config.settings.get("dry_run", True)),
            "targets": self.config.enabled_targets(),
            "queue": self.queue.stats(),
            "videos": self.queue.video_stats(),
        }
        result.update(self.control.snapshot())
        return result
