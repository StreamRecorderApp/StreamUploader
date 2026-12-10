from pathlib import Path

from core.naming import obfuscate, obfuscate_relative_dir, strip_session_time, upload_name

ALIASES = {
    "JeanGreyBianca": "jg_bianca",
    "bunny marthy": "bunny_m",
    "lucymagical": "lucy_m",
    "lucymagical1": "lucy_m1",
}


def test_strip_session_time():
    base, extension = strip_session_time("Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.mp4")
    assert base == "Example_Model-Chaturbate-2026-12-07"
    assert extension == ".mp4"


def test_strip_session_time_without_timestamp():
    assert strip_session_time("hola.mp4") == ("hola", ".mp4")


def test_obfuscate_ignores_case():
    assert obfuscate("JEANGREYBIANCA", ALIASES) == "jg_bianca"


def test_obfuscate_flexible_separators():
    assert obfuscate("bunny_marthy", ALIASES) == "bunny_m"
    assert obfuscate("bunny-marthy", ALIASES) == "bunny_m"
    assert obfuscate("bunny  marthy", ALIASES) == "bunny_m"


def test_obfuscate_longest_first():
    assert obfuscate("lucymagical1", ALIASES) == "lucy_m1"


def test_obfuscate_without_aliases():
    assert obfuscate("modelo", None) == "modelo"


def test_upload_name_prefixes_folder(tmp_path):
    path = tmp_path / "Carpeta" / "otra-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    assert upload_name(path, tmp_path) == "Carpeta - otra-Chaturbate-2026-12-07.mp4"


def test_upload_name_does_not_repeat_folder(tmp_path):
    path = tmp_path / "ModeloX" / "ModeloX-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    assert upload_name(path, tmp_path) == "ModeloX-Chaturbate-2026-12-07.mp4"


def test_upload_name_at_root(tmp_path):
    path = tmp_path / "ModeloX-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    assert upload_name(path, tmp_path) == "ModeloX-Chaturbate-2026-12-07.mp4"


def test_upload_name_applies_alias(tmp_path):
    path = tmp_path / "JeanGreyBianca-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    assert upload_name(path, tmp_path, aliases=ALIASES) == "jg_bianca-Chaturbate-2026-12-07.mp4"


def test_obfuscate_relative_dir(tmp_path):
    folder = tmp_path / "JeanGreyBianca"
    assert obfuscate_relative_dir(folder, tmp_path, ALIASES) == Path("jg_bianca")
