"""Nombre con el que se sube cada grabación.

StreamRecorder nombra los archivos como
``usuario-Plataforma-2026-12-07T21_14_08+01_00.mp4``. Antes de subirlos se limpia
el nombre:

- se quita la hora (queda ``usuario-Plataforma-2026-12-07``);
- si el vídeo estaba en una subcarpeta, su nombre se añade delante cuando no
  aparezca ya;
- el nombre de la modelo se cambia por su alias, si hay uno configurado.

Aviso importante: cambiar el nombre **no** evita las retiradas por copyright.
Las plataformas comparan el contenido (huella de vídeo y audio) y atienden
reclamaciones del titular de los derechos. El alias solo evita coincidencias
por texto, así que sirve para privacidad, no para escapar de una reclamación.
"""
from __future__ import annotations

from pathlib import Path
import re

# "modelo-Plataforma-2026-12-07T21_14_08+01_00.mp4"
#   -> base "modelo-Plataforma-2026-12-07" y extensión ".mp4"
TIMESTAMP_RE = re.compile(
    r"^(?P<base>.*?-\d{4}-\d{2}-\d{2})"
    r"T\d{2}_\d{2}_\d{2}"
    r"(?:[+-]\d{2}_\d{2})?"
    r"(?P<ext>\.[^.]+)$",
    re.IGNORECASE,
)


def _separator_pattern(name: str) -> str:
    """'bunny marthy' -> patrón que admite espacios, guiones y guiones bajos."""
    parts = [re.escape(part) for part in re.split(r"[\s_-]+", name.strip()) if part]
    return r"[\s_-]+".join(parts)


def strip_session_time(filename: str) -> tuple[str, str]:
    """Separa la hora del nombre: ('modelo-Chaturbate-2026-12-07', '.mp4')."""
    match = TIMESTAMP_RE.match(filename)
    if not match:
        path = Path(filename)
        return path.stem, path.suffix
    return match.group("base"), match.group("ext")


def obfuscate(name: str, aliases: dict[str, str] | None = None) -> str:
    """Sustituye cada nombre real por su alias.

    Se ignoran mayúsculas y se admiten separadores mezclados ('a b' == 'a_b').
    Los nombres más largos van primero y todo se hace en una sola pasada, para
    que 'lucymagical1' no acabe sustituido dos veces por culpa de 'lucymagical'.
    """
    if not aliases:
        return name

    ordered = sorted(aliases.items(), key=lambda item: len(item[0]), reverse=True)
    parts: list[str] = []
    replacements: dict[str, str] = {}
    for index, (real_name, alias) in enumerate(ordered):
        pattern = _separator_pattern(real_name)
        if not pattern:
            continue
        group = f"alias{index}"
        parts.append(f"(?P<{group}>{pattern})")
        replacements[group] = alias

    if not parts:
        return name

    combined = re.compile("|".join(parts), re.IGNORECASE)
    return combined.sub(lambda match: replacements[match.lastgroup], name)


def _folder_name(path: Path, root: Path) -> str | None:
    """Nombre de la subcarpeta inmediata del vídeo respecto a la raíz."""
    try:
        relative = path.parent.relative_to(root)
    except ValueError:
        return None
    return relative.parts[-1] if relative.parts else None


def upload_name(
    path: Path,
    root: Path | None = None,
    aliases: dict[str, str] | None = None,
    strip_time: bool = True,
    prefix_folder: bool = True,
) -> str:
    """Nombre final del vídeo al subirlo (no toca nada en disco)."""
    path = Path(path)
    if strip_time:
        base, extension = strip_session_time(path.name)
    else:
        base, extension = path.stem, path.suffix

    if prefix_folder and root is not None:
        folder = _folder_name(path, Path(root))
        if folder and folder.lower() not in base.lower():
            base = f"{folder} - {base}"

    return obfuscate(base, aliases) + extension


def obfuscate_relative_dir(path: Path, root: Path, aliases: dict[str, str] | None = None) -> Path:
    """Ruta relativa con cada tramo ofuscado (para ordenar las subidas)."""
    try:
        relative = Path(path).relative_to(root)
    except ValueError:
        return Path(path)
    if not relative.parts:
        return Path()
    return Path(*[obfuscate(part, aliases) for part in relative.parts])
