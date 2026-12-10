"""Subidor de Eporner (formulario web con Playwright).

Adaptado del script ``eporner-uploader.py``: mismos pasos y selectores, pero
dentro de la cola de StreamUploader. Un trabajo = un vídeo: sin ``input()`` y
sin mover archivos (eso lo hace el motor cuando confirma la subida).

El perfil del navegador guarda la sesión iniciada; si caduca, hay que volver a
entrar a mano en ese perfil.
"""
from __future__ import annotations

import time

from core.metadata import Recording
from core.uploaders.base import AUTH, PERMANENT, TEMPORARY, UploadCancelled, Uploader, UploadResult
from core.uploaders.browser import open_browser

UPLOAD_URL = "https://www.eporner.com/upload_do/"

PLATAFORMAS_CONOCIDAS = [
    "Chaturbate",
    "BongaCams",
    "Stripchat",
    "Camsoda",
    "MyFreeCams",
    "OnlyFans",
    "AmateurTV",
]

# Textos con los que Eporner indica que el vídeo no se va a publicar: reintentar
# no sirve de nada, así que se marca como error permanente.
RECHAZOS = (
    "already been uploaded",
    "already uploaded",
    "already exists",
    "has been rejected",
    "video was rejected",
    "duplicate video",
)


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.strip().lower()
        if key and key not in seen:
            seen.add(key)
            result.append(value.strip())
    return result


def _clean_title(title: str) -> str:
    return " ".join(title.split())[:200]


