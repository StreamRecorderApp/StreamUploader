import asyncio
from datetime import datetime, timezone

from core.config_manager import ConfigManager
from core.control import EngineControl
from core.fingerprint import content_hash
from core.metadata import Recording
from core.queue import UploadQueue
from core.uploaders.base import AUTH, UploadCancelled, UploadResult
from core.watcher import Watcher
from core.worker import UploadWorker, settle_file


def make_recording(path):
    return Recording(
        path=path,
        model="modelo",
        platform="chaturbate",
        recorded_at=datetime(2026, 12, 7, 21, 14, 8, tzinfo=timezone.utc),
    )


def make_config(tmp_path):
    watch = tmp_path / "watch"
    watch.mkdir()
    config = ConfigManager(tmp_path / "data").load()
    config.update(
        {
            "paths": {
                "watch_dir": str(watch),
                "uploaded_dir": str(tmp_path / "uploaded"),
                "failed_dir": str(tmp_path / "failed"),
            },
            "settings": {"dry_run": True, "poll_seconds": 0.1, "stable_seconds": 0},
        }
    )
    return config, watch


def test_watcher_skips_a_duplicate_already_uploaded(tmp_path):
    config, watch = make_config(tmp_path)
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")

    original = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    original.write_bytes(b"same-content")
    queue.add(make_recording(original), ["eporner"], content_hash=content_hash(original))
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], "https://example.com/1")

    copy = watch / "modelo-Chaturbate-2026-12-08T10_00_00+01_00.mp4"
    copy.write_bytes(b"same-content")

    watcher = Watcher(config, queue, ["eporner"])
    watcher.scan_once()
    assert watcher.scan_once() == 1

    video = queue.videos(search="2026-12-08")["videos"][0]
    assert video["state"] == "skipped"
    assert "Duplicado" in video["targets"][0]["last_error"]


def test_watcher_archives_a_duplicate_when_not_in_dry_run(tmp_path):
    config, watch = make_config(tmp_path)
    config.update({"settings": {"dry_run": False, "poll_seconds": 0.1, "stable_seconds": 0}})
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")

    original = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    original.write_bytes(b"same-content")
    queue.add(make_recording(original), ["eporner"], content_hash=content_hash(original))
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], "https://example.com/1")

    copy = watch / "otra-Stripchat-2026-12-08T10_00_00+01_00.mp4"
    copy.write_bytes(b"same-content")

    watcher = Watcher(
        config, queue, ["eporner"], on_closed=lambda path: settle_file(config, queue, path)
    )
    watcher.scan_once()
    watcher.scan_once()

    archived = tmp_path / "uploaded" / copy.name
    assert not copy.exists()
    assert archived.exists()
    video = queue.videos(search="2026-12-08")["videos"][0]
    assert video["path"] == str(archived)


def test_worker_skips_duplicate_content(tmp_path):
    config, watch = make_config(tmp_path)
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")

    original = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    original.write_bytes(b"same-content")
    queue.add(make_recording(original), ["eporner"], content_hash=content_hash(original))
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], "https://example.com/1")

    copy = watch / "otra-Stripchat-2026-12-08T10_00_00+01_00.mp4"
    copy.write_bytes(b"same-content")
    queue.add(make_recording(copy), ["eporner"])

    async def scenario():
        stop = asyncio.Event()
        control = EngineControl()
        worker = UploadWorker(config, queue, None, stop, control=control)
        task = asyncio.create_task(worker.run())
        for _ in range(200):
            if queue.stats()["skipped"]:
                break
            await asyncio.sleep(0.05)
        stop.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert queue.stats()["skipped"] == 1
    assert queue.stats()["done"] == 1


def test_cancel_only_applies_to_an_upload_in_progress():
    control = EngineControl()
    assert control.request_cancel() is False
    control.start(path="a.mp4", path_full="C:/a.mp4", target="eporner", label="Eporner",
                  title="t", model="m", size_bytes=1)
    assert control.request_cancel() is True
    assert control.snapshot()["cancel_requested"] is True


def test_worker_pauses_the_queue_when_the_session_expires(tmp_path, monkeypatch):
    config, watch = make_config(tmp_path)
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")
    video = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    video.write_bytes(b"x" * 10)
    queue.add(make_recording(video), ["eporner"])

    class ExpiredSession:
        label = "Eporner"

        async def upload(self, *args, **kwargs):
            return UploadResult(ok=False, error="La sesión ha caducado", kind=AUTH)

    monkeypatch.setattr("core.worker.build_uploader", lambda *a, **k: ExpiredSession())

    async def scenario():
        stop = asyncio.Event()
        control = EngineControl()
        worker = UploadWorker(config, queue, None, stop, control=control)
        task = asyncio.create_task(worker.run())
        for _ in range(200):
            if control.paused:
                break
            await asyncio.sleep(0.05)
        paused, reason = control.paused, control.pause_reason
        stop.set()
        control.resume()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return paused, reason

    paused, reason = asyncio.run(scenario())
    assert paused is True
    assert "caducado" in reason
    assert queue.stats()["pending"] == 1
    assert queue.stats()["error"] == 0
    assert queue.list()[0]["attempts"] == 0


def test_worker_does_not_retry_a_permanent_error(tmp_path, monkeypatch):
    config, watch = make_config(tmp_path)
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")
    video = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    video.write_bytes(b"x" * 10)
    queue.add(make_recording(video), ["eporner"])

    class Rejected:
        label = "Eporner"

        async def upload(self, *args, **kwargs):
            return UploadResult(ok=False, error="Vídeo rechazado", kind="permanent")

    monkeypatch.setattr("core.worker.build_uploader", lambda *a, **k: Rejected())

    async def scenario():
        stop = asyncio.Event()
        worker = UploadWorker(config, queue, None, stop)
        task = asyncio.create_task(worker.run())
        for _ in range(200):
            if queue.stats()["error"]:
                break
            await asyncio.sleep(0.05)
        stop.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert queue.stats()["error"] == 1
    assert queue.stats()["pending"] == 0


def test_cancel_pauses_the_queue_and_keeps_the_video(tmp_path, monkeypatch):
    config, watch = make_config(tmp_path)
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")
    video = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    video.write_bytes(b"x" * 10)
    queue.add(make_recording(video), ["eporner"])

    async def scenario():
        stop = asyncio.Event()
        control = EngineControl()

        class Cancelled:
            label = "Eporner"

            async def upload(self, *args, **kwargs):
                control.request_cancel()
                raise UploadCancelled()

        monkeypatch.setattr("core.worker.build_uploader", lambda *a, **k: Cancelled())
        worker = UploadWorker(config, queue, None, stop, control=control)
        task = asyncio.create_task(worker.run())
        for _ in range(200):
            if control.paused:
                break
            await asyncio.sleep(0.05)
        result = (control.paused, control.cancelled(), control.pause_reason)
        stop.set()
        control.resume()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return result

    paused, cancelled, reason = asyncio.run(scenario())
    assert paused is True
    assert cancelled is False
    assert "cancelada" in reason
    assert queue.stats()["pending"] == 1
    assert queue.stats()["error"] == 0
    assert queue.list()[0]["attempts"] == 0
