"""Navegador con perfil persistente para las subidas sin API oficial.

El perfil guarda la sesión ya iniciada en la plataforma, así que el programa no
maneja contraseñas: se inicia sesión una vez a mano en ese navegador.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator


@asynccontextmanager
async def open_browser(
    user_data_dir: str,
    channel: str = "msedge",
    headless: bool = False,
    viewport: tuple[int, int] = (1400, 900),
) -> AsyncIterator:
    """Abre el navegador con el perfil indicado y entrega una pestaña."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Falta Playwright: pip install playwright && playwright install chromium"
        ) from exc

    playwright = await async_playwright().start()
    context = await playwright.chromium.launch_persistent_context(
        user_data_dir=user_data_dir,
        headless=headless,
        channel=channel or None,
        viewport={"width": viewport[0], "height": viewport[1]},
        args=["--no-first-run", "--no-default-browser-check", "--disable-gpu"],
    )
    try:
        page = context.pages[0] if context.pages else await context.new_page()
        yield page
    finally:
        await context.close()
        await playwright.stop()
