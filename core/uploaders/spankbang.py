"""Subidor de SpankBang (formulario web con Playwright).

Los selectores son un punto de partida: la web cambia a menudo. Si falla, se
guarda el HTML de la página en la carpeta de depuración y se pueden ajustar
desde config.yaml (platforms.spankbang.selectors) sin tocar el código.
"""
from __future__ import annotations

from core.uploaders.web_form import WebFormUploader


class SpankbangUploader(WebFormUploader):
    id = "spankbang"
    label = "SpankBang"
    upload_url = "https://spankbang.com/upload"
    ready = False
    not_ready_reason = "Todavía no disponible: falta cuenta y probar los selectores"

    default_selectors = {
        "file_input": ["input[type='file']"],
        "title": [
            "input[name='title']",
            "input[id='title']",
            "input[placeholder*='title' i]",
        ],
        "description": [
            "textarea[name*='desc' i]",
            "textarea[placeholder*='desc' i]",
        ],
        "tags": [
            "input[name*='tag' i]",
            "input[placeholder*='tag' i]",
        ],
        "add_tag": ["button:has-text('Add')"],
        "publish": [
            "button[type='submit']",
            "input[type='submit']",
            "button:has-text('Upload')",
        ],
    }
