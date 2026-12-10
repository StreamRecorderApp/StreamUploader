"""Subidor de prueba: no toca ninguna plataforma.

Es el que se usa mientras ``settings.dry_run`` esté en true, para probar toda
la tubería (vigilante, cola, GUI) sin subir nada de verdad.
"""
from __future__ import annotations

import asyncio

from core.metadata import Recording
from core.uploaders.base import Uploader, UploadResult


class DryRunUploader(Uploader):
    id = "dry_run"
    label = "Prueba (no sube nada)"

    async def upload(
        self,
        recording: Recording,
        title: str,
        description: str,
        tags: list[str],
    ) -> UploadResult:
        self.report(5, "Preparando")
        await asyncio.sleep(0.12)
        self.check_cancel()
        self.report(60, "Subiendo archivo")
        await asyncio.sleep(0.12)
        self.check_cancel()
        self.report(100, "Confirmando")
        await asyncio.sleep(0.06)
        self.log(f"[prueba] Subiría «{recording.path.name}» con el título «{title}»")
        return UploadResult(ok=True, url=f"file:///{recording.path.as_posix()}")
