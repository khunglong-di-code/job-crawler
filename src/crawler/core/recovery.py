"""Find and repair mismatches between the frontier and stored outputs."""

from dataclasses import dataclass
from datetime import datetime

from crawler.models import RequestKind
from crawler.state.frontier import Frontier
from crawler.storage.base import Storage


# One finished request whose output is missing from storage.
@dataclass
class MissingOutput:
    request_key: str
    url: str
    kind: str
    missing: list[str]


# Request keys that have a stored object under a prefix (file name stem).
def _stored_keys(storage: Storage, prefix: str) -> set[str]:
    stems = set()
    for key in storage.list(prefix):
        name = key.rsplit("/", 1)[-1]
        stems.add(name.rsplit(".", 1)[0])
    return stems


# List done requests whose raw or extracted output no longer exists.
def find_missing_outputs(
    frontier: Frontier, storage: Storage, source: str
) -> list[MissingOutput]:
    raw = _stored_keys(storage, f"raw/{source}/")
    extracted = _stored_keys(storage, f"extracted/{source}/")

    problems = []
    for row in frontier.rows(source, "done"):
        key = row["request_key"]
        missing = []
        # Every finished page must have its raw body.
        if key not in raw:
            missing.append("raw")
        # Detail pages must also have the extracted job objects.
        if row["kind"] == str(RequestKind.DETAIL) and key not in extracted:
            missing.append("extracted")
        if missing:
            problems.append(
                MissingOutput(key, row["url"], row["kind"], missing)
            )
    return problems


# Put such requests back in the queue; this edits state only, no network.
def recover_missing(
    frontier: Frontier, storage: Storage, source: str, now: datetime
) -> int:
    problems = find_missing_outputs(frontier, storage, source)
    for problem in problems:
        frontier.requeue(problem.request_key, now)
    return len(problems)
