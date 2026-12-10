"""Búfer circular del registro para enseñarlo en la GUI.

El motor escribe en la consola (o en logs/engine.log si va empaquetado) y, a la
vez, guarda las últimas líneas aquí para que la ventana las pida por la API.
"""
from __future__ import annotations

import collections
import sys
import threading


class LogBuffer:
    def __init__(self, maxlen: int = 1000):
        self._lines: collections.deque[str] = collections.deque(maxlen=maxlen)
        self._pending = ""
        self._lock = threading.Lock()

    def add(self, text: str) -> None:
        with self._lock:
            data = self._pending + text
            *complete, self._pending = data.split("\n")
            for line in complete:
                if line.strip():
                    self._lines.append(line.rstrip())

    def tail(self, n: int = 200) -> list[str]:
        with self._lock:
            return list(self._lines)[-max(1, n):]

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
            self._pending = ""


class _Tee:
    """Escribe a la vez en la salida original y en el búfer."""

    def __init__(self, stream, buffer: LogBuffer):
        self._stream = stream
        self._buffer = buffer

    def write(self, data: str) -> int:
        self._buffer.add(data)
        return self._stream.write(data)

    def flush(self) -> None:
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install(buffer: LogBuffer) -> None:
    """Duplica stdout/stderr hacia el búfer (llamar una sola vez al arrancar)."""
    sys.stdout = _Tee(sys.stdout, buffer)
    sys.stderr = _Tee(sys.stderr, buffer)
