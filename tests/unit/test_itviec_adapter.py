"""Offline tests for the ITviec adapter, driven by tests/fixtures/itviec/."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from crawler.fetchers.fixture import FixtureFetcher
from crawler.models import (
    FetchRequest,
    RequestKind,
    SalaryStatus,
    StopReason,
    ValidationVerdict,
)
from crawler.normalize.jsonld import extract_jsonld, find_typed
from crawler.sources.base import ParseError
from crawler.sources.itviec import DEFAULT_DROP_PARAMS, ItviecAdapter, job_id_from_url

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "itviec"
BASE = "https://itviec.com"


# Load the fixture table once: url -> index entry.
def _index() -> list[dict]:
    return json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))


# Return the fixture URL whose slug ends with the given job id.
def _url_of(job_id: str) -> str:
    for entry in _index():
        if entry["url"].endswith(f"-{job_id}"):
            return entry["url"]
    raise KeyError(job_id)


# Fetch a fixture page the way the engine would (offline).
def _fetch(url: str, kind: RequestKind, page_no: int | None = None):
    fetcher = FixtureFetcher(FIXTURES, drop_params=DEFAULT_DROP_PARAMS)
    request = FetchRequest("itviec", url, kind, page_no=page_no)
    return request, fetcher.fetch(request, "run-test")


# Fetch a detail page by job id.
def _detail(job_id: str):
    return _fetch(_url_of(job_id), RequestKind.DETAIL)


# Read the expected facts of a job (review aid built from the page itself).
def _expected(job_id: str) -> dict:
    path = FIXTURES / "expected" / f"{job_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


# Run extract + normalize for one job id.
def _record(job_id: str):
    adapter = ItviecAdapter()
    request, result = _detail(job_id)
    raw = adapter.extract(request, result, "raw/key")[0]
    return raw, adapter.normalize(raw)


# ---------------------------------------------------------------------------
# job_id_from_url
# ---------------------------------------------------------------------------


# The numeric suffix is kept as text, leading zeros included.
@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"{BASE}/it-jobs/some-job-0039", "0039"),
        (f"{BASE}/it-jobs/some-job-1930/", "1930"),
        (f"{BASE}/it-jobs/python", None),
        (f"{BASE}/companies/acme-123", None),
        (f"{BASE}/it-jobs", None),
    ],
)
def test_job_id_from_url(url: str, expected: str | None) -> None:
    assert job_id_from_url(url) == expected


# ---------------------------------------------------------------------------
# seed_requests / check_content / discover
# ---------------------------------------------------------------------------


# One page-1 listing request per seed URL.
def test_seed_requests() -> None:
    class Profile:
        seed_urls = [f"{BASE}/it-jobs"]

    requests = ItviecAdapter().seed_requests(Profile())  # type: ignore[arg-type]

    assert len(requests) == 1
    assert requests[0].url == f"{BASE}/it-jobs"
    assert requests[0].kind == RequestKind.LISTING
    assert requests[0].page_no == 1


# A listing and a detail page pass validation.
def test_check_content_ok() -> None:
    adapter = ItviecAdapter()
    listing = _fetch(f"{BASE}/it-jobs", RequestKind.LISTING, 1)
    detail = _detail("1930")

    assert adapter.check_content(*listing).verdict == ValidationVerdict.OK
    assert adapter.check_content(*detail).verdict == ValidationVerdict.OK


# A detail page without JSON-LD is a schema error, not a crash.
def test_check_content_missing_jsonld() -> None:
    request, result = _detail("9003")

    verdict = ItviecAdapter().check_content(request, result).verdict

    assert verdict == ValidationVerdict.SCHEMA_ERROR


# Listing discovery returns clean job URLs and proposes the next page.
def test_discover_listing() -> None:
    request, result = _fetch(f"{BASE}/it-jobs", RequestKind.LISTING, 1)

    discovery = ItviecAdapter().discover(request, result)

    assert len(discovery.detail_urls) == 20
    assert len(set(discovery.detail_urls)) == 20
    assert all(job_id_from_url(url) for url in discovery.detail_urls)
    assert discovery.next_page is not None
    assert discovery.next_page.url == f"{BASE}/it-jobs?page=2"
    assert discovery.next_page.page_no == 2


# Fixture detail pages are among the discovered URLs.
def test_discover_contains_known_job() -> None:
    request, result = _fetch(f"{BASE}/it-jobs", RequestKind.LISTING, 1)

    discovery = ItviecAdapter().discover(request, result)

    assert _url_of("1930") in discovery.detail_urls


# A page with no job URLs stops pagination.
def test_discover_empty_page_stops() -> None:
    request, result = _detail("9003")

    discovery = ItviecAdapter().discover(request, result)

    assert discovery.detail_urls == []
    assert discovery.next_page is None
    assert discovery.stop_reason == StopReason.EMPTY_PAGE


# ---------------------------------------------------------------------------
# extract / normalize against the expected facts
# ---------------------------------------------------------------------------


# The raw payload is the complete JobPosting; the id comes from the URL.
@pytest.mark.parametrize("job_id", ["1930", "4832", "0302", "0109", "0010", "4826"])
def test_extract_keeps_whole_payload(job_id: str) -> None:
    raw, _ = _record(job_id)

    assert raw.source_job_id == job_id
    assert raw.payload["@type"] == "JobPosting"
    assert raw.raw_key == "raw/key"
    assert raw.canonical_url == _url_of(job_id)


# The normalized record matches the facts read from each page.
@pytest.mark.parametrize("job_id", ["1930", "4832", "0302", "0109", "0010", "4826"])
def test_normalize_matches_expected(job_id: str) -> None:
    _, record = _record(job_id)
    expected = _expected(job_id)

    assert record.source_job_id == expected["source_job_id"]
    assert record.title == expected["title"]
    assert record.company_name == expected["company_name"]
    assert record.salary_raw == expected["salary_raw"]
    assert record.currency_raw == expected["currency_raw"]
    assert len(record.locations) == expected["locations_count"]
    assert record.experience_raw == expected["experience_raw"]
    assert record.dates_raw["datePosted"] == expected["date_posted"]
    assert record.dates_raw["validThrough"] == expected["valid_through"]


# ITviec phrases map to statuses; the text itself stays.
def test_salary_phrases() -> None:
    _, loved = _record("4826")
    _, negotiable = _record("9002")

    assert loved.salary_status == SalaryStatus.UNSPECIFIED
    assert negotiable.salary_status == SalaryStatus.NEGOTIABLE
    assert negotiable.salary_raw == "Let's discuss"


# Two places give two locations; ids with leading zeros survive.
def test_two_locations_and_leading_zero_id() -> None:
    _, record = _record("0109")

    assert len(record.locations) == 2
    assert record.source_job_id == "0109"


# Extraction without a JobPosting raises a parse error.
def test_extract_without_jsonld_raises() -> None:
    request, result = _detail("9003")

    with pytest.raises(ParseError):
        ItviecAdapter().extract(request, result, "raw/key")


# Simulate a missing lxml builder for both JSON-LD and pagination parsing.
def test_discover_without_lxml(monkeypatch: pytest.MonkeyPatch) -> None:
    from bs4.builder import builder_registry

    monkeypatch.delitem(builder_registry.builders_for_feature, "lxml", raising=False)
    _, detail = _detail("0109")
    listing = _fetch(f"{BASE}/it-jobs", RequestKind.LISTING, 1)

    objects = extract_jsonld(detail.body).objects
    discovery = ItviecAdapter().discover(*listing)

    assert len(find_typed(objects, "JobPosting")) == 1
    assert len(set(discovery.detail_urls)) == 20
    assert discovery.next_page is not None
    assert discovery.next_page.url == f"{BASE}/it-jobs?page=2"

    # Exercise the adapter's separate link parser when ItemList is absent.
    request, result = listing
    link = f'<a href="{_url_of("0109")}">Job</a>'.encode()
    links = ItviecAdapter().discover(request, replace(result, body=link))
    assert links.detail_urls == [_url_of("0109")]
