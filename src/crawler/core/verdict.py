"""Read-only manifest selection and acceptance rules for bounded samples."""

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import PurePosixPath

from crawler.config import ConfigError
from crawler.storage.base import Storage


# Explain a verification decision without changing the persisted run status.
@dataclass(frozen=True)
class Verdict:
    """Acceptance of a sample, independent of full source coverage."""

    ok: bool
    reason: str


# Evaluate only manifest facts, with no storage or clock dependencies.
def verdict(manifest: dict) -> Verdict:
    """Accept natural completion or a clean bounded sample."""
    status = manifest.get("status")
    reason = manifest.get("stop_reason")
    natural = ("NO_NEXT", "EMPTY_PAGE", "LAST_PAGE", "CAUGHT_UP")
    if not (
        (status == "COMPLETE" and reason in natural)
        or (status == "INCOMPLETE" and reason in ("MAX_PAGES", "NO_NEW_JOBS"))
    ):
        return Verdict(False, f"{status} / {reason}")
    counts = manifest.get("counts")
    errors = counts.get("errors") if isinstance(counts, dict) else None
    if type(errors) is not int or errors != 0:
        return Verdict(False, f"errors={errors}")
    # Transient failures can wait in the frontier without incrementing errors.
    frontier = manifest.get("frontier", {})
    if not isinstance(frontier, dict):
        return Verdict(False, "invalid frontier")
    for state in ("pending", "in_progress"):
        if frontier.get(state, 0) != 0:
            return Verdict(False, f"frontier.{state}={frontier[state]}")
    for name in ("raw_keys", "extracted_keys"):
        keys = manifest.get(name)
        if not isinstance(keys, list) or any(
            not isinstance(key, str) or not key.strip() for key in keys
        ):
            return Verdict(False, f"invalid {name}")
    return Verdict(True, f"{status} / {reason}")


# Check both output inventories only after the metadata passes.
def verify_manifest(manifest: dict, storage: Storage) -> Verdict:
    """Reject a sample if any listed object is missing."""
    result = verdict(manifest)
    if result.ok:
        for name in ("raw_keys", "extracted_keys"):
            for key in manifest[name]:
                if not storage.exists(key):
                    return Verdict(False, f"missing {name} object: {key}")
    return result


# Share run selection between verification and the sample quality report.
def load_manifest(
    storage: Storage, source: str, run_id: str | None, day: date | None = None
) -> dict:
    """Find an explicit run across dates or the latest start in a UTC partition."""
    prefix = f"manifests/{source}/"
    if run_id is None and day is not None:
        prefix += f"{day.isoformat()}/"
    keys = [
        key
        for key in storage.list(prefix)
        if key.endswith(".json")
        and (run_id is None or PurePosixPath(key).stem == run_id)
    ]
    if not keys:
        raise ConfigError(f"missing run for {source}: {run_id or day or 'latest'}")
    if run_id is not None and len(keys) != 1:
        raise ConfigError(f"ambiguous run for {source}: {run_id}")

    # Only the newest day can contain the newest sample.
    if run_id is None and day is None:
        partition = max(PurePosixPath(key).parent for key in keys)
        keys = [key for key in keys if PurePosixPath(key).parent == partition]

    # A random ID suffix cannot order runs that start within the same second.
    latest = None
    latest_start = None
    for key in keys:
        data = json.loads(storage.get(key))
        if (
            not isinstance(data, dict)
            or data.get("source") != source
            or data.get("run_id") != PurePosixPath(key).stem
        ):
            raise ValueError("manifest identity mismatch")
        if len(keys) == 1:
            return data
        started = data.get("started_at")
        if not isinstance(started, str):
            raise ValueError("missing manifest start time")
        instant = datetime.fromisoformat(started)
        if instant.utcoffset() is None:
            raise ValueError("missing manifest time zone")
        if latest_start is None or instant > latest_start:
            latest, latest_start = data, instant
    assert latest is not None
    return latest
