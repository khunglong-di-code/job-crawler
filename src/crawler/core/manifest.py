"""Run manifest: a JSON summary written after a run's outputs are durable."""

import json
from datetime import datetime

from crawler.storage.base import Storage
from crawler.storage.keys import manifest_key


# Keys under a prefix that belong to one run (the run id is a path segment).
def _run_keys(storage: Storage, prefix: str, run_id: str) -> list[str]:
    return [key for key in storage.list(prefix) if f"/{run_id}/" in key]


# Build the manifest document of a finished run.
def build_manifest(
    *,
    run_id: str,
    source: str,
    status: str,
    stop_reason: str,
    started_at: datetime,
    finished_at: datetime,
    requests: int,
    pages_fetched: int,
    jobs_extracted: int,
    errors: int,
    frontier_counts: dict[str, int],
    storage: Storage,
) -> dict:
    return {
        "run_id": run_id,
        "source": source,
        "status": status,
        "stop_reason": stop_reason,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "counts": {
            "requests": requests,
            "pages_fetched": pages_fetched,
            "jobs_extracted": jobs_extracted,
            "errors": errors,
        },
        "frontier": frontier_counts,
        "raw_keys": _run_keys(storage, f"raw/{source}/", run_id),
        "extracted_keys": _run_keys(storage, f"extracted/{source}/", run_id),
    }


# Write the manifest; call this only after every output is already stored.
def write_manifest(
    storage: Storage, source: str, started_at: datetime, manifest: dict
) -> str:
    key = manifest_key(source, started_at, manifest["run_id"])
    data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    storage.put(key, data)
    return key
