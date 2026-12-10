import asyncio
from datetime import datetime, timezone

from core.config_manager import ConfigManager
from core.metadata import Recording
from core.queue import UploadQueue
from core.worker import UploadWorker


def test_worker_uploads_a_video_to_all_targets(tmp_path):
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
            "settings": {"dry_run": True, "poll_seconds": 0.1},
        }
    )
    queue = UploadQueue(tmp_path / "data" / "uploads.sqlite3")
    video = watch / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"
    video.write_bytes(b"x" * 100)
    recording = Recording(
        path=video,
        model="modelo",
        platform="chaturbate",
        recorded_at=datetime(2026, 12, 7, 21, 14, 8, tzinfo=timezone.utc),
    )
    queue.add(recording, ["eporner", "xvideos"])

    async def scenario():
        stop = asyncio.Event()
        worker = UploadWorker(config, queue, None, stop)
        task = asyncio.create_task(worker.run())
        for _ in range(200):
            if queue.stats()["done"] == 2 or queue.stats()["error"]:
                break
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(scenario())

    assert queue.stats()["done"] == 2
    assert video.exists()  # en modo prueba no se mueve
