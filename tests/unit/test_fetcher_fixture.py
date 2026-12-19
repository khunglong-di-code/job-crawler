"""Offline tests for the fixture fetcher."""

import json
from pathlib import Path

import pytest

from crawler.fetchers.base import Fetcher, FixtureNotFoundError
from crawler.fetchers.fixture import FixtureFetcher
from crawler.models import FetchRequest, RequestKind

# Tracking parameters ignored when matching requests.
DROP = ["click_source"]


# Write fixture files and index.json into tmp_path; return the directory.
def make_fixture_dir(tmp_path: Path) -> Path:
    (tmp_path / "listing.html").write_bytes(b"<html>listing</html>")
    (tmp_path / "page0.json").write_bytes(b'{"page": 0}')
    (tmp_path / "page1.json").write_bytes(b'{"page": 1}')
    index = [
        {"url": "https://itviec.com/it-jobs", "file": "listing.html"},
        {
            "method": "POST",
            "url": "https://api.example.com/search",
            "body": '{"page": 0}',
            "file": "page0.json",
        },
        {
            "method": "POST",
            "url": "https://api.example.com/search",
            "body": '{"page": 1}',
            "file": "page1.json",
            "status": 200,
            "headers": {"Content-Type": "application/json"},
        },
        {"url": "https://itviec.com/gone", "file": "listing.html", "status": 404},
    ]
    (tmp_path / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return tmp_path


# Build a GET request for a URL.
def make_get(url: str) -> FetchRequest:
    return FetchRequest("itviec", url, RequestKind.LISTING)


# Build a POST request with a body for a URL.
def make_post(body: bytes) -> FetchRequest:
    return FetchRequest(
        "vietnamworks",
        "https://api.example.com/search",
        RequestKind.API_PAGE,
        "POST",
        body=body,
    )


# The fixture fetcher satisfies the Fetcher interface.
def test_is_a_fetcher(tmp_path: Path) -> None:
    assert isinstance(FixtureFetcher(make_fixture_dir(tmp_path)), Fetcher)


# A GET request returns the saved bytes, status 200 and the run id.
def test_get_returns_file_bytes(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(make_fixture_dir(tmp_path))

    result = fetcher.fetch(make_get("https://itviec.com/it-jobs"), "run-1")

    assert result.body == b"<html>listing</html>"
    assert result.status_code == 200
    assert result.run_id == "run-1"
    assert result.error is None


# A tracking parameter in the request still matches the clean fixture URL.
def test_tracking_params_are_ignored(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(make_fixture_dir(tmp_path), drop_params=DROP)

    request = make_get("https://itviec.com/it-jobs?click_source=home")

    assert fetcher.fetch(request, "run-1").body == b"<html>listing</html>"


# POST requests to one URL are told apart by their body.
def test_post_body_selects_the_fixture(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(make_fixture_dir(tmp_path))

    first = fetcher.fetch(make_post(b'{"page": 0}'), "run-1")
    second = fetcher.fetch(make_post(b'{"page": 1}'), "run-1")

    assert first.body == b'{"page": 0}'
    assert second.body == b'{"page": 1}'
    assert second.headers == {"Content-Type": "application/json"}


# A fixture can record a non-200 status.
def test_custom_status_is_returned(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(make_fixture_dir(tmp_path))

    result = fetcher.fetch(make_get("https://itviec.com/gone"), "run-1")

    assert result.status_code == 404


# A request without a fixture raises instead of returning an empty page.
def test_missing_fixture_raises(tmp_path: Path) -> None:
    fetcher = FixtureFetcher(make_fixture_dir(tmp_path))

    with pytest.raises(FixtureNotFoundError):
        fetcher.fetch(make_get("https://itviec.com/unknown"), "run-1")


# A directory without index.json is an error.
def test_missing_index_raises(tmp_path: Path) -> None:
    with pytest.raises(FixtureNotFoundError):
        FixtureFetcher(tmp_path)


# Two index entries for the same request are ambiguous and rejected.
def test_duplicate_entries_are_rejected(tmp_path: Path) -> None:
    (tmp_path / "a.html").write_bytes(b"a")
    entry = {"url": "https://itviec.com/x", "file": "a.html"}
    (tmp_path / "index.json").write_text(json.dumps([entry, entry]), "utf-8")

    with pytest.raises(ValueError, match="duplicate"):
        FixtureFetcher(tmp_path)


# A file path that escapes the fixture directory is refused.
def test_path_traversal_is_refused(tmp_path: Path) -> None:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (tmp_path / "secret.txt").write_bytes(b"secret")
    entry = {"url": "https://itviec.com/x", "file": "../secret.txt"}
    (fixtures / "index.json").write_text(json.dumps([entry]), "utf-8")

    fetcher = FixtureFetcher(fixtures)

    with pytest.raises(FixtureNotFoundError):
        fetcher.fetch(make_get("https://itviec.com/x"), "run-1")
