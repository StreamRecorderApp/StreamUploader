"""Control en vivo del motor: pausa, cancelación y progreso de la subida actual.

El trabajador consulta este objeto antes de cada vídeo y lo actualiza mientras
sube, y la API lo lee para pintar la barra de progreso y permitir cancelar.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any


class EngineControl:
    def __init__(self) -> None:
        self._resume = asyncio.Event()
        self._resume.set()
        self.paused = False
        self.pause_reason = ""
        self.cancel_requested = False
        self.current: dict[str, Any] | None = None
        self._last_time = 0.0
        self._last_percent = 0.0
        self._rate = 0.0  # fracción del archivo por segundo

    # ------------------------------------------------------------ pausa

    async def wait_ready(self) -> None:
        await self._resume.wait()

    def pause(self, reason: str) -> None:
        self.paused = True
        self.pause_reason = reason
        self._resume.clear()

    def resume(self) -> None:
        self.paused = False
        self.pause_reason = ""
        self._resume.set()

    @property
    def ready(self) -> bool:
        return not self.paused

    # ------------------------------------------------------------ cancelar

    def request_cancel(self) -> bool:
        """Cancela solo si hay una subida en marcha; si no, no hace nada."""
        if self.current is None:
            return False
        self.cancel_requested = True
        return True

    def clear_cancel(self) -> None:
        self.cancel_requested = False

    def cancelled(self) -> bool:
        return self.cancel_requested

    # ------------------------------------------------------------ progreso

    def start(self, **info: Any) -> None:
        self.current = {
            **info,
            "percent": 0.0,
            "stage": "Preparando",
            "speed": 0.0,
            "eta": None,
            "started_at": time.time(),
        }
        self._last_time = time.monotonic()
        self._last_percent = 0.0
        self._rate = 0.0

    def progress(self, percent: float | None = None, stage: str | None = None) -> None:
        if self.current is None:
            return
        if stage:
            self.current["stage"] = stage
        if percent is None:
            return
        value = max(0.0, min(100.0, float(percent)))
        self.current["percent"] = value

        now = time.monotonic()
        elapsed = now - self._last_time
        if elapsed < 1.0:
            return
        delta = (value - self._last_percent) / 100.0
        if delta > 0:
            rate = delta / elapsed
            # Media suavizada para que la velocidad y la ETA no bailen.
            self._rate = rate if self._rate == 0 else 0.6 * self._rate + 0.4 * rate
            size = float(self.current.get("size_bytes") or 0)
            if size > 0:
                speed = size * self._rate
                self.current["speed"] = speed
                self.current["eta"] = (100.0 - value) / 100.0 * size / speed
        self._last_time = now
        self._last_percent = value

    def finish(self) -> None:
        self.current = None
        self._rate = 0.0

    # ------------------------------------------------------------ estado

    def snapshot(self) -> dict[str, Any]:
        current = None
        if self.current is not None:
            current = dict(self.current)
            current["percent"] = round(float(current.get("percent") or 0), 1)
            current["speed"] = round(float(current.get("speed") or 0), 1)
            if current.get("eta") is not None:
                current["eta"] = round(float(current["eta"]), 1)
        return {
            "paused": self.paused,
            "pause_reason": self.pause_reason,
            "cancel_requested": self.cancel_requested,
            "current": current,
        }
