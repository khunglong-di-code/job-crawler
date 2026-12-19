"""Saramin adapter checks using sanitized local fixtures only."""

import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from crawler.config import load_source_profile
from crawler.core.engine import Engine
from crawler.fetchers.fixture import FixtureFetcher
from crawler.models import (
    FetchRequest,
    FetchResult,
    JDCompleteness,
    JDSource,
    RequestKind,
    RunStatus,
    SalaryStatus,
    StopReason,
    ValidationVerdict,
)
from crawler.normalize.jsonld import extract_jsonld, find_typed
from crawler.sources.base import NormalizationError, ParseError, SourceAdapter
from crawler.sources.registry import get_adapter
from crawler.sources.saramin import SaraminAdapter, job_id_from_url
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.local import LocalStorage

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/saramin"
PROFILE = ROOT / "configs/sources/saramin.yaml"
LISTING = "https://saramin.vn/viec-lam/tim-kiem"
JOB_IDS = ("2142422", "2146486", "2149146", "2147762", "2148541")


# Replay an indexed page without reading any source captures.
def _fetch(url: str, kind: RequestKind) -> tuple[FetchRequest, FetchResult]:
    request = FetchRequest("saramin", url, kind)
    return request, FixtureFetcher(FIXTURES).fetch(request, "sample")


# Read expected fields generated independently from the sanitized posting.
def _expected(job_id: str) -> dict:
    path = FIXTURES / "expected" / f"{job_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


# Verify the registry and fail-closed profile together.
def test_seed_requests() -> None:
    profile = load_source_profile(PROFILE)
    adapter = get_adapter("saramin")
    assert isinstance(adapter, SaraminAdapter)
    assert isinstance(adapter, SourceAdapter)
    assert not profile.policy.live_enabled
    assert profile.policy.allowed_domains == ["saramin.vn"]
    assert profile.http.request_delay_seconds == 3
    assert profile.budget.max_pages == 1
    assert profile.options["page_param"] == "page"
    assert adapter.seed_requests(profile) == [
        FetchRequest("saramin", LISTING, RequestKind.LISTING, page_no=1)
    ]


# Only numeric detail slugs define identities, retaining leading zeros.
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/viec-lam/software-engineer-0001?src=test", "0001"),
        ("/viec-lam/developer-123/", "123"),
        ("/viec-lam/tim-kiem", None),
        ("/company/company-123", None),
        ("/viec-lam/job-123x", None),
    ],
)
def test_job_id_from_url(path: str, expected: str | None) -> None:
    assert job_id_from_url("https://saramin.vn" + path) == expected


# Emulate an escaped Next.js string without retaining application state.
def _chunk(urls: list[str], current: int = 1, last: int = 5) -> bytes:
    fields = {
        "meta": {"current_page": current, "last_page": last},
        "jobs": [{"detail_url": url} for url in urls],
    }
    encoded = json.dumps(json.dumps(fields))
    return f"<script>self.__next_f.push([1,{encoded}])</script>".encode()


# The engine enforces the one-page budget even when discovery proposes page two.
def test_discover_listing() -> None:
    adapter = SaraminAdapter()
    listing = _fetch(LISTING, RequestKind.LISTING)
    assert adapter.check_content(*listing).verdict == ValidationVerdict.OK
    discovery = adapter.discover(*listing)
    assert len(discovery.detail_urls) == 15
    assert len({job_id_from_url(url) for url in discovery.detail_urls}) == 15
    for job_id in JOB_IDS:
        assert _expected(job_id)["canonical_url"] in discovery.detail_urls
    assert discovery.next_page == FetchRequest(
        "saramin", LISTING + "?page=2", RequestKind.PAGINATION, page_no=2
    )
    assert discovery.stop_reason is None


# Duplicate tracking links collapse while other hosts are ignored.
def test_clean_listing_links() -> None:
    request, page = _fetch(LISTING, RequestKind.LISTING)
    body = _chunk([
        "/viec-lam/test-007?src=x&medium=y",
        "/viec-lam/test-007",
        "https://example.test/viec-lam/test-004",
        "/nha-tuyen-dung/company-005",
    ])
    found = SaraminAdapter().discover(request, replace(page, body=body))
    assert found.detail_urls == ["https://saramin.vn/viec-lam/test-007"]


