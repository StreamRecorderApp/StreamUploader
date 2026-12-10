"""Interfaz común de los subidores de cada plataforma."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from core.metadata import Recording

# Motivo del fallo, para que el motor sepa si merece la pena reintentar.
TEMPORARY = "temporary"  # red, timeout, página a medias: reintentar
PERMANENT = "permanent"  # rechazo, archivo inválido, formulario cambiado: no insistir
AUTH = "auth"  # sesión caducada: pausar la cola y avisar


@dataclass
class UploadResult:
    ok: bool
    url: str | None = None
    error: str | None = None
    kind: str = TEMPORARY


class UploadCancelled(Exception):
    """El usuario ha cancelado la subida en curso."""


class Uploader(ABC):
    """Un subidor sabe subir un vídeo a una plataforma concreta."""

    id: str = ""
    label: str = ""
    # False mientras falte algo para poder usarlo (cuenta, selectores probados...).
    ready: bool = True
    not_ready_reason: str = ""
    upload_url: str = ""

    def __init__(
        self,
        options: dict | None = None,
        log: Callable[[str], None] = print,
        session=None,
        on_progress: Callable[[float | None, str | None], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
    ):
        self.options = options or {}
        self.log = log
        # Navegador compartido del programa (None = cada subida abre el suyo).
        self.session = session
        self.on_progress = on_progress
        self.cancelled = cancelled

    def upload_page_url(self) -> str:
        return str(self.options.get("upload_url") or self.upload_url)

    def available(self) -> tuple[bool, str]:
        """(disponible, motivo si no lo está)."""
        return True, ""

    # ------------------------------------------------------------ progreso

    def report(self, percent: float | None = None, stage: str | None = None) -> None:
        if self.on_progress is not None:
            self.on_progress(percent, stage)

    def is_cancelled(self) -> bool:
        return bool(self.cancelled and self.cancelled())

    def check_cancel(self) -> None:
        if self.is_cancelled():
            raise UploadCancelled()

    @abstractmethod
    async def upload(
        self,
        recording: Recording,
        title: str,
        description: str,
        tags: list[str],
    ) -> UploadResult:
        """Sube el vídeo y devuelve el resultado.

        Los fallos esperables (sesión caducada, formulario cambiado, timeout) se
        devuelven como ``UploadResult(ok=False, error=..., kind=...)``; el motor
        decide si reintentar o pausar. Solo las excepciones inesperadas escapan.
        """
