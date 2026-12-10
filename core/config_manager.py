"""Carga y guarda config.yaml y resuelve las rutas por defecto de cada sistema."""
from __future__ import annotations

import copy
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

SETTINGS_DEFAULTS: dict[str, Any] = {
    "poll_seconds": 5,
    "stable_seconds": 15,
    "max_parallel_uploads": 1,
    "max_attempts": 3,
    "dry_run": True,
    "delete_after_upload": False,
    "headless_browser": False,
}

NAMING_DEFAULTS: dict[str, Any] = {
    "strip_time": True,
    "prefix_folder": True,
    "aliases": {},
}

PLATFORM_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "user_data_dir": "",
    "browser_channel": "msedge",
    "title_template": "{upload_name}",
    "description_template": "",
    "tags": [],
}


def platform_names() -> tuple[str, ...]:
    """Plataformas registradas en el motor."""
    from core.uploaders import UPLOADERS

    return tuple(UPLOADERS)


def platform_paths() -> dict[str, str]:
    """Carpetas por defecto de este sistema.

    La de vigilancia es la salida por defecto de StreamRecorder: así se recogen
    directamente las grabaciones nuevas sin configurar nada.
    """
    home = Path.home()
    if sys.platform == "win32":
        videos = home / "Videos"
    elif sys.platform == "darwin":
        videos = home / "Movies"
    else:
        videos = Path(os.environ.get("XDG_VIDEOS_DIR") or home / "Videos")
    watch = videos / "StreamRecorder"
    return {
        "watch_dir": str(watch),
        "uploaded_dir": str(watch / "uploaded"),
        "failed_dir": str(watch / "failed"),
    }


def _foreign_path(value: str) -> bool:
    """True si la ruta parece de otro sistema y aquí no puede existir."""
    if not value:
        return False
    if os.name == "nt":
        return value.startswith("/") and not value.startswith("//")
    return bool(re.match(r"^[A-Za-z]:[\\/]", value))


def _deep_merge(base: dict, override: dict) -> dict:
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _defaults() -> dict[str, Any]:
    return {
        "paths": platform_paths(),
        "settings": copy.deepcopy(SETTINGS_DEFAULTS),
        "naming": copy.deepcopy(NAMING_DEFAULTS),
        "platforms": {name: copy.deepcopy(PLATFORM_DEFAULTS) for name in platform_names()},
    }


class ConfigManager:
    """config.yaml en memoria, con las rutas ya resueltas para este sistema."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "config.yaml"
        self._data: dict[str, Any] = {}

    # ------------------------------------------------------------ carga y guardado

    def load(self) -> "ConfigManager":
        raw: dict[str, Any] = {}
        if self.path.is_file():
            loaded = yaml.safe_load(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        self._data = _deep_merge(_defaults(), raw)
        self._resolve_paths()
        return self

    def save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(self._data, allow_unicode=True, sort_keys=False)
        self.path.write_text(text, encoding="utf-8")

    def update(self, data: dict) -> dict:
        """Mezcla cambios, resuelve rutas y guarda en disco."""
        if not isinstance(data, dict):
            raise ValueError("La configuración debe ser un objeto")
        self._data = _deep_merge(self._data, data)
        self._resolve_paths()
        self.save()
        return self.to_dict()

    def _resolve_paths(self) -> None:
        defaults = platform_paths()
        paths = self._data.setdefault("paths", {})
        for key, default in defaults.items():
            value = str(paths.get(key) or "").strip()
            if value:
                value = os.path.expandvars(os.path.expanduser(value))
            paths[key] = value if value and not _foreign_path(value) else default

        # El navegador del programa usa siempre un perfil propio: nunca el navegador
        # personal. Por defecto, una carpeta dentro de los datos de StreamUploader.
        profile_default = str(self.data_dir / "browser-profile")
        for platform in self._data.get("platforms", {}).values():
            value = str(platform.get("user_data_dir") or "").strip()
            platform["user_data_dir"] = (
                os.path.expandvars(os.path.expanduser(value)) if value else profile_default
            )

    # ------------------------------------------------------------ acceso

    @property
    def paths(self) -> dict[str, str]:
        return self._data["paths"]

    @property
    def settings(self) -> dict[str, Any]:
        return self._data["settings"]

    @property
    def naming(self) -> dict[str, Any]:
        return self._data["naming"]

    @property
    def platforms(self) -> dict[str, dict]:
        return self._data["platforms"]

    def platform_options(self, name: str) -> dict:
        return self.platforms.get(name) or {}

    def enabled_targets(self) -> list[str]:
        return [name for name in platform_names() if self.platform_options(name).get("enabled")]

    def to_dict(self) -> dict:
        return copy.deepcopy(self._data)
