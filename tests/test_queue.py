from datetime import datetime, timezone
from pathlib import Path

import pytest

from core.metadata import Recording
from core.queue import UploadQueue


@pytest.fixture
def queue(tmp_path):
    return UploadQueue(tmp_path / "uploads.sqlite3")


@pytest.fixture
def recording(tmp_path):
    return Recording(
        path=tmp_path / "modelo-Chaturbate-2026-12-07T21_14_08+01_00.mp4",
        model="modelo",
        platform="chaturbate",
        recorded_at=datetime(2026, 12, 7, 21, 14, 8, tzinfo=timezone.utc),
    )


def other_recording(tmp_path):
    return Recording(
        path=tmp_path / "otra-Stripchat-2026-12-08T10_00_00+01_00.mp4",
        model="otra",
        platform="stripchat",
        recorded_at=datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc),
    )


def test_add_dedupes(queue, recording):
    assert queue.add(recording, ["eporner", "xvideos"]) == 2
    assert queue.add(recording, ["eporner"]) == 0
    assert queue.stats()["pending"] == 2


def test_claim_video_groups_all_targets(queue, recording):
    queue.add(recording, ["eporner", "xvideos"])
    jobs = queue.claim_next_video()
    assert jobs is not None
    assert [job["target"] for job in jobs] == ["eporner", "xvideos"]
    assert all(job["status"] == "uploading" for job in jobs)
    assert queue.claim_next_video() is None


def test_claim_video_is_fifo(queue, recording, tmp_path):
    queue.add(recording, ["eporner"])
    queue.add(other_recording(tmp_path), ["eporner"])

    first = queue.claim_next_video()
    assert Path(first[0]["path"]) == recording.path

    second = queue.claim_next_video()
    assert Path(second[0]["path"]) == other_recording(tmp_path).path


def test_claim_and_finish(queue, recording):
    queue.add(recording, ["eporner"])
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], "https://example.com/v/1")
    assert queue.stats()["done"] == 1


def test_error_retries_then_fails(queue, recording):
    queue.add(recording, ["eporner"])
    jobs = queue.claim_next_video()
    queue.mark_error(jobs[0]["id"], "boom", retry=True)
    assert queue.stats()["pending"] == 1

    jobs = queue.claim_next_video()
    queue.mark_error(jobs[0]["id"], "boom", retry=False)
    assert queue.stats()["error"] == 1
    assert queue.retry(jobs[0]["id"]) is True
    assert queue.stats()["pending"] == 1


def test_closed_state(queue, recording):
    queue.add(recording, ["eporner", "xvideos"])
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], None)
    assert queue.closed_state(recording.path) is None  # queda otra abierta

    queue.mark_done(jobs[1]["id"], None)
    assert queue.closed_state(recording.path) == "done"


def test_closed_state_with_error(queue, recording):
    queue.add(recording, ["eporner"])
    jobs = queue.claim_next_video()
    queue.mark_error(jobs[0]["id"], "boom", retry=False)
    assert queue.closed_state(recording.path) == "error"


def test_reset_stale(queue, recording):
    queue.add(recording, ["eporner"])
    queue.claim_next_video()
    assert queue.reset_stale() == 1
    assert queue.stats()["pending"] == 1


def test_requeue_simulated(queue, recording):
    queue.add(recording, ["eporner", "xvideos"])
    jobs = queue.claim_next_video()
    queue.mark_done(jobs[0]["id"], f"file:///{recording.path.as_posix()}")
    queue.mark_done(jobs[1]["id"], "https://example.com/v/1")

    assert queue.requeue_simulated() == 1
    assert queue.stats()["pending"] == 1
    assert queue.stats()["done"] == 1

def test_clear_history_keeps_hashes_and_pending_rows(queue, recording, tmp_path):
    queue.add(recording, ["eporner"], content_hash="abc123")
    job = queue.claim_next_video()[0]
    queue.mark_done(job["id"], "https://example.com/1")
    queue.add(other_recording(tmp_path), ["eporner"])

    assert queue.clear_history() == 1
    assert queue.stats()["done"] == 0
    assert queue.stats()["pending"] == 1
    # La huella sobrevive para no volver a subir el mismo contenido.
    assert queue.find_uploaded_by_hash("abc123", tmp_path / "otro.mp4") == str(recording.path)
