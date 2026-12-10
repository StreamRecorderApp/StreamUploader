"""Registro de subidores disponibles.

Para añadir una plataforma nueva: crea su clase (hereda de Uploader o de
WebFormUploader), añádela a UPLOADERS y configura su bloque en config.yaml.
"""
from __future__ import annotations

from core.uploaders.base import UploadResult, Uploader
from core.uploaders.dry_run import DryRunUploader
from core.uploaders.eporner import EpornerUploader
from core.uploaders.spankbang import SpankbangUploader
from core.uploaders.xvideos import XvideosUploader

UPLOADERS: dict[str, type[Uploader]] = {
    cls.id: cls for cls in (EpornerUploader, XvideosUploader, SpankbangUploader)
}


def build_uploader(
    target: str,
    options: dict | None,
    dry_run: bool,
    log=print,
    session=None,
    on_progress=None,
    cancelled=None,
) -> Uploader:
    """Crea el subidor de una plataforma (o el de prueba si dry_run está activo)."""
    kwargs = {
        "log": log,
        "session": session,
        "on_progress": on_progress,
        "cancelled": cancelled,
    }
    if dry_run:
        return DryRunUploader(options, **kwargs)
    uploader_class = UPLOADERS.get(target)
    if uploader_class is None:
        raise ValueError(f"Plataforma desconocida: {target}")
    return uploader_class(options, **kwargs)


def platform_status(platforms: dict[str, dict]) -> list[dict]:
    """Estado de cada plataforma para mostrarlo en la GUI."""
    result = []
    for name, uploader_class in UPLOADERS.items():
        options = platforms.get(name) or {}
        uploader = uploader_class(options)
        available, reason = uploader.available()
        result.append(
            {
                "id": name,
                "label": uploader.label,
                "enabled": bool(options.get("enabled")),
                "ready": uploader.ready,
                "available": available,
                "reason": reason,
            }
        )
    return result
