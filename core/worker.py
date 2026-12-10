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
from core.fingerprint import content_hash
from core.metadata import Recording
from core.naming import upload_name
from core.queue import UploadQueue
from core.uploaders import build_uploader
from core.uploaders.base import AUTH, UploadCancelled


def _unique_destination(folder: Path, name: str) -> Path:
    destination = folder / name
    counter = 2
    while destination.exists():
        destination = folder / f"{Path(name).stem} ({counter}){Path(name).suffix}"
        counter += 1
    return destination


def _is_inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def settle_file(config: ConfigManager, queue: UploadQueue, path: Path, log=print) -> None:
    """Mueve el archivo cuando ya no le queda ninguna subida abierta.

    Se usa al terminar un vídeo y también cuando el vigilante detecta un
    duplicado, para que no se quede ocupando la carpeta de origen.
    """
    if config.settings.get("dry_run"):
        return
    path = Path(path)
    if not path.is_file():
        return
    state = queue.closed_state(path)
    if state is None:
        return

    try:
        resolved = path.resolve()
        watch = Path(config.paths["watch_dir"]).resolve()
        uploaded = Path(config.paths["uploaded_dir"]).resolve()
        failed = Path(config.paths["failed_dir"]).resolve()
    except OSError:
        return

    # Ya está en su carpeta definitiva.
    if _is_inside(resolved, uploaded):
        return
    if not (_is_inside(resolved, watch) or _is_inside(resolved, failed)):
        return

    if state == "error":
        if _is_inside(resolved, failed):
            return
        folder = Path(config.paths["failed_dir"])
    elif config.settings.get("delete_after_upload"):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            log(f"[!] No se pudo borrar {path.name}: {exc}")
            return
        log(f"[borrar] {path.name}")
        return
    else:
        folder = Path(config.paths["uploaded_dir"])

    folder.mkdir(parents=True, exist_ok=True)
    destination = _unique_destination(folder, path.name)
    try:
        shutil.move(str(path), str(destination))
    except OSError as exc:
        # El vigilante y el trabajador pueden intentar archivarlo a la vez.
        log(f"[!] No se pudo mover {path.name}: {exc}")
        return
    # La cola pasa a apuntar a la nueva ruta: así se puede reintentar un vídeo
    # que se quedó a medias sin perder de vista el archivo.
    if queue.repath(path, destination) == 0:
        log(f"[!] No se pudo actualizar la ruta en la cola; el archivo está en {destination}")
    log(f"[mover] {path.name} → {folder}")


