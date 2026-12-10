import pytest

from core.uploaders import UPLOADERS, build_uploader, platform_status
from core.uploaders.spankbang import SpankbangUploader
from core.uploaders.xvideos import XvideosUploader


def test_registry_has_all_platforms():
    assert {"eporner", "xvideos", "spankbang"} <= set(UPLOADERS)


def test_selectors_can_be_overridden():
    uploader = XvideosUploader(
        {"user_data_dir": "x", "selectors": {"title": "#mi-title", "publish": ["#b1", "#b2"]}}
    )
    assert uploader.selector("title") == ["#mi-title"]
    assert uploader.selector("publish") == ["#b1", "#b2"]
    assert uploader.selector("file_input") == ["input[type='file']"]


def test_upload_url_can_be_overridden():
    uploader = SpankbangUploader({"upload_url": "https://example.com/upload"})
    assert uploader.upload_page_url() == "https://example.com/upload"


def test_success_texts_can_be_overridden():
    uploader = SpankbangUploader({"success_texts": ["listo"]})
    assert uploader.success_texts() == ["listo"]


def test_platform_status_lists_all_without_profile():
    status = platform_status({})
    assert {item["id"] for item in status} == {"eporner", "xvideos", "spankbang"}
    assert all(item["available"] is False for item in status)


def test_only_eporner_is_ready_for_now():
    status = {item["id"]: item for item in platform_status({})}
    assert status["eporner"]["ready"] is True
    assert status["xvideos"]["ready"] is False
    assert status["spankbang"]["ready"] is False


def test_not_ready_platform_reports_reason():
    uploader = XvideosUploader({"user_data_dir": "x"})
    available, reason = uploader.available()
    assert available is False
    assert "todavía no disponible" in reason.lower()


def test_build_uploader_dry_run():
    uploader = build_uploader("xvideos", {}, dry_run=True)
    assert uploader.id == "dry_run"


def test_build_uploader_unknown_platform():
    with pytest.raises(ValueError):
        build_uploader("no-existe", {}, dry_run=False)
