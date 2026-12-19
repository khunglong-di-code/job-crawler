"""Report raw field coverage and duplicate IDs for one stored sample."""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from minio.error import MinioException
from urllib3.exceptions import HTTPError

from crawler.cli import open_read_storage
from crawler.core.verdict import load_manifest
from crawler.storage.base import Storage

FIELDS = (
    "title",
    "identifier",
    "datePosted",
    "hiringOrganization",
    "jobLocation",
    "baseSalary",
    "description",
)


# Check presence without coercing, normalizing or modifying raw values.
def _empty(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


# Inspect every record in each extracted array, counting repeated IDs after the first.
def sample_counts(storage: Storage, manifest: dict) -> Counter[str]:
    """Count missing fields separately from the crawler's stable source ID."""
    counts: Counter[str] = Counter()
    seen: set[str] = set()
    keys = manifest.get("extracted_keys")
    if not isinstance(keys, list):
        raise ValueError("invalid extracted_keys")
    for key in keys:
        if not isinstance(key, str):
            raise ValueError("invalid extracted key")
        records = json.loads(storage.get(key))
        if not isinstance(records, list):
            raise ValueError("expected an extracted JSON array")
        for record in records:
            if not isinstance(record, dict) or not isinstance(
                record.get("payload"), dict
            ):
                raise ValueError("invalid extracted record")
            counts["records"] += 1
            payload = record["payload"]
            for name in FIELDS:
                if _empty(payload.get(name)):
                    counts[name] += 1

            # ITviec's raw identifier can be empty even for an identified job.
            job_id = record.get("source_job_id")
            if _empty(job_id):
                counts["source_job_id"] += 1
            elif not isinstance(job_id, str):
                raise ValueError("invalid source_job_id")
            elif job_id in seen:
                counts["duplicate_ids"] += 1
            else:
                seen.add(job_id)
    return counts


# Default to the newest stored ITviec run across all dates.
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="itviec")
    parser.add_argument("--run-id")
    parser.add_argument("--storage", choices=("local", "minio"), default="local")
    parser.add_argument("--landing-dir", type=Path, default=Path("var/landing"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args(argv)
    try:
        storage = open_read_storage(
            args.source, args.storage, args.landing_dir, args.env_file
        )
        manifest = load_manifest(storage, args.source, args.run_id)
        counts = sample_counts(storage, manifest)
    except (ValueError, KeyError, OSError, HTTPError, MinioException) as exc:
        print(f"Cannot read sample ({type(exc).__name__})", file=sys.stderr)
        return 1

    print(f"Run {manifest['run_id']}")
    print(f"{'Metric':32} Count")
    for metric in ("records", "duplicate_ids"):
        print(f"{metric:32} {counts[metric]:5}")
    for name in ("source_job_id", *FIELDS):
        print(f"{'missing ' + name:32} {counts[name]:5}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
