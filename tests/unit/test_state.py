"""Offline tests for the SQLite state store and the frontier."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from crawler.core.identity import request_key
from crawler.models import FetchRequest, RequestKind
from crawler.state.db import connect, finish_run, init_schema, start_run
from crawler.state.frontier import Frontier

NOW = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)


# Build a detail request for a job id.
def req(job_id: str = "1") -> FetchRequest:
    return FetchRequest(
        "itviec", f"https://itviec.com/it-jobs/job-{job_id}", RequestKind.DETAIL
    )


# Fresh in-memory database with schema and one run.
@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = connect(":memory:")
    init_schema(connection)
    start_run(connection, "run-1", "itviec", NOW)
    return connection


# Frontier with 3 attempts allowed.
@pytest.fixture
def frontier(conn: sqlite3.Connection) -> Frontier:
    return Frontier(conn, max_attempts=3)


# init_schema can run twice without error.
def test_schema_is_idempotent(conn: sqlite3.Connection) -> None:
    init_schema(conn)
    init_schema(conn)


# A run can be started and finished; unknown run ids are rejected.
def test_run_lifecycle(conn: sqlite3.Connection) -> None:
    finish_run(conn, "run-1", "success", NOW, "NO_NEXT")

    row = conn.execute("SELECT * FROM runs WHERE run_id = 'run-1'").fetchone()
    assert row["status"] == "success"
    assert row["stop_reason"] == "NO_NEXT"
    with pytest.raises(KeyError):
        finish_run(conn, "missing", "success", NOW)


# The same request is queued once.
def test_enqueue_dedup(frontier: Frontier) -> None:
    assert frontier.enqueue(req(), NOW, "run-1") is True
    assert frontier.enqueue(req(), NOW, "run-1") is False
    assert frontier.counts("itviec") == {"pending": 1}


# Claiming marks the row in progress and counts the attempt.
def test_claim_next(frontier: Frontier) -> None:
    frontier.enqueue(req(), NOW)

    row = frontier.claim_next("itviec", NOW)

    assert row is not None
    assert row["url"].endswith("job-1")
    assert row["status"] == "in_progress"
    assert row["attempts"] == 1
    # Nothing else is ready.
    assert frontier.claim_next("itviec", NOW) is None


# Oldest request first; other sources are not touched.
def test_claim_order_and_source(frontier: Frontier) -> None:
    frontier.enqueue(req("1"), NOW)
    frontier.enqueue(req("2"), NOW + timedelta(seconds=1))
    other = FetchRequest("other", "https://example.com/a", RequestKind.DETAIL)
    frontier.enqueue(other, NOW)

    first = frontier.claim_next("itviec", NOW + timedelta(seconds=5))

    assert first["url"].endswith("job-1")
    assert frontier.claim_next("other", NOW)["url"] == "https://example.com/a"


# A finished request stays done and is not claimed again.
def test_mark_done(frontier: Frontier) -> None:
    frontier.enqueue(req(), NOW)
    row = frontier.claim_next("itviec", NOW)

    frontier.mark_done(row["request_key"], NOW)

    assert frontier.counts("itviec") == {"done": 1}
    assert frontier.claim_next("itviec", NOW) is None
    # Re-adding a done request is still a duplicate.
    assert frontier.enqueue(req(), NOW) is False


# A retryable failure waits with exponential backoff.
def test_retry_backoff(frontier: Frontier) -> None:
    frontier.enqueue(req(), NOW)
    row = frontier.claim_next("itviec", NOW)

    assert frontier.mark_failed(row["request_key"], "timeout", True, NOW) == "pending"
    # Not ready within the first 60 seconds, ready after.
    assert frontier.claim_next("itviec", NOW + timedelta(seconds=59)) is None
    second = frontier.claim_next("itviec", NOW + timedelta(seconds=60))
    assert second["attempts"] == 2
    assert second["last_error"] == "timeout"

    # Second failure doubles the wait to 120 seconds.
    later = NOW + timedelta(seconds=60)
    frontier.mark_failed(row["request_key"], "timeout", True, later)
    assert frontier.claim_next("itviec", later + timedelta(seconds=119)) is None
    assert frontier.claim_next("itviec", later + timedelta(seconds=120))


# After max_attempts the request becomes dead.
def test_dead_after_max_attempts(frontier: Frontier) -> None:
    frontier.enqueue(req(), NOW)
    now = NOW
    outcome = ""
    for _ in range(3):
        row = frontier.claim_next("itviec", now)
        outcome = frontier.mark_failed(row["request_key"], "boom", True, now)
        now += timedelta(hours=1)

    assert outcome == "dead"
    assert frontier.counts("itviec") == {"dead": 1}
    assert frontier.claim_next("itviec", now) is None


# A permanent error is dead at once.
def test_not_retryable_is_dead(frontier: Frontier) -> None:
    frontier.enqueue(req(), NOW)
    row = frontier.claim_next("itviec", NOW)

    assert frontier.mark_failed(row["request_key"], "404", False, NOW) == "dead"


# After a crash, in-progress rows return to pending.
def test_recover_stale(frontier: Frontier) -> None:
    frontier.enqueue(req("1"), NOW)
    frontier.enqueue(req("2"), NOW)
    frontier.claim_next("itviec", NOW)

    assert frontier.recover_stale(NOW) == 1
    assert frontier.counts("itviec") == {"pending": 2}


# Unknown keys are programming errors.
def test_unknown_key(frontier: Frontier) -> None:
    with pytest.raises(KeyError):
        frontier.mark_done("nope", NOW)
    with pytest.raises(KeyError):
        frontier.mark_failed("nope", "x", True, NOW)


# The stored key equals the shared request_key helper.
def test_key_matches_identity(frontier: Frontier) -> None:
    frontier.enqueue(req(), NOW)

    row = frontier.claim_next("itviec", NOW)

    assert row["request_key"] == request_key(req())


# State survives reopening the database file.
def test_persists_on_disk(tmp_path) -> None:
    path = str(tmp_path / "state.db")
    first = connect(path)
    init_schema(first)
    Frontier(first).enqueue(req(), NOW)
    first.close()

    second = connect(path)
    init_schema(second)

    assert Frontier(second).counts("itviec") == {"pending": 1}


# Only completed details count, using the frontier's tracking exclusions.
def test_count_done(conn: sqlite3.Connection) -> None:
    frontier = Frontier(conn, drop_params=["src"])
    done, dead, active, pending, absent = [req(str(i)) for i in range(5)]
    for request in (done, dead, active, pending):
        frontier.enqueue(request, NOW)
    frontier.claim_next("itviec", NOW)
    frontier.mark_done(frontier.key(done), NOW)
    frontier.claim_next("itviec", NOW)
    frontier.mark_failed(frontier.key(dead), "missing", False, NOW)
    frontier.claim_next("itviec", NOW)
    tracked = FetchRequest("itviec", done.url + "?src=test", RequestKind.DETAIL)
    before = frontier.counts("itviec")
    assert frontier.count_done([]) == 0
    assert frontier.count_done([dead, active, pending, absent]) == 0
    assert frontier.count_done([tracked, done, pending]) == 2
    assert frontier.counts("itviec") == before
