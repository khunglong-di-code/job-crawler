"""Exercise incremental stopping across runs on the same offline frontier."""

import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from crawler.config import load_source_profile
from crawler.core.engine import Engine
from crawler.core.verdict import verify_manifest
from crawler.fetchers.base import FixtureNotFoundError
from crawler.fetchers.fixture import FixtureFetcher
from crawler.models import FetchRequest, FetchResult, RequestKind, RunStatus, StopReason
from crawler.sources.registry import get_adapter
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.local import LocalStorage

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 19, tzinfo=timezone.utc)


# Keep real listing pages and fill only missing details in memory.
class _Replay(FixtureFetcher):
    # Record every request to detect unexpected page or detail replays.
    def __init__(self, source: str) -> None:
        super().__init__(ROOT / "tests/fixtures" / source)
        self.requests: list[FetchRequest] = []
        self.pages: list[list[int]] = []
        self.missing: set[str] = set()

    # Synthetic listings exercise long histories and mixed pages for ITviec.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        self.requests.append(request)
        if self.pages and request.kind != RequestKind.DETAIL:
            ids = self.pages[request.page_no - 1]
            body = "".join(
                f'<a href="/it-jobs/job-{number}">Job</a>' for number in ids
            ).encode()
            if not ids:
                body = (
                    b'<script type="application/ld+json">'
                    b'{"@type":"ItemList","itemListElement":[]}</script>'
                )
        elif request.url in self.missing:
            raise FixtureNotFoundError("simulated detail error")
        else:
            try:
                return super().fetch(request, run_id)
            except FixtureNotFoundError:
                if request.kind != RequestKind.DETAIL:
                    raise
                body = (
                    b'<script type="application/ld+json">'
                    b'{"@type":"JobPosting","title":"Fixture"}</script>'
                )
        return FetchResult(
            run_id, request.source, request.url, request.method, 200, {}, body, 0, NOW
        )


# A second pass must reach the threshold before the page cap, even on a tie.
@pytest.mark.parametrize(("source", "pages", "threshold", "jobs"), [
    ("itviec", 2, 2, 40),
    ("itviec", 2, 0, 40),
    ("saramin", 1, 1, 15),
    ("joboko", 3, 2, 30),
])
def test_repeated_fixtures(
    tmp_path: Path, source: str, pages: int, threshold: int, jobs: int
) -> None:
    profile = load_source_profile(ROOT / "configs/sources" / f"{source}.yaml")
    profile.budget.max_pages = pages
    profile.budget.stop_after_old_pages = threshold
    adapter = get_adapter(source)
    fetcher = _Replay(source)
    storage = LocalStorage(tmp_path)
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        frontier = Frontier(conn, drop_params=adapter.drop_params)
        engine = Engine(profile, adapter, fetcher, conn, frontier, storage)
        first = engine.run("first")
        assert first.stop_reason == StopReason.MAX_PAGES
        assert first.pages_fetched == pages and first.jobs_extracted == jobs
        assert first.errors == 0
        for run in ("second", "third"):
            fetcher.requests.clear()
            summary = engine.run(run)
            assert summary.pages_fetched == summary.requests == (threshold or pages)
            assert all(r.kind != RequestKind.DETAIL for r in fetcher.requests)
            assert summary.jobs_extracted == summary.errors == 0
            if threshold:
                assert summary.stop_reason == StopReason.CAUGHT_UP
                assert summary.status == RunStatus.COMPLETE
            else:
                assert summary.stop_reason == StopReason.MAX_PAGES
                assert summary.status == RunStatus.INCOMPLETE
            manifest = json.loads(storage.get(summary.manifest_key))
            assert verify_manifest(manifest, storage).ok


# New or dead details break a streak, and errors prevent clean completion.
@pytest.mark.parametrize("case", ["new", "dead", "error"])
def test_mixed_page(tmp_path: Path, case: str) -> None:
    profile = load_source_profile(ROOT / "configs/sources/itviec.yaml")
    profile.budget.max_pages = 5
    profile.budget.stop_after_old_pages = 2
    fetcher = _Replay("itviec")
    fetcher.pages = [[1], [2], [3], [4], [5]]
    url = "https://itviec.com/it-jobs/job-6"
    if case == "dead":
        fetcher.pages[1].append(6)
        fetcher.missing.add(url)
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        engine = Engine(
            profile, get_adapter("itviec"), fetcher, conn,
            Frontier(conn), LocalStorage(tmp_path),
        )
        first = engine.run("initial")
        assert first.pages_fetched == 5
        assert first.errors == int(case == "dead")
        fetcher.pages[1] = [2, 6]
        if case == "error":
            fetcher.missing.add(url)
        fetcher.requests.clear()
        summary = engine.run("mixed")
        assert summary.pages_fetched == 4
        assert summary.stop_reason == StopReason.CAUGHT_UP
        assert summary.jobs_extracted == int(case == "new")
        assert summary.errors == int(case == "error")
        if case == "error":
            assert summary.status == RunStatus.INCOMPLETE
        else:
            assert summary.status == RunStatus.COMPLETE


# An empty listing ends naturally even after a single old page.
def test_empty_page_does_not_complete_streak(tmp_path: Path) -> None:
    profile = load_source_profile(ROOT / "configs/sources/itviec.yaml")
    profile.budget.stop_after_old_pages = 2
    fetcher = _Replay("itviec")
    fetcher.pages = [[1], []]
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        engine = Engine(
            profile, get_adapter("itviec"), fetcher, conn,
            Frontier(conn), LocalStorage(tmp_path),
        )
        engine.run("initial")
        summary = engine.run("repeat")
        assert summary.stop_reason == StopReason.EMPTY_PAGE
        assert summary.status == RunStatus.COMPLETE
        assert summary.requests == 2 and summary.jobs_extracted == 0
