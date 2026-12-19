"""Check raw quality reporting against a read-only temporary landing zone."""

import json
from pathlib import Path

import pytest

from crawler.storage.local import LocalStorage
from scripts.check_sample_quality import main


# Save one manifest and a separate extracted array for each group of jobs.
def _store(storage: LocalStorage, day: str, run_id: str, groups: list[list]) -> None:
    keys = []
    for index, group in enumerate(groups):
        key = f"extracted/itviec/{day}/{run_id}/{index}.json"
        storage.put(key, json.dumps(group).encode())
        keys.append(key)
    manifest = {
        "source": "itviec",
        "run_id": run_id,
        "started_at": f"{day}T01:00:00+00:00",
        "extracted_keys": keys,
    }
    storage.put(
        f"manifests/itviec/{day}/{run_id}.json", json.dumps(manifest).encode()
    )


# Count IDs across objects, keeping leading zeros and all raw fields intact.
def test_quality_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    storage = LocalStorage(tmp_path)
    payload = {
        "title": "Original title",
        "identifier": "",
        "datePosted": "unknown",
        "hiringOrganization": {"name": "Example"},
        "jobLocation": [],
        "baseSalary": {},
        "description": None,
    }
    job = {"source_job_id": "0109", "payload": payload}
    _store(storage, "2024-01-01", "old", [])
    _store(storage, "2024-01-02", "new", [
        [job, {"source_job_id": "109", "payload": {}}],
        [job, {"payload": {}}],
    ])
    before = {key: storage.get(key) for key in storage.list()}
    args = ["--landing-dir", str(tmp_path)]
    assert main(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Run new"
    assert {key.strip(): int(n) for key, n in (
        line.rsplit(maxsplit=1) for line in lines[2:]
    )} == {
        "records": 4,
        "duplicate_ids": 1,
        "missing source_job_id": 1,
        "missing title": 2,
        "missing identifier": 4,
        "missing datePosted": 2,
        "missing hiringOrganization": 2,
        "missing jobLocation": 4,
        "missing baseSalary": 4,
        "missing description": 4,
    }
    assert main(args + ["--run-id", "old"]) == 0
    assert capsys.readouterr().out.splitlines()[2].split() == ["records", "0"]
    assert {key: storage.get(key) for key in storage.list()} == before


# An unreadable sample must not produce a misleading empty table.
@pytest.mark.parametrize("data", [None, b"not-json", b"{}", b"[null]"])
def test_unreadable_sample(
    tmp_path: Path, data: bytes | None, capsys: pytest.CaptureFixture[str]
) -> None:
    storage = LocalStorage(tmp_path)
    manifest = {"source": "itviec", "run_id": "one", "extracted_keys": ["job.json"]}
    storage.put("manifests/itviec/2024-01-01/one.json", json.dumps(manifest).encode())
    if data is not None:
        storage.put("job.json", data)
    assert main(["--landing-dir", str(tmp_path)]) == 1
    assert not capsys.readouterr().out
