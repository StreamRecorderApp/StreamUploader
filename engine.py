"""Motor de StreamUploader sin ventana (lo arranca la app de escritorio Tauri).

Uso:  StreamUploaderEngine.exe --data-dir <carpeta con config.yaml> [--port 8091]
"""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
import traceback
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Motor de StreamUploader")
    parser.add_argument("--data-dir", required=True, help="Carpeta con config.yaml y la cola")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Dirección donde escucha la API (0.0.0.0 para toda la red)",
    )
    return parser.parse_args()


async def serve(args: argparse.Namespace) -> None:
    from aiohttp import web

    from api import create_app
    from core.log_buffer import LogBuffer, install
    from core.service import UpdaterService

    logs = LogBuffer()
    install(logs)

    data_dir = Path(args.data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chdir(data_dir)

    service = UpdaterService(data_dir, logs)
    runner = web.AppRunner(create_app(service, data_dir))
    await runner.setup()
    await web.TCPSite(runner, args.host, args.port).start()

    print(f"=== Motor StreamUploader · datos: {data_dir} · http://{args.host}:{args.port} ===")
    print(
        f"    Origen: {service.config.paths['watch_dir']} · "
        f"modo prueba: {service.config.settings.get('dry_run')}"
    )

    service.start()
    try:
        await service.wait()
    finally:
        print("=== Cerrando motor ===")
        await service.stop()
        await runner.cleanup()


def _utf8_output() -> None:
    """En Windows la consola o la tubería pueden no ser UTF-8 y los logs llevan acentos y flechas."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def run() -> int:
    _utf8_output()
    args = parse_args()
    data_dir = Path(args.data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    logs = data_dir / "logs"
    logs.mkdir(exist_ok=True)

    # Sin consola (empaquetado): todo al log.
    if sys.stdout is None or sys.stderr is None or getattr(sys, "frozen", False):
        log = open(logs / "engine.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = log
        sys.stderr = log

    async def runner() -> None:
        task = asyncio.create_task(serve(args))
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, task.cancel)
            except NotImplementedError:
                break  # Windows no soporta add_signal_handler
        try:
            await task
        except asyncio.CancelledError:
            pass

    try:
        asyncio.run(runner())
    except KeyboardInterrupt:
        pass
    except BaseException:
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
