"""Offline acceptance checks for stored run manifests."""

from pathlib import Path

import pytest

from crawler.core.verdict import verdict, verify_manifest
from crawler.storage.local import LocalStorage


# Build an isolated manifest using the engine's nested error count.
@pytest.fixture
def sample() -> dict:
    return {
        "status": "INCOMPLETE",
        "stop_reason": "MAX_PAGES",
        "counts": {"errors": 0},
        "frontier": {"done": 2},
        "raw_keys": ["raw/a.html"],
        "extracted_keys": ["extracted/a.json"],
    }


# Clean bounded samples can pass without establishing full coverage.
@pytest.mark.parametrize(
    ("status", "reason", "errors", "ok"),
    [
        ("COMPLETE", "NO_NEXT", 0, True),
        ("COMPLETE", "LAST_PAGE", 0, True),
        ("COMPLETE", "CAUGHT_UP", 0, True),
        ("INCOMPLETE", "CAUGHT_UP", 1, False),
        ("COMPLETE", "EMPTY_PAGE", 0, True),
        ("COMPLETE", "NO_NEW_JOBS", 0, False),
        ("INCOMPLETE", "NO_NEW_JOBS", 0, True),
        ("INCOMPLETE", "NO_NEW_JOBS", 1, False),
        ("INCOMPLETE", "MAX_PAGES", 0, True),
        ("INCOMPLETE", "MAX_PAGES", 1, False),
        ("INCOMPLETE", "BLOCKED", 0, False),
        ("INCOMPLETE", "AUTH_REQUIRED", 0, False),
        ("INCOMPLETE", "MAX_REQUESTS", 0, False),
        ("INCOMPLETE", "MAX_RUNTIME", 0, False),
        ("COMPLETE", "ERROR", 0, False),
        ("COMPLETE", "BLOCKED", 0, False),
        ("COMPLETE", "NO_NEXT", 1, False),
        ("FAILED", "ERROR", 0, False),
        ("FAILED", "MAX_PAGES", 0, False),
    ],
)
def test_manifest_status(
    sample: dict, status: str, reason: str, errors: int, ok: bool
) -> None:
    sample.update(status=status, stop_reason=reason, counts={"errors": errors})
    result = verdict(sample)
    assert result.ok is ok
    assert result.reason


# An absent inventory or error counter is never treated as empty.
@pytest.mark.parametrize("field", ["counts", "extracted_keys", "raw_keys"])
def test_missing_manifest_fields(sample: dict, field: str) -> None:
    del sample[field]
    assert not verdict(sample).ok


# Dedup can leave a run with no new detail objects.
def test_empty_extracted_inventory(tmp_path: Path, sample: dict) -> None:
    storage = LocalStorage(tmp_path)
    storage.put("raw/a.html", b"listing")
    sample["extracted_keys"] = []
    assert verify_manifest(sample, storage).ok


# Every listed raw and extracted key must be present.
@pytest.mark.parametrize("missing", ["raw/a.html", "extracted/a.json"])
@pytest.mark.parametrize("reason", ["MAX_PAGES", "NO_NEW_JOBS"])
def test_missing_object(
    tmp_path: Path, sample: dict, missing: str, reason: str
) -> None:
    sample["stop_reason"] = reason
    storage = LocalStorage(tmp_path)
    for key in ("raw/a.html", "extracted/a.json"):
        if key != missing:
            storage.put(key, b"sample")
    result = verify_manifest(sample, storage)
    assert not result.ok
    assert missing in result.reason
    storage.put(missing, b"restored")
    assert verify_manifest(sample, storage).ok


# A deferred transport error may leave the persisted count at zero.
@pytest.mark.parametrize("state", ["pending", "in_progress"])
@pytest.mark.parametrize(
    ("status", "reason"), [("COMPLETE", "NO_NEXT"), ("INCOMPLETE", "MAX_PAGES")]
)
def test_unfinished_requests(
    sample: dict, state: str, status: str, reason: str
) -> None:
    sample.update(status=status, stop_reason=reason)
    sample["frontier"][state] = 1
    result = verdict(sample)
    assert not result.ok
    assert state in result.reason
    sample["frontier"][state] = 0
    assert verdict(sample).ok
