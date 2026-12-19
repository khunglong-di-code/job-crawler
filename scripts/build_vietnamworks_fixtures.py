"""Build offline POST fixtures from the approved VietnamWorks search captures."""

import json
import re
from pathlib import Path

from crawler.config import load_source_profile
from crawler.sources.vietnamworks import search_request

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("/mnt/d/progamming/jobs_crawler/probe_results/validation_1234")
OUTPUT = ROOT / "tests/fixtures/vietnamworks"
CONTACT = re.compile(
    r"[\w.+-]+@[\w.-]+|(?:mailto|tel):\S+"
    r"|(?<!\d)(?:\+84|0084|0)[235789](?:[ .()-]*\d){8,9}(?!\d)",
    re.I,
)


# Filter contact fields and redact contact strings nested in free text.
def _sanitize(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _sanitize(item)
            for key, item in value.items()
            if key not in {"contactName", "emailAddress"}
        }
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        return CONTACT.sub("[removed]", value)
    return value


# Choose one hit per combination of visibility, zero salary and location count.
def _select(hits: list[dict]) -> list[dict]:
    selected = {}
    for hit in hits:
        group = (
            hit["isSalaryVisible"],
            hit["salary"] == 0,
            len(hit.get("workingLocations") or []) > 1,
        )
        selected.setdefault(group, hit)
    if len(selected) > 5:
        raise ValueError("Review salary and location variants before adding hits")
    return list(selected.values())


# Store independent sample facts without calling adapter normalization.
def _expected(hit: dict) -> dict:
    fields = (
        "jobTitle", "jobUrl", "companyName", "isSalaryVisible", "prettySalary",
        "salary", "salaryCurrency", "approvedOn", "onlineOn",
    )
    return {
        "source_job_id": str(hit["jobId"]),
        "locations_count": len(hit.get("workingLocations") or []),
        **{key: hit.get(key) for key in fields},
    }


# Keep UTF-8 fixtures stable across rebuilds.
def _write(name: str, data: object) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False)
    (OUTPUT / name).write_text(text + "\n", encoding="utf-8")


# Match the profile's POST bytes so FixtureFetcher can reuse request_key.
def main() -> None:
    """Generate only the two initial pages and both terminal cases."""
    profile = load_source_profile(ROOT / "configs/sources/vietnamworks.yaml")
    (OUTPUT / "expected").mkdir(parents=True, exist_ok=True)
    index = []
    for page in (0, 1, 10, 11):
        path = SOURCE / f"vietnamworks_page_{page}.json"
        sample = json.loads(path.read_text(encoding="utf-8"))
        if sample["meta"]["page"] != page:
            raise ValueError(f"Unexpected page in {path.name}")
        hits = _select(sample["data"])
        for hit in hits:
            _write(f"expected/{hit['jobId']}.json", _sanitize(_expected(hit)))
        name = f"page_{page}.json"
        _write(name, {"meta": sample["meta"], "data": _sanitize(hits)})
        request = search_request(
            profile.seed_urls[0], profile.options["search_body"], page
        )
        index.append({
            "url": request.url,
            "method": request.method,
            "body": request.body.decode("utf-8"),
            "file": name,
        })
    _write("index.json", index)


if __name__ == "__main__":
    main()
