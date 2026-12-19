"""Offline tests for the run engine, using the ITviec fixtures."""

import itertools
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from crawler.core.engine import Engine
from crawler.fetchers.base import AccessDeniedError, AgentUnavailableError
from crawler.fetchers.fixture import FixtureFetcher
from crawler.models import (
    CrawlBudget,
    Discovery,
    FetchRequest,
    FetchResult,
    RequestKind,
    RunStatus,
    SourceProfile,
    StopReason,
)
from crawler.sources.itviec import DEFAULT_DROP_PARAMS, ItviecAdapter, job_id_from_url
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.local import LocalStorage

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "itviec"
NOW = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)
SEED = "https://itviec.com/it-jobs"


# Fetcher wrapper that records the URLs it was asked for.
class Recorder:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.urls: list[str] = []

    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        self.urls.append(request.url)
        return self.inner.fetch(request, run_id)


# Fetcher that always returns the same canned response.
class Canned:
    def __init__(self, status: int | None, body: bytes = b"", error=None) -> None:
        self.status, self.body, self.error = status, body, error

    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        return FetchResult(
            run_id, request.source, request.url, request.method,
            self.status, {}, self.body, 0.0, NOW, self.error,
        )


# Fetcher that refuses every request like a disabled live policy.
class Denied:
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        raise AccessDeniedError("live access is disabled")


# Real fixture fetcher with the same tracking params as the adapter.
def fixtures() -> Recorder:
    return Recorder(FixtureFetcher(FIXTURES, drop_params=DEFAULT_DROP_PARAMS))


# Build an engine over an in-memory database and a temp storage folder.
def make(tmp_path: Path, fetcher, budget: CrawlBudget | None = None, now=None):
    conn = connect(":memory:")
    init_schema(conn)
    frontier = Frontier(conn, max_attempts=3, drop_params=DEFAULT_DROP_PARAMS)
    storage = LocalStorage(tmp_path / "landing")
    profile = SourceProfile(
        source_id="itviec",
        base_url="https://itviec.com",
        seed_urls=[SEED],
        budget=budget or CrawlBudget(max_pages=2),
    )
    engine = Engine(
        profile, ItviecAdapter(), fetcher, conn, frontier, storage,
        now or (lambda: NOW),
    )
    return engine, conn, frontier, storage


# Read the stored status of a run.
def run_row(conn: sqlite3.Connection, run_id: str) -> sqlite3.Row:
    return conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()


# Repeated job IDs cannot prove that all listings were covered.
@pytest.mark.parametrize("reason", [
    StopReason.NO_NEW_JOBS, StopReason.NO_NEXT, StopReason.EMPTY_PAGE,
    StopReason.LAST_PAGE,
])
def test_listing_stop_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: StopReason
) -> None:
    monkeypatch.setattr(
        ItviecAdapter, "discover",
        lambda self, request, result: Discovery(stop_reason=reason),
    )
    engine, conn, _, storage = make(tmp_path, fixtures())
    try:
        summary = engine.run("listing-stop")
        manifest = json.loads(storage.get(summary.manifest_key))
        expected = (
            RunStatus.INCOMPLETE
            if reason == StopReason.NO_NEW_JOBS else RunStatus.COMPLETE
        )
        assert summary.errors == 0
        assert summary.status == manifest["status"] == expected
        assert summary.stop_reason == manifest["stop_reason"] == reason
    finally:
        conn.close()


# A full offline run stores listings, raw pages and extracted jobs.
def test_full_run_with_fixtures(tmp_path: Path) -> None:
    engine, conn, frontier, storage = make(tmp_path, fixtures())

    summary = engine.run("run-1")

    assert summary.pages_fetched == 2
    assert summary.stop_reason == StopReason.MAX_PAGES
    # Fixtures cover only some of the listed jobs, so errors are expected.
    assert summary.status == RunStatus.INCOMPLETE
    assert summary.errors > 0
    assert len(storage.list("raw/")) >= 2
    assert summary.jobs_extracted >= 1
    assert run_row(conn, "run-1")["status"] == "INCOMPLETE"

    # A known job was extracted with its complete payload.
    documents = [
        json.loads(storage.get(key)) for key in storage.list("extracted/")
    ]
    job = next(doc[0] for doc in documents if doc[0]["source_job_id"] == "1930")
    assert job["payload"]["@type"] == "JobPosting"
    assert job["canonical_url"].endswith("-1930")


# A second run re-crawls listings only; finished details are not fetched again.
def test_second_run_skips_known_details(tmp_path: Path) -> None:
    fetcher = fixtures()
    engine, _, _, _ = make(tmp_path, fetcher)
    engine.run("run-1")
    fetcher.urls.clear()

    engine.run("run-2")

    assert fetcher.urls
    assert all(job_id_from_url(url) is None for url in fetcher.urls)


