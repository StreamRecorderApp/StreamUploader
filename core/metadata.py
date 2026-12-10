"""Metadatos que StreamRecorder deja en el nombre de la grabación.

Una grabación se llama ``usuario-Plataforma-2026-12-07T21_14_08+01_00.mp4``
(ver ``format_session_name`` en StreamRecorder). Aquí se parsea ese nombre una
sola vez para que el resto del motor trabaje con campos y no con cadenas.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

SESSION_RE = re.compile(
    r"^(?P<user>.+)-(?P<plat>[A-Za-z]+)-"
    r"(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}_\d{2}_\d{2})"
    r"(?P<tz>[+-]\d{2}_\d{2})?$"
)

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".wmv"}


@dataclass(frozen=True)
class Recording:
    path: Path
    model: str
    platform: str
    recorded_at: datetime

    def format_text(self, template: str, extra: dict[str, str] | None = None) -> str:
        """Rellena una plantilla con los datos de la grabación.

        Marcadores: {model} {platform} {date} {time} {datetime} {filename}
        y los que se pasen en ``extra`` (por ejemplo {upload_name}).
        Si la plantilla tiene una llave desconocida se devuelve tal cual.
        """
        values = {
            "model": self.model,
            "platform": self.platform,
            "date": self.recorded_at.strftime("%Y-%m-%d"),
            "time": self.recorded_at.strftime("%H:%M"),
            "datetime": self.recorded_at.strftime("%Y-%m-%d %H:%M"),
            "filename": self.path.stem,
        }
        if extra:
            values.update(extra)
        try:
            return template.format(**values).strip()
        except (KeyError, IndexError, ValueError):
            return template


def _timezone(offset: str | None) -> timezone | None:
    """'+01_00' -> timezone(+1h)."""
    if not offset:
        return None
    sign = -1 if offset[0] == "-" else 1
    hours, minutes = int(offset[1:3]), int(offset[4:6])
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def parse_recording(path: Path) -> Recording | None:
    """Devuelve la grabación descrita por el nombre, o None si no encaja."""
    path = Path(path)
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return None
    match = SESSION_RE.match(path.stem)
    if not match:
        return None
    try:
        moment = datetime.strptime(match.group("ts"), "%Y-%m-%dT%H_%M_%S")
    except ValueError:
        return None
    tz = _timezone(match.group("tz"))
    # Sin desfase en el nombre se asume la hora local de este equipo.
    moment = moment.replace(tzinfo=tz) if tz else moment.astimezone()
    return Recording(
        path=path,
        model=match.group("user").lstrip("_"),
        platform=match.group("plat").lower(),
        recorded_at=moment,
    )
