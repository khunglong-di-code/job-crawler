"""Offline command checks for the read-only frontier report."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from crawler.cli import main
from crawler.models import FetchRequest, RequestKind
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier


# Populate each status and ensure another source cannot affect the result.
def test_status_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    path = tmp_path / "state #1.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    now = datetime.now(timezone.utc)
    with closing(connect(str(path))) as conn:
        init_schema(conn)
        frontier = Frontier(conn)
        for index, kind in enumerate(("LISTING", "DETAIL", "DETAIL", "PAGINATION")):
            request = FetchRequest(
                "itviec", f"https://example.test/{index}", RequestKind(kind)
            )
            frontier.enqueue(request, now)
        frontier.enqueue(
            FetchRequest("saramin", "https://example.test/other", RequestKind.DETAIL),
            now,
        )
        first = frontier.claim_next("itviec", now)
        frontier.mark_done(first["request_key"], now)
        second = frontier.claim_next("itviec", now)
        frontier.mark_failed(second["request_key"], "error", False, now)
        frontier.claim_next("itviec", now)

    before = path.stat().st_mtime_ns
    with patch("crawler.cli._build_storage") as storage:
        assert main(["status", "itviec"]) == 0
        storage.assert_not_called()
    assert path.stat().st_mtime_ns == before
    assert capsys.readouterr().out.splitlines() == [
        "kind\tpending\tin_progress\tdone\tdead",
        "LISTING\t0\t0\t1\t0",
        "PAGINATION\t1\t0\t0\t0",
        "DETAIL\t0\t1\t0\t1",
        "API_PAGE\t0\t0\t0\t0",
    ]


# Missing state must never cause database or schema creation.
def test_missing_status_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    path = tmp_path / "missing.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(path))
    assert main(["status", "itviec"]) == 2
    assert not path.exists()
    assert "SQLite" in capsys.readouterr().err


# A valid empty frontier has zero work for every kind.
def test_empty_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    path = tmp_path / "empty.db"
    with closing(connect(str(path))) as conn:
        init_schema(conn)
    monkeypatch.delenv("SQLITE_DB_PATH", raising=False)
    settings = tmp_path / "settings.fixture"
    settings.write_text(f"SQLITE_DB_PATH={path}\n", encoding="utf-8")
    assert main(["status", "joboko", "--env-file", str(settings)]) == 0
    rows = capsys.readouterr().out.splitlines()[1:]
    assert rows == [f"{kind}\t0\t0\t0\t0" for kind in RequestKind]