class UploadWorker:
    """Un carril de subida: procesa un vídeo completo antes de coger el siguiente."""

    def __init__(
        self,
        config: ConfigManager,
        queue: UploadQueue,
        browser,
        stop: asyncio.Event,
        log: Callable[[str], None] = print,
        control=None,
    ):
        self.config = config
        self.queue = queue
        self.browser = browser
        self.stop = stop
        self.log = log
        self.control = control

    async def run(self) -> None:
        while not self.stop.is_set():
            if self.control is not None:
                await self.control.wait_ready()
                if self.stop.is_set():
                    return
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

        if await self._is_duplicate(path, jobs):
            return

        results: list[bool] = []
        for index, job in enumerate(jobs):
            if self._cancel_requested():
                self.queue.release([item["id"] for item in jobs[index:]])
                self.log(f"[cancelado] {path.name}: se deja en la cola para más tarde")
                self._pause_after_cancel(path)
                return

            try:
                outcome = await self._process(job)
            except UploadCancelled:
                self.queue.release([item["id"] for item in jobs[index:]])
                self.log(f"[cancelado] {path.name}: subida detenida por el usuario")
                self._pause_after_cancel(path)
                return
            except Exception as exc:
                # Un fallo inesperado no debe matar el carril de subidas.
                self.queue.mark_error(job["id"], str(exc), retry=False)
                self.log(f"[!] Error inesperado con {path.name} en {job['target']}: {exc}")
                outcome = "failed"
            finally:
                if self.control is not None:
                    self.control.finish()

            if outcome == "auth":
                self.queue.release([item["id"] for item in jobs[index:]])
                reason = job.get("_auth_reason") or "La sesión ha caducado"
                if self.control is not None:
                    self.control.pause(reason)
                self.log(f"[pausa] {reason}. La cola se detiene hasta que inicies sesión")
                return

            results.append(outcome == "ok")

        if results and all(results):
            self.log(f"[ok] {path.name} subido en todas las plataformas")
        else:
            self.log(f"[!] {path.name} no se completó en todas las plataformas")
        self._settle(path)

    async def _is_duplicate(self, path: Path, jobs: list[dict]) -> bool:
        """Si el mismo contenido ya se subió antes, no se vuelve a subir."""
        if not path.is_file():
            return False
        digest = next((job.get("content_hash") for job in jobs if job.get("content_hash")), "")
        if not digest:
            digest = await asyncio.to_thread(content_hash, path)
            if digest:
                self.queue.set_hash(path, digest)
        duplicate = self.queue.find_uploaded_by_hash(digest, path)
        if not duplicate:
            return False
        reason = f"Duplicado de {Path(duplicate).name}"
        for job in jobs:
            self.queue.mark_skipped(job["id"], reason)
        self.log(f"[=] {path.name} es idéntico a {Path(duplicate).name}: se salta")
        self._settle(path)
        return True

    async def _process(self, job: dict) -> str:
        """Sube un vídeo a una plataforma. Devuelve 'ok', 'failed' o 'auth'."""
        path = Path(job["path"])
        if not path.is_file():
            self.queue.mark_error(job["id"], "El archivo ya no existe", retry=False)
            return "failed"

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
            target,
            options,
            dry_run=dry_run,
            log=self.log,
            session=self.browser,
            on_progress=self._on_progress,
            cancelled=self._cancel_requested,
        )

        size = 0
        try:
            size = path.stat().st_size
        except OSError:
            pass
        if self.control is not None:
            self.control.start(
                path=path.name,
                path_full=str(path),
                target=target,
                label=uploader.label,
                title=title,
                model=recording.model,
                size_bytes=size,
            )

        self.log(f"[>] {path.name} → {uploader.label} «{title}»")
        try:
            result = await uploader.upload(recording, title, description, tags)
        except UploadCancelled:
            raise
        except Exception as exc:
            self.log(f"[!] Error inesperado con {path.name} en {target}: {exc}")
            self.queue.mark_error(job["id"], str(exc), retry=False)
            return "failed"

        if result.ok:
            self.queue.mark_done(job["id"], result.url)
            self.log(f"[ok] {path.name} → {uploader.label}")
            return "ok"

        if result.kind == AUTH:
            job["_auth_reason"] = result.error or "La sesión ha caducado"
            return "auth"

        attempts = int(job.get("attempts") or 0) + 1
        max_attempts = int(self.config.settings.get("max_attempts", 3))
        retry = result.kind != "permanent" and attempts < max_attempts
        self.queue.mark_error(job["id"], result.error or "Error desconocido", retry=retry)
        self.log(
            f"[!] {path.name} falló en {uploader.label}: {result.error} "
            f"({'se reintenta' if retry else 'sin más reintentos'})"
        )
        if retry:
            # Pequeña espera para no reintentar en bucle cerrado.
            await asyncio.sleep(min(30.0, 2.0**attempts))
        return "failed"

    # ------------------------------------------------------------ control

    def _on_progress(self, percent, stage) -> None:
        if self.control is not None:
            self.control.progress(percent, stage)

    def _cancel_requested(self) -> bool:
        return bool(self.control is not None and self.control.cancelled())

    def _clear_cancel(self) -> None:
        if self.control is not None:
            self.control.clear_cancel()
            self.control.finish()

    def _pause_after_cancel(self, path: Path) -> None:
        """Deja la cola parada tras cancelar para no reanudar sola la misma subida.

        El vídeo cancelado vuelve a la cola sin gastar intentos; el motor queda en
        pausa y espera a que el usuario pulse «Reanudar».
        """
        self._clear_cancel()
        if self.control is not None:
            self.control.pause(f"Subida cancelada: {path.name}")
        self._settle(path)

    # ------------------------------------------------------------ archivos

    def _settle(self, path: Path) -> None:
        settle_file(self.config, self.queue, path, self.log)
