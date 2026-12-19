"""Offline tests for the run manifest and output recovery."""

import json
from datetime import datetime, timezone
from pathlib import Path

from crawler.core.engine import Engine
from crawler.core.recovery import find_missing_outputs, recover_missing
from crawler.fetchers.fixture import FixtureFetcher
from crawler.models import CrawlBudget, SourceProfile
from crawler.sources.itviec import DEFAULT_DROP_PARAMS, ItviecAdapter
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.local import LocalStorage

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "itviec"
NOW = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)


# Real fixture fetcher with the same tracking params as the adapter.
def fixtures() -> FixtureFetcher:
    return FixtureFetcher(FIXTURES, drop_params=DEFAULT_DROP_PARAMS)


# Build an engine over an in-memory database and a temp storage folder.
def make(tmp_path: Path, fetcher):
    conn = connect(":memory:")
    init_schema(conn)
    frontier = Frontier(conn, max_attempts=3, drop_params=DEFAULT_DROP_PARAMS)
    storage = LocalStorage(tmp_path / "landing")
    profile = SourceProfile(
        source_id="itviec",
        base_url="https://itviec.com",
        seed_urls=["https://itviec.com/it-jobs"],
        budget=CrawlBudget(max_pages=2),
    )
    engine = Engine(
        profile, ItviecAdapter(), fetcher, conn, frontier, storage, lambda: NOW
    )
    return engine, conn, frontier, storage


# The manifest is written after the run and describes it.
def test_manifest_is_written(tmp_path: Path) -> None:
    engine, _, _, storage = make(tmp_path, fixtures())

    summary = engine.run("run-1")

    manifest = json.loads(storage.get(summary.manifest_key))
    assert summary.manifest_key == "manifests/itviec/2026-12-19/run-1.json"
    assert manifest["run_id"] == "run-1"
    assert manifest["status"] == "INCOMPLETE"
    assert manifest["stop_reason"] == "MAX_PAGES"
    assert manifest["counts"]["pages_fetched"] == 2
    assert manifest["counts"]["jobs_extracted"] == summary.jobs_extracted
    # Every raw and extracted object of this run is listed, and exists.
    assert len(manifest["raw_keys"]) >= 2
    assert manifest["extracted_keys"]
    assert all(storage.exists(key) for key in manifest["raw_keys"])


# Objects of another run are not listed in this run's manifest.
def test_manifest_lists_only_own_run(tmp_path: Path) -> None:
    engine, _, _, storage = make(tmp_path, fixtures())
    engine.run("run-1")

    second = engine.run("run-2")

    manifest = json.loads(storage.get(second.manifest_key))
    assert all("/run-2/" in key for key in manifest["raw_keys"])


# A consistent store reports nothing missing.
def test_no_missing_outputs_after_normal_run(tmp_path: Path) -> None:
    engine, _, frontier, storage = make(tmp_path, fixtures())
    engine.run("run-1")

    assert find_missing_outputs(frontier, storage, "itviec") == []


# A deleted extracted file is detected and the request is requeued.
def test_missing_extracted_is_detected_and_requeued(tmp_path: Path) -> None:
    engine, _, frontier, storage = make(tmp_path, fixtures())
    engine.run("run-1")
    victim = storage.list("extracted/")[0]
    (tmp_path / "landing" / victim).unlink()

    problems = find_missing_outputs(frontier, storage, "itviec")

    assert len(problems) == 1
    assert problems[0].missing == ["extracted"]
    assert recover_missing(frontier, storage, "itviec", NOW) == 1
    assert frontier.counts("itviec")["pending"] >= 1
    assert find_missing_outputs(frontier, storage, "itviec") == []


# After recovery, the next run produces the missing output again.
def test_next_run_restores_missing_output(tmp_path: Path) -> None:
    engine, _, frontier, storage = make(tmp_path, fixtures())
    engine.run("run-1")
    victim = storage.list("extracted/")[0]
    (tmp_path / "landing" / victim).unlink()
    recover_missing(frontier, storage, "itviec", NOW)

    engine.run("run-2")

    assert find_missing_outputs(frontier, storage, "itviec") == []
    assert any("/run-2/" in key for key in storage.list("extracted/"))