# A 403 stops the run at once and nothing else is requested.
def test_blocked_stops_run(tmp_path: Path) -> None:
    engine, conn, frontier, _ = make(tmp_path, Canned(403, b"denied"))

    summary = engine.run("run-1")

    assert summary.stop_reason == StopReason.BLOCKED
    assert summary.status == RunStatus.INCOMPLETE
    assert summary.requests == 1
    assert frontier.counts("itviec") == {"dead": 1}


# A login wall also stops the run.
def test_auth_required_stops_run(tmp_path: Path) -> None:
    engine, _, _, _ = make(tmp_path, Canned(401))

    assert engine.run("run-1").stop_reason == StopReason.AUTH_REQUIRED


# A timeout is queued for a later retry and the run is incomplete.
def test_transient_failure_is_retried_later(tmp_path: Path) -> None:
    engine, _, frontier, _ = make(tmp_path, Canned(None, error="timeout"))

    summary = engine.run("run-1")

    assert summary.status == RunStatus.INCOMPLETE
    assert frontier.counts("itviec") == {"pending": 1}


# A page with the wrong structure is dead, but its raw body is kept.
def test_schema_error_keeps_raw(tmp_path: Path) -> None:
    engine, _, frontier, storage = make(tmp_path, Canned(200, b"<html></html>"))

    summary = engine.run("run-1")

    assert summary.errors == 1
    assert frontier.counts("itviec") == {"dead": 1}
    assert len(storage.list("raw/")) == 1


# A disabled live policy marks the run as failed.
def test_access_denied_fails_run(tmp_path: Path) -> None:
    engine, conn, _, _ = make(tmp_path, Denied())

    summary = engine.run("run-1")

    assert summary.status == RunStatus.FAILED
    assert run_row(conn, "run-1")["stop_reason"] == "ERROR"


# The request budget is enforced.
def test_max_requests(tmp_path: Path) -> None:
    budget = CrawlBudget(max_pages=5, max_requests=3)
    engine, _, _, _ = make(tmp_path, fixtures(), budget)

    summary = engine.run("run-1")

    assert summary.requests == 3
    assert summary.stop_reason == StopReason.MAX_REQUESTS


# The runtime budget is enforced with an injected clock.
def test_max_runtime(tmp_path: Path) -> None:
    ticks = itertools.chain([NOW], itertools.repeat(NOW + timedelta(seconds=11)))
    budget = CrawlBudget(max_pages=5, max_runtime_seconds=10)
    engine, _, _, _ = make(tmp_path, fixtures(), budget, lambda: next(ticks))

    summary = engine.run("run-1")

    assert summary.requests == 0
    assert summary.stop_reason == StopReason.MAX_RUNTIME


# Rows left in progress by a crash are picked up again.
def test_recovers_after_crash(tmp_path: Path) -> None:
    engine, _, frontier, _ = make(tmp_path, fixtures())
    frontier.enqueue(FetchRequest("itviec", SEED, RequestKind.LISTING, page_no=1), NOW)
    frontier.claim_next("itviec", NOW)

    summary = engine.run("run-1")

    assert summary.pages_fetched >= 1


# Unexpected exceptions never leave the run marked as running.
def test_unexpected_error_marks_run_failed(tmp_path: Path) -> None:
    class Broken:
        def fetch(self, request, run_id):
            raise RuntimeError("bug")

    engine, conn, _, _ = make(tmp_path, Broken())

    with pytest.raises(RuntimeError):
        engine.run("run-1")

    assert run_row(conn, "run-1")["status"] == "FAILED"


# Simulate a failed exchange before a site response is available.
class Unavailable:
    # Refuse every call to ensure the engine stops after the first one.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        raise AgentUnavailableError("Agent unavailable")


# Publish a failed manifest while preserving the original claim budget.
def test_agent_outage_releases_claim(tmp_path: Path) -> None:
    engine, conn, frontier, storage = make(tmp_path, Unavailable())
    summary = engine.run("outage")

    assert summary.status == RunStatus.FAILED
    assert summary.stop_reason == StopReason.ERROR
    assert run_row(conn, "outage")["status"] == "FAILED"
    assert frontier.counts("itviec").get("in_progress", 0) == 0
    (row,) = frontier.rows("itviec", "pending")
    assert row["attempts"] == 0
    manifest = json.loads(storage.get(summary.manifest_key))
    assert manifest["status"] == "FAILED"
    assert manifest["stop_reason"] == "ERROR"
    assert frontier.claim_next("itviec", NOW)["attempts"] == 1
