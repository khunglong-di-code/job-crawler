"""SQLite connection, schema and run bookkeeping for crawler state."""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

# Tables for runs and the request queue (frontier); created if missing.
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id      TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running',
    stop_reason TEXT
);

CREATE TABLE IF NOT EXISTS frontier (
    request_key     TEXT PRIMARY KEY,
    source          TEXT NOT NULL,
    run_id          TEXT REFERENCES runs(run_id),
    method          TEXT NOT NULL,
    url             TEXT NOT NULL,
    kind            TEXT NOT NULL,
    page_no         INTEGER,
    body            BLOB,
    status          TEXT NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    max_attempts    INTEGER NOT NULL,
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_frontier_ready
    ON frontier (source, status, next_attempt_at);
"""


# Open a SQLite connection with safe defaults; ":memory:" is used in tests.
def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    # Rows can be read by column name.
    conn.row_factory = sqlite3.Row
    # Enforce foreign keys and allow readers during writes.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


# Read a single SQLite snapshot without initializing schema or changing journal mode.
def frontier_counts(path: Path, source: str) -> dict[tuple[str, str], int]:
    """Count requests by kind and status in an existing state database."""
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = conn.execute(
            "SELECT kind, status, COUNT(*) FROM frontier "
            "WHERE source = ? GROUP BY kind, status",
            (source,),
        )
        return {(kind, status): count for kind, status, count in rows}


# Create the tables when they do not exist yet (safe to call every start).
def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


# Record the start of a crawl run.
def start_run(
    conn: sqlite3.Connection, run_id: str, source: str, now: datetime
) -> None:
    conn.execute(
        "INSERT INTO runs (run_id, source, started_at) VALUES (?, ?, ?)",
        (run_id, source, now.isoformat()),
    )
    conn.commit()


# Record the end of a run with its status and optional stop reason.
def finish_run(
    conn: sqlite3.Connection,
    run_id: str,
    status: str,
    now: datetime,
    stop_reason: str | None = None,
) -> None:
    cursor = conn.execute(
        "UPDATE runs SET finished_at = ?, status = ?, stop_reason = ? "
        "WHERE run_id = ?",
        (now.isoformat(), status, stop_reason, run_id),
    )
    # An unknown run id is a programming error, not a silent no-op.
    if cursor.rowcount != 1:
        raise KeyError(f"unknown run_id: {run_id}")
    conn.commit()
