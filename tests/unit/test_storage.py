"""Offline tests for the adapter registry and local storage."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from crawler.sources import registry
from crawler.sources.itviec import ItviecAdapter
from crawler.storage.base import StorageKeyError
from crawler.storage.keys import extracted_key, manifest_key, raw_key
from crawler.storage.local import LocalStorage

WHEN = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------


# ITviec is registered by default.
def test_get_itviec_adapter() -> None:
    assert isinstance(registry.get_adapter("itviec"), ItviecAdapter)
    assert "itviec" in registry.available_sources()


# Unknown sources fail with the list of known ones.
def test_unknown_source() -> None:
    with pytest.raises(KeyError, match="known: .*itviec"):
        registry.get_adapter("nope")


# A new source can be registered with one call.
def test_register_new_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_FACTORIES", dict(registry._FACTORIES))

    registry.register("fake", ItviecAdapter)

    assert "fake" in registry.available_sources()


# ---------------------------------------------------------------------------
# LocalStorage
# ---------------------------------------------------------------------------


# Bytes written can be read back, nested folders are created.
def test_put_get_roundtrip(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)

    store.put("raw/itviec/a.html", b"<html>\xc3\xa9</html>")

    assert store.get("raw/itviec/a.html") == b"<html>\xc3\xa9</html>"
    assert store.exists("raw/itviec/a.html")
    assert not store.exists("raw/itviec/b.html")


# Writing the same key replaces the object.
def test_put_overwrites(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)
    store.put("k", b"one")

    store.put("k", b"two")

    assert store.get("k") == b"two"


# A missing key raises KeyError.
def test_get_missing(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        LocalStorage(tmp_path).get("missing")


# No temp files are left after writing.
def test_no_temp_files_left(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)

    store.put("a/b.txt", b"x")

    assert [p.name for p in (tmp_path / "a").iterdir()] == ["b.txt"]


# list returns sorted keys filtered by prefix.
def test_list_prefix(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)
    for key in ("raw/a", "raw/b", "extracted/c"):
        store.put(key, b"x")

    assert store.list("raw/") == ["raw/a", "raw/b"]
    assert store.list() == ["extracted/c", "raw/a", "raw/b"]


# Unsafe keys are rejected and nothing is written outside the root.
@pytest.mark.parametrize(
    "key", ["", "../evil", "a/../../evil", "/abs/path", "a\\b", "a/.."]
)
def test_unsafe_keys(tmp_path: Path, key: str) -> None:
    store = LocalStorage(tmp_path / "root")

    with pytest.raises(StorageKeyError):
        store.put(key, b"x")
    assert not (tmp_path / "evil").exists()


# ---------------------------------------------------------------------------
# keys
# ---------------------------------------------------------------------------


# Key layout follows the landing-zone convention.
def test_key_layout() -> None:
    assert raw_key("itviec", WHEN, "r1", "abc") == (
        "raw/itviec/2026-12-19/r1/abc.html"
    )
    assert extracted_key("itviec", WHEN, "r1", "abc") == (
        "extracted/itviec/2026-12-19/r1/abc.json"
    )
    assert manifest_key("itviec", WHEN, "r1") == (
        "manifests/itviec/2026-12-19/r1.json"
    )


# Generated keys are accepted by LocalStorage.
def test_generated_keys_are_safe(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path)

    store.put(raw_key("itviec", WHEN, "r1", "abc"), b"x")

    assert store.exists(raw_key("itviec", WHEN, "r1", "abc"))
