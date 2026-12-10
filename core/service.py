"""Junta configuración, cola, vigilante y subidas en un solo motor."""
from __future__ import annotations

import asyncio
from pathlib import Path

from core.browser_session import BrowserSession
from core.config_manager import ConfigManager
from core.log_buffer import LogBuffer
from core.queue import UploadQueue
from core.uploaders import UPLOADERS
from core.watcher import Watcher
from core.worker import UploadWorker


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
        self.stop_event = asyncio.Event()
        self._tasks: list[asyncio.Task] = []

    def log(self, message: str) -> None:
        print(message, flush=True)

    # ------------------------------------------------------------ ciclo de vida

    def start(self) -> None:
        watcher = Watcher(self.config, self.queue, self.config.enabled_targets, log=self.log)
        self._tasks.append(asyncio.create_task(self._watch_loop(watcher)))
        lanes = max(1, int(self.config.settings.get("max_parallel_uploads", 1)))
        for _ in range(lanes):
            worker = UploadWorker(
                self.config, self.queue, self.browser, self.stop_event, log=self.log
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

    def request_stop(self) -> None:
        self.stop_event.set()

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
        return {
            "running": not self.stop_event.is_set(),
            "data_dir": str(self.data_dir),
            "watch_dir": self.config.paths["watch_dir"],
            "uploaded_dir": self.config.paths["uploaded_dir"],
            "failed_dir": self.config.paths["failed_dir"],
            "dry_run": bool(self.config.settings.get("dry_run", True)),
            "targets": self.config.enabled_targets(),
            "queue": self.queue.stats(),
        }
