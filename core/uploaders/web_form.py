"""Base para subidores que rellenan el formulario web de una plataforma.

Cada plataforma define su URL y sus selectores por defecto. En ``config.yaml``
se pueden sobrescribir sin tocar el código cuando la web cambie:

    platforms:
      xvideos:
        selectors:
          title: "input[name='title']"
          publish: "button[type='submit']"

Si una subida falla, se guarda el HTML y una captura de la página en la carpeta
de depuración para localizar los selectores nuevos.
"""
from __future__ import annotations

import time
from pathlib import Path

from core.metadata import Recording
from core.uploaders.base import AUTH, PERMANENT, TEMPORARY, UploadCancelled, Uploader, UploadResult
from core.uploaders.browser import open_browser


async def find_first(page, selectors: list[str]):
    """Primer elemento que exista de una lista de selectores."""
    for selector in selectors:
        try:
            locator = page.locator(selector)
            if await locator.count():
                return locator.first
        except Exception:
            continue
    return None


async def fill_first(page, selectors: list[str], value: str) -> bool:
    field = await find_first(page, selectors)
    if field is None:
        return False
    await field.fill(value)
    return True


async def click_first(page, selectors: list[str]) -> bool:
    button = await find_first(page, selectors)
    if button is None:
        return False
    try:
        await button.scroll_into_view_if_needed()
    except Exception:
        pass
    await button.click(force=True)
    return True


async def wait_for_texts(page, phrases: list[str], timeout: float, cancelled=None) -> str | None:
    """Espera a que el cuerpo de la página contenga alguna frase."""
    deadline = time.monotonic() + timeout
    lowered = [phrase.lower() for phrase in phrases if phrase]
    while time.monotonic() < deadline:
        if cancelled is not None and cancelled():
            raise UploadCancelled()
        await page.wait_for_timeout(1000)
        try:
            text = (await page.locator("body").inner_text()).lower()
        except Exception:
            continue
        for phrase in lowered:
            if phrase in text:
                return phrase
    return None


class WebFormUploader(Uploader):
    """Subidor genérico de una plataforma con formulario web."""

    upload_url: str = ""
    default_selectors: dict[str, list[str]] = {}
    default_success_texts: list[str] = [
        "upload complete",
        "successfully uploaded",
        "upload successful",
        "video uploaded",
    ]

    # ------------------------------------------------------------ configuración

    def selector(self, key: str) -> list[str]:
        """Selectores de un campo: primero los de config.yaml, si no los de serie."""
        override = (self.options.get("selectors") or {}).get(key)
        if override:
            return override if isinstance(override, list) else [str(override)]
        return list(self.default_selectors.get(key, []))

    def success_texts(self) -> list[str]:
        values = self.options.get("success_texts")
        if values:
            return [str(value) for value in values]
        return list(self.default_success_texts)

    def available(self) -> tuple[bool, str]:
        if not self.ready:
            return False, self.not_ready_reason or "Todavía no disponible"
        if not self.options.get("user_data_dir"):
            return False, f"Falta platforms.{self.id}.user_data_dir en config.yaml"
        try:
            import playwright  # noqa: F401
        except ImportError:
            return False, "Falta Playwright (pip install playwright)"
        return True, ""

    # ------------------------------------------------------------ subida

    async def upload(
        self,
        recording: Recording,
        title: str,
        description: str,
        tags: list[str],
    ) -> UploadResult:
        ok, reason = self.available()
        if not ok:
            return UploadResult(ok=False, error=reason)

        channel = str(self.options.get("browser_channel") or "msedge")
        timeout = float(self.options.get("upload_timeout_seconds") or 600)
        tags = [tag for tag in tags if tag]
        profile = str(self.options["user_data_dir"])

        if self.session is not None:
            async with self.session.page(self.id, profile, channel) as page:
                return await self._upload_on_page(page, recording, title, description, tags, timeout)

        async with open_browser(profile, channel=channel) as page:
            return await self._upload_on_page(page, recording, title, description, tags, timeout)

    async def _upload_on_page(
        self,
        page,
        recording: Recording,
        title: str,
        description: str,
        tags: list[str],
        timeout: float,
    ) -> UploadResult:
        try:
            self.report(0, "Abriendo la web")
            await page.goto(self.upload_page_url(), wait_until="domcontentloaded", timeout=120_000)
            await page.wait_for_timeout(2000)
            self.check_cancel()

            login_marker = str(self.options.get("login_marker") or "/login")
            logged_out = bool(login_marker and login_marker in page.url.lower())
            if not logged_out:
                try:
                    logged_out = bool(await page.locator("input[type='password']").count())
                except Exception:
                    logged_out = False
            if logged_out:
                return UploadResult(
                    ok=False,
                    error=f"La sesión de {self.label} ha caducado: inicia sesión en el navegador del perfil",
                    kind=AUTH,
                )

            file_input = await find_first(page, self.selector("file_input"))
            if file_input is None:
                raise RuntimeError("No se encontró el selector de archivos")
            await file_input.set_input_files(str(recording.path))
            self.log(f"[{self.id}] Archivo seleccionado")
            self.report(0, "Subiendo archivo")

            if await fill_first(page, self.selector("title"), title):
                self.log(f"[{self.id}] Título: {title}")
            else:
                self.log(f"[{self.id}] [!] No se encontró el campo de título")

            if description and await fill_first(page, self.selector("description"), description):
                self.log(f"[{self.id}] Descripción rellenada")

            for tag in tags:
                await self._add_tag(page, tag)

            for label in [str(category) for category in (self.options.get("categories") or [])]:
                await self._check_label(page, label)

            if not await click_first(page, self.selector("publish")):
                raise RuntimeError("No se encontró el botón de publicar/subir")

            self.report(100, "Confirmando")
            confirmed = await wait_for_texts(
                page, self.success_texts(), timeout, cancelled=self.is_cancelled
            )
            if confirmed is None:
                raise TimeoutError(f"No se confirmó la subida en {int(timeout)} s")
            self.log(f"[{self.id}] Subida confirmada ('{confirmed}')")
            return UploadResult(ok=True)

        except UploadCancelled:
            raise
        except Exception as exc:
            await self._dump_debug(page, recording)
            return UploadResult(
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                kind=PERMANENT if isinstance(exc, RuntimeError) else TEMPORARY,
            )

    async def _add_tag(self, page, tag: str) -> bool:
        field = await find_first(page, self.selector("tags"))
        if field is None:
            return False
        await field.fill(tag)
        await page.wait_for_timeout(200)
        add_button = await find_first(page, self.selector("add_tag"))
        if add_button is not None:
            await add_button.click(force=True)
        else:
            await field.press("Enter")
        await page.wait_for_timeout(150)
        self.log(f"[{self.id}] Etiqueta: {tag}")
        return True

    async def _check_label(self, page, label: str) -> None:
        try:
            target = page.get_by_label(label, exact=False)
            if await target.count():
                await target.first.check(force=True)
        except Exception:
            pass

    async def _dump_debug(self, page, recording: Recording) -> None:
        folder = Path(
            self.options.get("debug_dir")
            or Path(self.options.get("user_data_dir") or ".") / "debug"
        )
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            stem = f"{self.id}_{recording.path.stem}_{stamp}"
            (folder / f"{stem}.html").write_text(await page.content(), encoding="utf-8")
            await page.screenshot(path=str(folder / f"{stem}.png"), full_page=True)
            self.log(f"[{self.id}] Página guardada para depurar selectores: {folder}")
        except Exception:
            pass
