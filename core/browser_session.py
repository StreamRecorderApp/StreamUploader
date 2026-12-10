"""Navegador propio del programa: una ventana por perfil, con pestañas.

Se abre una sola vez y se reutiliza entre subidas: cada plataforma tiene su
pestaña dentro de la ventana de su perfil. Las subidas pueden hacerse con la
ventana oculta (headless); «Abrir navegador» siempre la muestra para poder
iniciar sesión.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator


class BrowserSession:
    def __init__(self, log=print, headless: bool = False):
        self.log = log
        self.headless = headless
        self._playwright = None
        self._contexts: dict[str, object] = {}
        self._modes: dict[str, bool] = {}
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

    async def _launch(self, profile: str, headless: bool, channel: str):
        """Abre el contexto persistente probando Edge, Chrome y Chromium.

        En Windows suele estar Edge; en macOS/Linux, Chrome o el Chromium que
        instala Playwright. Así el mismo motor funciona en los tres sistemas.
        """
        candidates: list[str | None] = []
        for value in (channel or None, "chrome", None):
            if value not in candidates:
                candidates.append(value)
        last: Exception | None = None
        for value in candidates:
            try:
                context = await self._playwright.chromium.launch_persistent_context(
                    user_data_dir=profile,
                    headless=headless,
                    channel=value,
                    viewport={"width": 1400, "height": 900},
                    args=["--no-first-run", "--no-default-browser-check", "--disable-gpu"],
                )
            except Exception as exc:
                last = exc
                if value:
                    self.log(f"[navegador] No se pudo abrir con {value}: {exc}")
                continue
            if value != (channel or None):
                self.log(f"[navegador] Usando {value or 'Chromium de Playwright'}")
            return context
        raise RuntimeError(
            "No se pudo abrir el navegador. Instala Edge o Chrome, o ejecuta "
            "'playwright install chromium'."
        ) from last

    async def _ensure_page(
        self,
        platform: str,
        profile: str,
        channel: str,
        headless: bool,
        retry: bool = True,
    ):
        """Devuelve la pestaña de la plataforma, creando ventana o pestaña si hace falta."""
        await self._start()
        context = self._contexts.get(profile)

        # Si se cambia entre ventana visible y oculta hay que reabrir el contexto,
        # pero nunca con una subida en marcha.
        if context is not None and self._modes.get(profile) != headless:
            busy = any(
                lock.locked() for (locked_profile, _), lock in self._locks.items()
                if locked_profile == profile
            )
            if busy:
                raise RuntimeError(
                    "El navegador está ocupado con una subida; espera a que termine para abrirlo"
                )
            try:
                await context.close()
            except Exception:
                pass
            self._contexts.pop(profile, None)
            self._modes.pop(profile, None)
            self._pages = {key: page for key, page in self._pages.items() if key[0] != profile}
            self.log("[navegador] Cambiando entre ventana visible y oculta")
            context = None

        spare = None
        if context is None:
            context = await self._launch(profile, headless, channel)
            self._contexts[profile] = context
            self._modes[profile] = headless
            spare = context.pages[0] if context.pages else None
            modo = "oculta" if headless else "visible"
            self.log(f"[navegador] Ventana {modo} con el perfil {profile}")

        key = (profile, platform)
        page = self._pages.get(key)
        if page is None or page.is_closed():
            try:
                page = spare if spare is not None and not spare.is_closed() else await context.new_page()
            except Exception:
                # La ventana del navegador se cerró por fuera: se abre otra.
                self._contexts.pop(profile, None)
                self._modes.pop(profile, None)
                self._pages.pop(key, None)
                if not retry:
                    raise
                self.log("[navegador] La ventana se cerró; abriendo otra")
                return await self._ensure_page(platform, profile, channel, headless, retry=False)
            self._pages[key] = page
            self.log(f"[navegador] Pestaña: {platform}")
        return page

    # ------------------------------------------------------------ uso

    @asynccontextmanager
    async def page(
        self,
        platform: str,
        profile: str,
        channel: str = "msedge",
        headless: bool | None = None,
    ) -> AsyncIterator:
        """Pestaña de una plataforma, bloqueada mientras se usa (no se pisan dos subidas)."""
        mode = self.headless if headless is None else headless
        page = await self._ensure_page(platform, profile, channel, mode)
        key = (profile, platform)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            yield page

    async def open(self, platform: str, profile: str, url: str | None = None, channel: str = "msedge") -> str:
        """Abre la pestaña en una ventana visible y, si se indica una URL, navega a ella."""
        async with self.page(platform, profile, channel, headless=False) as page:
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
        self._modes.clear()
        self._pages.clear()
        self._locks.clear()
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