class EpornerUploader(Uploader):
    id = "eporner"
    label = "Eporner"
    upload_url = UPLOAD_URL
    # Motivo del rechazo de la última subida (si lo hubo).
    _rejection: str | None = None

    def available(self) -> tuple[bool, str]:
        if not self.options.get("user_data_dir"):
            return False, "Falta platforms.eporner.user_data_dir en config.yaml"
        try:
            import playwright  # noqa: F401
        except ImportError:
            return False, "Falta Playwright (pip install playwright)"
        return True, ""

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

        categories = [str(c) for c in (self.options.get("categories") or ["Amateur", "Webcam"])]
        extra_tags = [str(t) for t in (self.options.get("extra_tags") or ["homemade", "webcam"])]
        channel = str(self.options.get("browser_channel") or "msedge")
        timeout = float(self.options.get("upload_timeout_seconds") or 3600)
        clean_title = _clean_title(title) or _clean_title(recording.path.stem)
        profile = str(self.options["user_data_dir"])

        if self.session is not None:
            async with self.session.page(self.id, profile, channel) as page:
                return await self._upload_on_page(
                    page, recording, clean_title, categories, extra_tags, tags, timeout
                )

        async with open_browser(profile, channel=channel) as page:
            return await self._upload_on_page(
                page, recording, clean_title, categories, extra_tags, tags, timeout
            )

    async def _upload_on_page(
        self,
        page,
        recording: Recording,
        clean_title: str,
        categories: list[str],
        extra_tags: list[str],
        tags: list[str],
        timeout: float,
    ) -> UploadResult:
        try:
            self.report(0, "Abriendo Eporner")
            self._rejection = None
            await page.goto(self.upload_page_url(), wait_until="domcontentloaded", timeout=120_000)
            await page.wait_for_timeout(3000)
            self.check_cancel()
            logged_out = "login" in page.url.lower()
            if not logged_out:
                try:
                    logged_out = bool(await page.locator("input[type='password']").count())
                except Exception:
                    logged_out = False
            if logged_out:
                return UploadResult(
                    ok=False,
                    error="La sesión de Eporner ha caducado: inicia sesión en el navegador del perfil",
                    kind=AUTH,
                )
            await self._ensure_on_upload_form(page)
            published = await self._process_video(
                page, recording, clean_title, categories, extra_tags, tags, timeout
            )
        except UploadCancelled:
            raise
        except Exception as exc:
            return UploadResult(
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                kind=PERMANENT if isinstance(exc, RuntimeError) else TEMPORARY,
            )

        if not published:
            if self._rejection:
                return UploadResult(
                    ok=False,
                    error=f"Eporner no aceptó el vídeo: {self._rejection}",
                    kind=PERMANENT,
                )
            return UploadResult(ok=False, error="No se pudo confirmar la publicación en Eporner")
        return UploadResult(ok=True)

    # ------------------------------------------------------------ pasos del formulario

    async def _process_video(
        self,
        page,
        recording: Recording,
        title: str,
        categories: list[str],
        extra_tags: list[str],
        tags: list[str],
        timeout: float,
    ) -> bool:
        self.log(f"[eporner] Preparando {recording.path.name}")

        await self._ensure_on_upload_form(page)
        self.check_cancel()
        await self._install_progress_hook(page)
        file_input = await self._find_file_input(page)
        await file_input.set_input_files(str(recording.path))
        self.log("[eporner] Archivo seleccionado")
        self.report(0, "Subiendo archivo")

        if not await self._fill_title(page, title):
            self.log("[eporner] [!] No se encontró el campo de título")

        platform_tag = next(
            (platform for platform in PLATAFORMAS_CONOCIDAS if platform.lower() in title.lower()),
            "Amateur",
        )
        all_tags = _dedupe([platform_tag, *extra_tags, *tags])
        self.log(f"[eporner] Etiquetas: {', '.join(all_tags)}")
        for tag in all_tags:
            await self._fill_tags(page, tag)

        await self._select_categories(page, categories)
        await self._mark_homemade(page)
        await self._accept_terms(page)
        await self._wait_for_upload(page, timeout)
        self.report(100, "Publicando")
        await self._publish(page)
        self.report(100, "Confirmando")
        return await self._wait_for_result(page)

    async def _install_progress_hook(self, page) -> None:
        """Escucha el progreso real del XHR de la web (si usa uno).

        La barra ``<progress>`` de Eporner no siempre está en el DOM, así que se
        engancha un oyente al envío: el porcentaje queda en ``window.__suProgress``
        y se lee mientras dura la subida.
        """
        script = """() => {
            if (window.__suHooked) { window.__suProgress = 0; return; }
            window.__suHooked = true;
            window.__suProgress = 0;
            const proto = XMLHttpRequest.prototype;
            const open = proto.open;
            proto.open = function (...args) {
                try {
                    this.upload.addEventListener('progress', (event) => {
                        if (event.lengthComputable && event.total) {
                            window.__suProgress = (event.loaded / event.total) * 100;
                        }
                    });
                } catch (error) {}
                return open.apply(this, args);
            };
        }"""
        try:
            await page.evaluate(script)
        except Exception as exc:
            self.log(f"[eporner] No se pudo activar la barra de progreso: {exc}")

    async def _ensure_on_upload_form(self, page) -> None:
        await page.wait_for_timeout(1000)
        if await page.locator("input[type='file']").count():
            return

        selectors = [
            "xpath=//a[contains(., 'UPLOAD VIDEO') and not(ancestor::header)]",
            "xpath=//div[contains(text(), 'UPLOAD VIDEO')]",
            "a:has-text('UPLOAD VIDEO')",
            "button:has-text('UPLOAD VIDEO')",
        ]
        for selector in selectors:
            locator = page.locator(selector)
            if await locator.count():
                target = locator.last
                if await target.is_visible():
                    self.log("[eporner] Entrando al formulario de subida")
                    try:
                        await target.click(force=True, timeout=60_000)
                    except Exception:
                        pass
                    break

        try:
            await page.wait_for_selector("input[type='file']", state="attached", timeout=60_000)
        except Exception:
            pass

    async def _find_file_input(self, page):
        inputs = page.locator("input[type='file']")
        if not await inputs.count():
            raise RuntimeError("No se encontró el selector de archivos de Eporner")
        return inputs.first

    async def _fill_title(self, page, title: str) -> bool:
        selectors = [
            "input[placeholder*='descriptive title' i]",
            "input[name='title']",
            "input[id='title']",
        ]
        for selector in selectors:
            locator = page.locator(selector)
            if await locator.count():
                await locator.first.fill(title)
                self.log(f"[eporner] Título: {title}")
                return True
        return False

    async def _fill_tags(self, page, tag: str) -> bool:
        selectors = [
            "input[placeholder*='Add a tag' i]",
            "input[name*='tag' i]",
        ]
        for selector in selectors:
            locator = page.locator(selector)
            if await locator.count():
                await locator.first.fill(tag)
                await page.wait_for_timeout(250)
                add_button = page.locator("button:has-text('Add')")
                if await add_button.count():
                    await add_button.first.click(force=True)
                else:
                    await locator.first.press("Enter")
                self.log(f"[eporner] Etiqueta añadida: {tag}")
                await page.wait_for_timeout(200)
                return True
        return False

    async def _select_categories(self, page, categories: list[str]) -> None:
        for category in categories:
            try:
                target = page.get_by_label(category, exact=False)
                if await target.count():
                    await target.first.check(force=True)
                    self.log(f"[eporner] Categoría: {category}")
                    continue

                xpath_selector = (
                    f"//label[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
                    f"'abcdefghijklmnopqrstuvwxyz'), '{category.lower()}')]//input[@type='checkbox'] "
                    f"| //*[contains(text(), '{category}')]/preceding-sibling::input[@type='checkbox'] "
                    f"| //*[contains(text(), '{category}')]/following-sibling::input[@type='checkbox']"
                )
                target = page.locator(f"xpath={xpath_selector}")
                if await target.count():
                    await target.first.check(force=True)
                    self.log(f"[eporner] Categoría: {category}")
                else:
                    self.log(f"[eporner] [!] Categoría no encontrada: {category}")
            except Exception as exc:
                self.log(f"[eporner] [!] Error marcando {category}: {exc}")

    async def _mark_homemade(self, page) -> None:
        try:
            homemade = page.locator(
                "input[type='radio'][value*='homemade' i], input[type='radio'][id*='homemade' i]"
            )
            if not await homemade.count():
                homemade = page.locator(
                    "xpath=//input[@type='radio'][following-sibling::node()[contains(., 'Homemade')] "
                    "or preceding-sibling::node()[contains(., 'Homemade')] "
                    "or parent::label[contains(., 'Homemade')]]"
                )
            if not await homemade.count():
                label = page.get_by_text("Homemade", exact=False)
                if await label.count():
                    block = label.first.locator("xpath=ancestor::label | ancestor::div").first
                    homemade = block.locator("input[type='radio']")

            if await homemade.count():
                await homemade.first.check(force=True)
                self.log("[eporner] Tipo: Homemade")
            else:
                self.log("[eporner] [!] No se encontró la opción Homemade")
        except Exception as exc:
            self.log(f"[eporner] [!] Error marcando Homemade: {exc}")

    async def _accept_terms(self, page) -> None:
        try:
            check = page.get_by_label("I confirm everyone in this video was 18", exact=False)
            if not await check.count():
                self.log("[eporner] [!] No se encontró la casilla +18 por su texto; se usa la última casilla")
                check = page.locator("input[type='checkbox']").last
            if await check.count() and not await check.first.is_checked():
                await check.first.check(force=True)
                self.log("[eporner] Términos +18 aceptados")
        except Exception as exc:
            self.log(f"[eporner] [!] Error marcando +18: {exc}")

    async def _wait_for_upload(self, page, timeout: float) -> None:
        self.log(f"[eporner] Esperando a que termine la subida (máx. {int(timeout)} s)")
        deadline = time.monotonic() + timeout
        last_progress = ""
        last_hook = 0.0

        while time.monotonic() < deadline:
            self.check_cancel()
            await page.wait_for_timeout(1000)

            try:
                body = (await page.locator("body").inner_text()).lower()
                if "files uploaded" in body or "your file is uploaded" in body:
                    self.log("[eporner] Subida completada")
                    return
            except Exception:
                pass

            progress = page.locator("progress")
            if await progress.count():
                try:
                    if await progress.first.is_visible():
                        value = await progress.first.get_attribute("value")
                        maximum = await progress.first.get_attribute("max")
                        if value and maximum and float(maximum) > 0:
                            marker = f"{value}/{maximum}"
                            if marker != last_progress:
                                last_progress = marker
                                self.log(f"[eporner] Progreso: {marker}")
                                self.report(
                                    float(value) / float(maximum) * 100, "Subiendo archivo"
                                )
                            if float(value) >= float(maximum):
                                return
                            continue
                except Exception:
                    pass

            try:
                percent = page.locator("text='100%'")
                if await percent.count() and await percent.first.is_visible():
                    self.log("[eporner] Detectado 100%")
                    return
            except Exception:
                pass

            try:
                hooked = float(await page.evaluate("() => Number(window.__suProgress) || 0"))
            except Exception:
                hooked = 0.0
            if hooked > last_hook:
                previous = last_hook
                last_hook = hooked
                if previous == 0 or int(hooked) // 10 > int(previous) // 10:
                    self.log(f"[eporner] Progreso: {int(hooked)}%")
                if hooked >= 100:
                    # Los bytes ya salieron: falta que Eporner procese el vídeo.
                    self.report(99, "Procesando en el servidor")
                else:
                    self.report(hooked, "Subiendo archivo")

        raise TimeoutError(f"La subida a Eporner superó {int(timeout)} s")

    async def _publish(self, page) -> None:
        self.log("[eporner] Publicando")
        button = page.locator("button:has-text('Publish video'), input[value*='Publish video']")
        if not await button.count():
            button = page.locator(
                "xpath=//button[contains(translate(text(), 'PUBLISH', 'publish'), 'publish video')]"
            )
        if await button.count():
            await button.last.scroll_into_view_if_needed()
            await button.last.click(force=True)
            await page.wait_for_timeout(500)
            return

        self.log("[eporner] [!] Botón de publicar no encontrado; se envía el formulario por JS")
        await page.evaluate(
            """
            () => {
                const forms = document.querySelectorAll('form');
                for (const f of forms) {
                    if (f.querySelector('input[type="file"]') || f.querySelector('input[placeholder*="title"]')) {
                        if (typeof f.requestSubmit === 'function') {
                            f.requestSubmit();
                        } else {
                            f.submit();
                        }
                        break;
                    }
                }
            }
            """
        )

    async def _wait_for_result(self, page) -> bool:
        self.log("[eporner] Esperando confirmación")
        for _ in range(120):
            self.check_cancel()
            await page.wait_for_timeout(1000)

            try:
                text = (await page.locator("body").inner_text()).lower()
            except Exception:
                continue

            for phrase in RECHAZOS:
                if phrase in text:
                    self._rejection = phrase
                    self.log(f"[eporner] [!] El vídeo fue rechazado ('{phrase}')")
                    return False

            try:
                another = page.get_by_text("Upload another video", exact=False)
                if await another.count() and await another.first.is_visible():
                    self.log("[eporner] Subida confirmada ('Upload another video')")
                    return True
            except Exception:
                pass

            for phrase in (
                "finalizing your uploaded file",
                "video processing",
                "successfully uploaded",
                "upload successful",
            ):
                if phrase in text:
                    self.log(f"[eporner] Subida confirmada ('{phrase}')")
                    return True

            try:
                photos = page.get_by_text("UPLOAD PHOTOS", exact=False)
                if await photos.count() and await photos.first.is_visible():
                    self.log("[eporner] Subida finalizada")
                    return True
            except Exception:
                pass

        return False
