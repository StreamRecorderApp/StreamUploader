"""Interfaz común de los subidores de cada plataforma."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from core.metadata import Recording


@dataclass
class UploadResult:
    ok: bool
    url: str | None = None
    error: str | None = None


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
    ):
        self.options = options or {}
        self.log = log
        # Navegador compartido del programa (None = cada subida abre el suyo).
        self.session = session

    def upload_page_url(self) -> str:
        return str(self.options.get("upload_url") or self.upload_url)

    def available(self) -> tuple[bool, str]:
        """(disponible, motivo si no lo está)."""
        return True, ""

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
        devuelven como ``UploadResult(ok=False, error=...)``; el motor decide si
        reintentar. Solo las excepciones inesperadas escapan.
        """