# Distinct slugs must not silently overwrite the same ID.
def test_collision_is_rejected() -> None:
    request, page = _fetch(LISTING, RequestKind.LISTING)
    body = _chunk(["/viec-lam/a-01", "/viec-lam/b-01"])
    result = replace(page, body=body)
    adapter = SaraminAdapter()
    check = adapter.check_content(request, result)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
    with pytest.raises(ParseError):
        adapter.discover(request, result)


# An empty discovery stops, while missing listing structure fails validation.
def test_empty_listing() -> None:
    request, page = _fetch(LISTING, RequestKind.LISTING)
    empty = replace(page, body=b"<title>Empty</title>")
    adapter = SaraminAdapter()
    check = adapter.check_content(request, empty)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
    discovery = adapter.discover(request, empty)
    assert discovery.stop_reason == StopReason.EMPTY_PAGE
    assert not discovery.detail_urls
    assert discovery.next_page is None


# Compare the full posting and normalized raw fields for each captured detail.
@pytest.mark.parametrize("job_id", JOB_IDS)
def test_extract_and_normalize(job_id: str) -> None:
    expected = _expected(job_id)
    request, result = _fetch(expected["canonical_url"], RequestKind.DETAIL)
    adapter = SaraminAdapter()
    assert adapter.check_content(request, result).verdict == ValidationVerdict.OK
    (raw,) = adapter.extract(request, result, "raw/key")
    (job,) = find_typed(extract_jsonld(result.body).objects, "JobPosting")
    assert raw.payload == job
    assert raw.source_job_id == job_id
    assert raw.canonical_url == request.url
    assert raw.jd_source == JDSource.JSON_LD
    assert raw.run_id == "sample"
    assert raw.raw_key == "raw/key"

    record = adapter.normalize(raw)
    assert record.source_job_id == expected["source_job_id"]
    assert record.title == expected["title"]
    assert record.company_name == expected["company_name"]
    assert record.salary_raw == expected["salary_raw"]
    assert record.currency_raw == expected["currency_raw"]
    assert record.period_raw == expected["period_raw"]
    assert record.salary_min is record.salary_max is None
    assert record.salary_currency is record.salary_period is None
    assert record.experience_raw == expected["experience_raw"]
    assert record.employment_types_raw == expected["employment_type_raw"]
    assert len(record.locations) == expected["locations_count"]
    assert record.locations[0].raw == job["jobLocation"]
    assert record.description == job["description"]
    assert record.jd_completeness == JDCompleteness.SCHEMA_PRESENT
    assert record.date_posted is record.valid_through is None
    assert record.dates_raw == {
        "datePosted": expected["date_posted"],
        "validThrough": expected["valid_through"],
    }
    if job_id == "2149146":
        assert record.salary_status == SalaryStatus.DISCLOSED
        assert record.salary_raw == "10.000.000 VND to 60.000.000 VND"
    else:
        assert record.salary_status == SalaryStatus.NEGOTIABLE
        assert record.salary_raw == "Negotiable"


# All captured details are valid, so simulate missing markup in memory only.
@pytest.mark.parametrize("body", [b"<title>No job</title>", b""])
def test_missing_posting(body: bytes) -> None:
    request, page = _fetch(_expected("2142422")["canonical_url"], RequestKind.DETAIL)
    result = replace(page, body=body)
    adapter = SaraminAdapter()
    check = adapter.check_content(request, result)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
    with pytest.raises(ParseError):
        adapter.extract(request, result, "raw/key")


# Preserve absence and reject a record without its required title.
def test_missing_fields() -> None:
    request, page = _fetch(_expected("2147762")["canonical_url"], RequestKind.DETAIL)
    adapter = SaraminAdapter()
    (raw,) = adapter.extract(request, page, "raw/key")
    record = adapter.normalize(replace(raw, payload={"title": "Title"}))
    assert record.salary_status == SalaryStatus.UNSPECIFIED
    assert record.salary_raw is record.currency_raw is record.period_raw is None
    assert record.experience_raw is None
    with pytest.raises(NormalizationError):
        adapter.normalize(replace(raw, payload={}))


