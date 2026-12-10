"""API JSON del motor para la app de escritorio (Tauri).

Solo escucha en 127.0.0.1 y exige el token del motor (X-SU-Token) en todas las
rutas salvo /api/ping, igual que StreamRecorder. Así ninguna web abierta en el
navegador puede manejar el programa aunque el puerto sea local.
"""
from __future__ import annotations

from pathlib import Path

from aiohttp import web

from core import auth
from core.uploaders import platform_status

_PUBLIC_PATHS = {"/api/ping"}


def create_app(service, data_dir: Path) -> web.Application:
    token = auth.read_token(data_dir)

    @web.middleware
    async def check_token(request: web.Request, handler):
        if request.path.startswith("/api/") and request.path not in _PUBLIC_PATHS:
            if request.headers.get("X-SU-Token") != token:
                return web.json_response({"error": "token inválido"}, status=401)
        return await handler(request)

    app = web.Application(middlewares=[check_token])
    app["service"] = service

    app.router.add_get("/api/ping", ping)
    app.router.add_get("/api/status", status)
    app.router.add_get("/api/config", get_config)
    app.router.add_post("/api/config", update_config)
    app.router.add_get("/api/platforms", platforms)
    app.router.add_post("/api/browser/open", open_browser)
    app.router.add_get("/api/queue", queue_list)
    app.router.add_post("/api/queue/{upload_id:\\d+}/retry", retry)
    app.router.add_post("/api/queue/{upload_id:\\d+}/skip", skip)
    app.router.add_get("/api/logs", logs)
    app.router.add_post("/api/shutdown", shutdown)
    return app


async def ping(request: web.Request) -> web.Response:
    return web.json_response({"StreamUploader": True})


async def status(request: web.Request) -> web.Response:
    return web.json_response(request.app["service"].status())


async def get_config(request: web.Request) -> web.Response:
    return web.json_response(request.app["service"].config.to_dict())


async def update_config(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "JSON inválido"}, status=400)
    try:
        result = request.app["service"].update_config(data)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    return web.json_response(result)


async def platforms(request: web.Request) -> web.Response:
    service = request.app["service"]
    return web.json_response(platform_status(service.config.platforms))


async def open_browser(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "JSON inválido"}, status=400)
    platform = str(data.get("platform") or "")
    try:
        result = await request.app["service"].open_browser(platform)
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=500)
    return web.json_response(result)


async def queue_list(request: web.Request) -> web.Response:
    service = request.app["service"]
    return web.json_response(service.queue.list(status=request.query.get("status")))


async def retry(request: web.Request) -> web.Response:
    upload_id = int(request.match_info["upload_id"])
    return web.json_response({"ok": request.app["service"].queue.retry(upload_id)})


async def skip(request: web.Request) -> web.Response:
    upload_id = int(request.match_info["upload_id"])
    return web.json_response({"ok": request.app["service"].queue.skip(upload_id)})


async def logs(request: web.Request) -> web.Response:
    try:
        limit = max(1, min(1000, int(request.query.get("n", "200"))))
    except ValueError:
        return web.json_response({"error": "n debe ser un número"}, status=400)
    return web.json_response(request.app["service"].logs.tail(limit))


async def shutdown(request: web.Request) -> web.Response:
    request.app["service"].request_stop()
    return web.json_response({"ok": True})
