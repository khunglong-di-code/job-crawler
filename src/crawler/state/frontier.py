"""Persistent request queue with dedup, claiming, retry and crash recovery."""

import sqlite3
from datetime import datetime, timedelta

from crawler.core.identity import request_key
from crawler.models import FetchRequest, RequestKind

# Seconds to wait before the first re-queue; doubles each attempt.
BASE_BACKOFF_SECONDS = 60


# Queue of requests stored in SQLite; times are passed in, never read here.
class Frontier:
    """Each request is one row keyed by request_key, so it is queued once."""

    # drop_params must match the fetcher's so both compute the same key.
    def __init__(
        self,
        conn: sqlite3.Connection,
        max_attempts: int = 3,
        drop_params: list[str] | None = None,
    ) -> None:
        self._conn = conn
        self._max_attempts = max_attempts
        self._drop_params = drop_params

    # Add a request unless the same one is already known (any status).
    def enqueue(
        self, request: FetchRequest, now: datetime, run_id: str | None = None
    ) -> bool:
        key = request_key(request, self._drop_params)
        stamp = now.isoformat()
        cursor = self._conn.execute(
            "INSERT OR IGNORE INTO frontier (request_key, source, run_id, "
            "method, url, kind, page_no, body, max_attempts, next_attempt_at, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                key, request.source, run_id, request.method, request.url,
                str(request.kind), request.page_no, request.body, self._max_attempts,
                stamp, stamp, stamp,
            ),
        )
        self._conn.commit()
        # rowcount is 0 when the key already existed.
        return cursor.rowcount == 1

    # The key this frontier uses for a request (same as the fetcher's).
    def key(self, request: FetchRequest) -> str:
        return request_key(request, self._drop_params)

    # Count completed detail requests using the same identity as enqueue.
    def count_done(self, requests: list[FetchRequest]) -> int:
        keys = [self.key(request) for request in requests]
        if not keys:
            return 0
        marks = ",".join("?" for _ in keys)
        rows = self._conn.execute(
            f"SELECT request_key FROM frontier WHERE request_key IN ({marks}) "
            "AND kind = ? AND status = 'done'",
            (*keys, str(RequestKind.DETAIL)),
        )
        done = {row["request_key"] for row in rows}
        return sum(key in done for key in keys)

    # Reopen only reached pages so a previous deep run cannot force a full replay.
    def enqueue_page(self, request: FetchRequest, now: datetime, run_id: str) -> None:
        if self.enqueue(request, now, run_id):
            return
        stamp = now.isoformat()
        self._conn.execute(
            "UPDATE frontier SET status = 'pending', attempts = 0, run_id = ?, "
            "next_attempt_at = ?, updated_at = ? WHERE request_key = ? "
            "AND source = ? AND kind = ? AND status IN ('done', 'dead') "
            "AND run_id IS NOT ?",
            (run_id, stamp, stamp, self.key(request), request.source,
             str(RequestKind.PAGINATION), run_id),
        )
        self._conn.commit()

    # Put finished listing-like rows back in the queue for a new run.
    def reset_done(self, source: str, kinds: list, now: datetime) -> int:
        marks = ",".join("?" for _ in kinds)
        stamp = now.isoformat()
        cursor = self._conn.execute(
            "UPDATE frontier SET status = 'pending', attempts = 0, "
            "next_attempt_at = ?, updated_at = ? WHERE source = ? "
            f"AND status IN ('done', 'dead') AND kind IN ({marks})",
            (stamp, stamp, source, *[str(kind) for kind in kinds]),
        )
        self._conn.commit()
        return cursor.rowcount

    # Take the oldest ready request and mark it in progress, in one statement.
    def claim_next(self, source: str, now: datetime) -> sqlite3.Row | None:
        stamp = now.isoformat()
        row = self._conn.execute(
            "UPDATE frontier SET status = 'in_progress', "
            "attempts = attempts + 1, updated_at = ? "
            "WHERE request_key = (SELECT request_key FROM frontier "
            "WHERE source = ? AND status = 'pending' AND next_attempt_at <= ? "
            "ORDER BY next_attempt_at, created_at, rowid LIMIT 1) "
            "RETURNING *",
            (stamp, source, stamp),
        ).fetchone()
        self._conn.commit()
        return row

    # Undo only the current claim, preserving any earlier failed attempts.
    def release(self, key: str, now: datetime) -> None:
        """Return an in-progress request to the ready queue."""
        stamp = now.isoformat()
        self._conn.execute(
            "UPDATE frontier SET status = 'pending', attempts = attempts - 1, "
            "next_attempt_at = ?, updated_at = ? "
            "WHERE request_key = ? AND status = 'in_progress'",
            (stamp, stamp, key),
        )
        self._conn.commit()

    # Mark a claimed request as successfully processed.
    def mark_done(self, key: str, now: datetime) -> None:
        self._set(key, "done", now, None)

    # Re-queue a failed request with backoff, or give up as dead.
    def mark_failed(
        self, key: str, error: str, retryable: bool, now: datetime
    ) -> str:
        row = self._conn.execute(
            "SELECT attempts, max_attempts FROM frontier WHERE request_key = ?",
            (key,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown request_key: {key}")

        # No more retries for permanent errors or when attempts are used up.
        if not retryable or row["attempts"] >= row["max_attempts"]:
            self._set(key, "dead", now, error)
            return "dead"

        # Wait 60s, 120s, 240s... before the next attempt.
        delay = BASE_BACKOFF_SECONDS * 2 ** (row["attempts"] - 1)
        retry_at = (now + timedelta(seconds=delay)).isoformat()
        self._conn.execute(
            "UPDATE frontier SET status = 'pending', next_attempt_at = ?, "
            "last_error = ?, updated_at = ? WHERE request_key = ?",
            (retry_at, error, now.isoformat(), key),
        )
        self._conn.commit()
        return "pending"

    # After a crash, rows left in progress go back to pending.
    def recover_stale(self, now: datetime) -> int:
        cursor = self._conn.execute(
            "UPDATE frontier SET status = 'pending', updated_at = ? "
            "WHERE status = 'in_progress'",
            (now.isoformat(),),
        )
        self._conn.commit()
        return cursor.rowcount

    # All rows of a source with the given status.
    def rows(self, source: str, status: str) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM frontier WHERE source = ? AND status = ? "
            "ORDER BY created_at, rowid",
            (source, status),
        ).fetchall()

    # Put one row back in the queue as new work.
    def requeue(self, key: str, now: datetime) -> None:
        cursor = self._conn.execute(
            "UPDATE frontier SET status = 'pending', attempts = 0, "
            "next_attempt_at = ?, updated_at = ? WHERE request_key = ?",
            (now.isoformat(), now.isoformat(), key),
        )
        if cursor.rowcount != 1:
            raise KeyError(f"unknown request_key: {key}")
        self._conn.commit()

    # Number of rows per status for one source.
    def counts(self, source: str) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS n FROM frontier WHERE source = ? "
            "GROUP BY status",
            (source,),
        ).fetchall()
        return {row["status"]: row["n"] for row in rows}

    # Update the status of one row; unknown keys are an error.
    def _set(self, key: str, status: str, now: datetime, error: str | None) -> None:
        cursor = self._conn.execute(
            "UPDATE frontier SET status = ?, last_error = ?, updated_at = ? "
            "WHERE request_key = ?",
            (status, error, now.isoformat(), key),
        )
        if cursor.rowcount != 1:
            raise KeyError(f"unknown request_key: {key}")
        self._conn.commit()