# Record partial coverage honestly when the listing exceeds the fixture sample.
def test_offline_engine(tmp_path: Path) -> None:
    adapter = get_adapter("saramin")
    storage = LocalStorage(tmp_path)
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        engine = Engine(
            load_source_profile(PROFILE), adapter, FixtureFetcher(FIXTURES),
            conn, Frontier(conn), storage,
        )
        summary = engine.run("fixture-run")

    assert summary.status == RunStatus.INCOMPLETE
    assert summary.stop_reason == StopReason.MAX_PAGES
    assert summary.pages_fetched == 1
    assert summary.requests == 16
    assert summary.jobs_extracted == len(JOB_IDS)
    assert summary.errors == 15 - len(JOB_IDS)
    manifest = json.loads(storage.get(summary.manifest_key))
    assert len(manifest["raw_keys"]) == 1 + len(JOB_IDS)
    assert {
        json.loads(storage.get(key))[0]["source_job_id"]
        for key in manifest["extracted_keys"]
    } == set(JOB_IDS)


# Respect the configured query key while retaining unrelated search filters.
def test_custom_page_parameter() -> None:
    profile = load_source_profile(PROFILE)
    profile.options["page_param"] = "p"
    profile.budget.max_pages = 5
    adapter = SaraminAdapter()
    adapter.seed_requests(profile)
    request, result = _fetch(LISTING, RequestKind.LISTING)
    request = replace(request, url=LISTING + "?p=2&city=hn&p=2", page_no=2)
    result = replace(result, body=_chunk(["/viec-lam/a-001"], current=2))
    discovery = adapter.discover(request, result)
    assert discovery.next_page == FetchRequest(
        "saramin", LISTING + "?city=hn&p=3", RequestKind.PAGINATION, page_no=3
    )


# At or beyond the last page, keep new jobs without requesting another page.
@pytest.mark.parametrize("current", [5, 6])
def test_last_page(current: int) -> None:
    request, result = _fetch(LISTING, RequestKind.LISTING)
    body = _chunk(["/viec-lam/a-001"], current=current)
    discovery = SaraminAdapter().discover(request, replace(result, body=body))
    assert discovery.detail_urls == ["https://saramin.vn/viec-lam/a-001"]
    assert discovery.next_page is None
    assert discovery.stop_reason == StopReason.LAST_PAGE


# Stop repeated listings without leaking ID history into a later run.
def test_no_new_jobs() -> None:
    adapter = SaraminAdapter()
    request, result = _fetch(LISTING, RequestKind.LISTING)
    first = adapter.discover(request, result)
    assert first.next_page is not None
    repeated = adapter.discover(first.next_page, result)
    assert repeated.stop_reason == StopReason.NO_NEW_JOBS
    assert not repeated.detail_urls
    assert repeated.next_page is None
    assert adapter.discover(request, replace(result, run_id="another")) == first


# Ignore links from unrelated payloads and anchors outside the listing chunk.
def test_only_listing_chunk_is_used() -> None:
    request, result = _fetch(LISTING, RequestKind.LISTING)
    body = (
        b'<a href="/viec-lam/other-002"></a>'
        b'<script>{"detail_url":"/viec-lam/other-003"}</script>'
        + _chunk(["/viec-lam/a-001"])
    )
    found = SaraminAdapter().discover(request, replace(result, body=body))
    assert found.detail_urls == ["https://saramin.vn/viec-lam/a-001"]


# Invalid metadata cannot imply that the listing has finished.
@pytest.mark.parametrize("current,last", [(0, 5), (1, -1), (True, 5)])
def test_invalid_metadata(current: int, last: int) -> None:
    request, result = _fetch(LISTING, RequestKind.LISTING)
    body = _chunk(["/viec-lam/a-001"], current=current, last=last)
    check = SaraminAdapter().check_content(request, replace(result, body=body))
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
