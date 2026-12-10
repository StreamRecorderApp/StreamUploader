"""Token del motor.

La API solo escucha en 127.0.0.1, pero cualquier web abierta en el navegador
podría intentar hablar con ella. El token impide que lo consiga: la app de
escritorio lo lee del archivo y lo manda en la cabecera X-SU-Token.
"""
from __future__ import annotations

import secrets
from pathlib import Path

TOKEN_FILE = ".engine_token"


def read_token(data_dir: Path) -> str:
    """Devuelve el token del motor, creándolo la primera vez."""
    token_path = Path(data_dir) / TOKEN_FILE
    if token_path.is_file():
        token = token_path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(token, encoding="utf-8")
    return token
