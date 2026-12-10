"""Huella de contenido de un vídeo para no subirlo dos veces.

No se lee el archivo entero (puede pesar varios GB): se combinan el tamaño y los
primeros y últimos 4 MB, que es donde cambian los datos al renombrar o recortar.
Es una comprobación de "mismo archivo", no un hash criptográfico de integridad.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

CHUNK = 4 * 1024 * 1024


def content_hash(path: Path) -> str:
    """Huella estable de un archivo; cadena vacía si no se puede leer."""
    path = Path(path)
    try:
        size = path.stat().st_size
        digest = hashlib.sha256()
        digest.update(str(size).encode("ascii"))
        with path.open("rb") as handle:
            digest.update(handle.read(CHUNK))
            if size > CHUNK:
                handle.seek(max(0, size - CHUNK))
                digest.update(handle.read(CHUNK))
        return digest.hexdigest()
    except OSError:
        return ""
