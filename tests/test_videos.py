import sqlite3
from datetime import datetime, timezone

from core.fingerprint import content_hash
from core.metadata import Recording
from core.queue import UploadQueue


def recording(tmp_path, name="modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4"):
    return Recording(
        path=tmp_path / name,
        model="modelo",
        platform="chaturbate",
        recorded_at=datetime(2026, 12, 7, 21, 14, 8, tzinfo=timezone.utc),
    )


def test_old_database_is_migrated_in_place(tmp_path):
    db = tmp_path / "uploads.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL, target TEXT NOT NULL, model TEXT NOT NULL,
            platform TEXT NOT NULL, recorded_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT, url TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE (path, target)
        );
        INSERT INTO uploads (path, target, model, platform, recorded_at, status, created_at, updated_at)
        VALUES ('C:/viejos/a.mp4', 'eporner', 'modelo', 'chaturbate', '2026-12-01T10:00:00+00:00', 'pending', 'x', 'x');
        """
    )
    connection.commit()
    connection.close()

    queue = UploadQueue(db)
    row = queue.list()[0]
    assert row["path"] == "C:/viejos/a.mp4"
    assert row["size_bytes"] == 0
    assert row["content_hash"] is None
    assert row["done_at"] is None


def test_repath_keeps_a_video_retryable(tmp_path):
    queue = UploadQueue(tmp_path / "uploads.sqlite3")
    item = recording(tmp_path)
    queue.add(item, ["eporner"])
    jobs = queue.claim_next_video()
    queue.mark_error(jobs[0]["id"], "boom", retry=False)

    moved = tmp_path / "failed" / item.path.name
    assert queue.repath(item.path, moved) == 1

    assert queue.retry_path(moved) == 1
    jobs = queue.claim_next_video()
    assert jobs is not None
    assert jobs[0]["path"] == str(moved)


def test_videos_group_targets_and_filter(tmp_path):
    queue = UploadQueue(tmp_path / "uploads.sqlite3")
    first = recording(tmp_path)
    second = recording(tmp_path, "otra-Stripchat-2026-12-08T10_00_00+01_00.mp4")
    queue.add(first, ["eporner", "xvideos"], size_bytes=100)
    queue.add(second, ["eporner"], size_bytes=200)

    jobs = queue.claim_next_video()  # el primero, con sus dos plataformas
    queue.mark_done(jobs[0]["id"], "https://example.com/1")
    queue.mark_error(jobs[1]["id"], "boom", retry=False)

    page = queue.videos()
    assert page["total"] == 2
    assert len(page["videos"]) == 2
    by_path = {video["path"]: video for video in page["videos"]}
    video = by_path[str(first.path)]
    assert video["state"] == "error"
    assert video["counts"] == {"total": 2, "done": 1, "error": 1, "pending": 0, "uploading": 0, "skipped": 0}
    assert [target["target"] for target in video["targets"]] == ["eporner", "xvideos"]
    assert video["size_bytes"] == 100

    assert queue.videos(status="error")["total"] == 1
    assert queue.videos(status="active")["total"] == 1
    assert queue.videos(search="otra")["total"] == 1
    assert queue.videos(search="nada")["total"] == 0

    stats = queue.video_stats()
    assert stats["total"] == 2
    assert stats["active"] == 1
    assert stats["error"] == 1


def test_videos_pagination(tmp_path):
    queue = UploadQueue(tmp_path / "uploads.sqlite3")
    for index in range(5):
        queue.add(recording(tmp_path, f"m{index}-Chaturbate-2026-12-07T21_14_0{index}+01_00.mp4"), ["eporner"])

    assert queue.videos(limit=2)["total"] == 5
    assert len(queue.videos(limit=2)["videos"]) == 2
    assert len(queue.videos(limit=2, offset=4)["videos"]) == 1


def test_report_counts_done_and_bytes(tmp_path):
    queue = UploadQueue(tmp_path / "uploads.sqlite3")
    item = recording(tmp_path)
    queue.add(item, ["eporner"], size_bytes=1000)
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], "https://example.com/1")

    report = queue.report(days=30)
    assert report["totals"]["done"] == 1
    assert report["totals"]["bytes"] == 1000
    assert report["totals"]["videos"] == 1
    assert report["platforms"][0]["target"] == "eporner"
    assert report["daily"][0]["done"] == 1
    assert queue.stats()["bytes"] == 1000


def test_retry_finds_a_video_that_had_been_moved(tmp_path):
    from core.config_manager import ConfigManager
    from core.log_buffer import LogBuffer
    from core.service import UpdaterService

    data = tmp_path / "data"
    config = ConfigManager(data).load()
    config.update(
        {
            "paths": {
                "watch_dir": str(tmp_path / "watch"),
                "uploaded_dir": str(tmp_path / "uploaded"),
                "failed_dir": str(tmp_path / "failed"),
            },
            "settings": {"dry_run": False, "stable_seconds": 0},
        }
    )
    service = UpdaterService(data, LogBuffer())
    item = recording(tmp_path)
    service.queue.add(item, ["eporner"])
    job = service.queue.claim_next_video()[0]
    service.queue.mark_error(job["id"], "boom", retry=False)

    moved = tmp_path / "failed" / item.path.name
    moved.parent.mkdir(parents=True)
    moved.write_bytes(b"x")

    assert service.retry_video(str(item.path)) == 1
    page = service.queue.videos()
    assert page["videos"][0]["path"] == str(moved)
    assert service.queue.stats()["pending"] == 1


def test_fingerprint_ignores_renames_and_detects_changes(tmp_path):
    one = tmp_path / "a.mp4"
    two = tmp_path / "b.mp4"
    one.write_bytes(b"x" * 10_000)
    two.write_bytes(b"x" * 10_000)
    assert content_hash(one) == content_hash(two)

    with two.open("r+b") as handle:
        handle.seek(-1, 2)
        handle.write(b"y")
    assert content_hash(one) != content_hash(two)
