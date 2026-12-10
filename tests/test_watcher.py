from core.config_manager import ConfigManager
from core.queue import UploadQueue
from core.watcher import Watcher


def make_env(tmp_path, targets):
    watch = tmp_path / "watch"
    watch.mkdir()
    config = ConfigManager(tmp_path / "data").load()
    config.update(
        {
            "paths": {
                "watch_dir": str(watch),
                "uploaded_dir": str(watch / "uploaded"),
                "failed_dir": str(watch / "failed"),
            },
            "settings": {"stable_seconds": 0},
        }
    )
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")
    return watch, queue, Watcher(config, queue, lambda: targets)


def test_watcher_adds_stable_recording(tmp_path):
    watch, queue, watcher = make_env(tmp_path, ["eporner"])
    video = watch / "Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    video.write_bytes(b"x" * 100)

    assert watcher.scan_once() == 0  # primera pasada: solo apunta el tamaño
    assert watcher.scan_once() == 1  # ya estable: a la cola
    assert watcher.scan_once() == 0  # no se duplica
    assert queue.stats()["pending"] == 1


def test_watcher_ignores_unknown_names(tmp_path):
    watch, _, watcher = make_env(tmp_path, ["eporner"])
    (watch / "hola.mp4").write_bytes(b"x")
    watcher.scan_once()
    assert watcher.scan_once() == 0


def test_watcher_ignores_uploaded_folder(tmp_path):
    watch, _, watcher = make_env(tmp_path, ["eporner"])
    uploaded = watch / "uploaded"
    uploaded.mkdir()
    (uploaded / "Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.mp4").write_bytes(b"x")
    watcher.scan_once()
    assert watcher.scan_once() == 0


def test_watcher_without_targets_does_not_queue(tmp_path):
    watch, queue, watcher = make_env(tmp_path, [])
    (watch / "Example_Model-Chaturbate-2026-12-07T21_14_08+01_00.mp4").write_bytes(b"x")
    watcher.scan_once()
    assert watcher.scan_once() == 0
    assert queue.stats()["pending"] == 0
