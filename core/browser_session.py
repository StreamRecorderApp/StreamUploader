"""Navegador propio del programa: una ventana por perfil, con pestañas.

Se abre una sola vez y se reutiliza entre subidas: cada plataforma tiene su
pestaña dentro de la ventana de su perfil, así que no se abre un navegador por
vídeo y la sesión iniciada se mantiene.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator


class BrowserSession:
    def __init__(self, log=print):
        self.log = log
        self._playwright = None
        self._contexts: dict[str, object] = {}
        self._pages: dict[tuple[str, str], object] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    # ------------------------------------------------------------ arranque

    async def _start(self) -> None:
        if self._playwright is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError("Falta Playwright: pip install playwright") from exc
        self._playwright = await async_playwright().start()

    async def _ensure_page(self, platform: str, profile: str, channel: str, retry: bool = True):
        """Devuelve la pestaña de la plataforma, creando ventana o pestaña si hace falta."""
        await self._start()
        context = self._contexts.get(profile)
        spare = None
        if context is None:
            context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=profile,
                headless=False,
                channel=channel or None,
                viewport={"width": 1400, "height": 900},
                args=["--no-first-run", "--no-default-browser-check", "--disable-gpu"],
            )
            self._contexts[profile] = context
            spare = context.pages[0] if context.pages else None
            self.log(f"[navegador] Ventana abierta con el perfil {profile}")

        key = (profile, platform)
        page = self._pages.get(key)
        if page is None or page.is_closed():
            try:
                page = spare if spare is not None and not spare.is_closed() else await context.new_page()
            except Exception:
                # La ventana del navegador se cerró por fuera: se abre otra.
                self._contexts.pop(profile, None)
                self._pages.pop(key, None)
                if not retry:
                    raise
                self.log("[navegador] La ventana se cerró; abriendo otra")
                return await self._ensure_page(platform, profile, channel, retry=False)
            self._pages[key] = page
            self.log(f"[navegador] Pestaña: {platform}")
        return page

    # ------------------------------------------------------------ uso

    @asynccontextmanager
    async def page(self, platform: str, profile: str, channel: str = "msedge") -> AsyncIterator:
        """Pestaña de una plataforma, bloqueada mientras se usa (no se pisan dos subidas)."""
        page = await self._ensure_page(platform, profile, channel)
        key = (profile, platform)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            yield page

    async def open(self, platform: str, profile: str, url: str | None = None, channel: str = "msedge") -> str:
        """Abre (o reutiliza) la pestaña y, si se indica una URL, navega a ella."""
        async with self.page(platform, profile, channel) as page:
            if url and not page.url.startswith("http"):
                await page.goto(url, wait_until="domcontentloaded", timeout=120_000)
            return page.url

    async def close(self) -> None:
        for context in list(self._contexts.values()):
            try:
                await context.close()
            except Exception:
                pass
        self._contexts.clear()
        self._pages.clear()
        self._locks.clear()
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
