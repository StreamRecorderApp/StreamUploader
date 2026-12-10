from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.metadata import Recording, parse_recording


def test_parse_streamrecorder_name():
    rec = parse_recording(Path("Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.mp4"))
    assert isinstance(rec, Recording)
    assert rec.model == "Example_Model"
    assert rec.platform == "chaturbate"
    assert rec.recorded_at == datetime(2026, 12, 7, 21, 14, 8, tzinfo=timezone(timedelta(hours=1)))


def test_parse_keeps_hyphen_in_user():
    rec = parse_recording(Path("my-model-Stripchat-2026-12-07T21_14_08+01_00.mp4"))
    assert rec is not None
    assert rec.model == "my-model"
    assert rec.platform == "stripchat"


def test_parse_without_timezone_uses_local():
    rec = parse_recording(Path("Example_Model-Chaturbate-2026-12-07T21_14_08.mp4"))
    assert rec is not None
    assert rec.recorded_at.tzinfo is not None


def test_parse_rejects_other_files():
    assert parse_recording(Path("hola.mp4")) is None
    assert parse_recording(Path("Modelo-Chaturbate-sin-fecha.mp4")) is None
    assert parse_recording(Path("Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.txt")) is None


def test_format_text():
    rec = parse_recording(Path("Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.mp4"))
    assert rec is not None
    assert rec.format_text("{model} en {platform} · {date}") == "Example_Model en chaturbate · 2026-12-07"
    assert rec.format_text("{upload_name}", {"upload_name": "alias-Chaturbate-2026-12-07"}) == "alias-Chaturbate-2026-12-07"
    assert rec.format_text("{desconocido}") == "{desconocido}"
