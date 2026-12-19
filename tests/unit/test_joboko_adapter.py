"""Joboko adapter checks using sanitized local fixtures only."""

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
from crawler.sources.joboko import JobokoAdapter, job_id_from_url
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.local import LocalStorage

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/joboko"
PROFILE = ROOT / "configs/sources/joboko.yaml"
LISTING = "https://vn.joboko.com/jobs?ind=124&p=1"
JOB_IDS = ("6367796", "6801710", "6866937", "6867299", "6880900", "6883577")


# Replay an indexed page without reading any source captures.
def _fetch(url: str, kind: RequestKind) -> tuple[FetchRequest, FetchResult]:
    request = FetchRequest("joboko", url, kind)
    return request, FixtureFetcher(FIXTURES).fetch(request, "sample")


# Read expected fields generated independently from the sanitized posting.
def _expected(job_id: str) -> dict:
    path = FIXTURES / "expected" / f"{job_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


# Verify the registry and fail-closed profile together.
def test_seed_requests() -> None:
    profile = load_source_profile(PROFILE)
    adapter = get_adapter("joboko")
    assert isinstance(adapter, JobokoAdapter)
    assert isinstance(adapter, SourceAdapter)
    assert not profile.policy.live_enabled
    assert profile.policy.allowed_domains == ["vn.joboko.com"]
    assert profile.http.request_delay_seconds == 3
    assert profile.budget.max_pages == 3
    assert profile.options["page_param"] == "p"
    assert adapter.seed_requests(profile) == [
        FetchRequest("joboko", LISTING, RequestKind.LISTING, page_no=1)
    ]


# Only numeric detail slugs define identities, retaining leading zeros.
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/viec-lam-software-engineer-xvi0001?src=test", "0001"),
        ("/viec-lam-developer-xvi123/", None),
        ("/viec-lam/tim-kiem", None),
        ("/company/company-123", None),
        ("/viec-lam/job-123x", None),
    ],
)
def test_job_id_from_url(path: str, expected: str | None) -> None:
    assert job_id_from_url("https://vn.joboko.com" + path) == expected


# Build synthetic anchors for malformed and duplicate inputs.
def _anchors(*urls: str) -> bytes:
    return "".join(f'<a href="{url}"></a>' for url in urls).encode()


# All three captured pages have distinct jobs and an explicit forward link.
def test_discover_listing() -> None:
    adapter = JobokoAdapter()
    (request,) = adapter.seed_requests(load_source_profile(PROFILE))
    urls = set()
    for page in range(1, 4):
        result = FixtureFetcher(FIXTURES).fetch(request, "sample")
        assert adapter.check_content(request, result).verdict == ValidationVerdict.OK
        discovery = adapter.discover(request, result)
        assert len(discovery.detail_urls) == 10
        urls.update(discovery.detail_urls)
        assert discovery.stop_reason is None
        assert discovery.next_page == FetchRequest(
            "joboko", LISTING[:-1] + str(page + 1), RequestKind.PAGINATION,
            page_no=page + 1,
        )
        request = discovery.next_page
        assert "page=" not in request.url
    assert len({job_id_from_url(url) for url in urls}) == 30
    for job_id in JOB_IDS:
        assert _expected(job_id)["canonical_url"] in urls


# Only HTTPS detail URLs at the exact survey host are eligible.
def test_clean_listing_links() -> None:
    request, page = _fetch(LISTING, RequestKind.LISTING)
    body = _anchors(
        "/viec-lam-test-xvi007#top",
        "https://vn.joboko.com/viec-lam-test-xvi007",
        "https://www.joboko.com/viec-lam-test-xvi004",
        "http://vn.joboko.com/viec-lam-test-xvi003",
        "/nha-tuyen-dung/company-xvi005",
        "/viec-lam-a/b-xvi006",
        "/viec-lam-test-xvi123/",
        "https://[",
    )
    found = JobokoAdapter().discover(request, replace(page, body=body))
    assert found.detail_urls == ["https://vn.joboko.com/viec-lam-test-xvi007"]


# Distinct slugs must not silently overwrite the same ID.
def test_collision_is_rejected() -> None:
    request, page = _fetch(LISTING, RequestKind.LISTING)
    body = _anchors("/viec-lam-a-xvi01", "/viec-lam-b-xvi01")
    result = replace(page, body=body)
    adapter = JobokoAdapter()
    check = adapter.check_content(request, result)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
    with pytest.raises(ParseError):
        adapter.discover(request, result)


# An empty discovery stops, while missing listing structure fails validation.
def test_empty_listing() -> None:
    request, page = _fetch(LISTING, RequestKind.LISTING)
    empty = replace(page, body=b"<title>Empty</title>")
    adapter = JobokoAdapter()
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
    adapter = JobokoAdapter()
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
    assert [place.raw for place in record.locations] == job["jobLocation"]
    assert record.description == job["description"]
    assert record.jd_completeness == JDCompleteness.SCHEMA_PRESENT
    assert record.date_posted is record.valid_through is None
    assert record.dates_raw == {
        "datePosted": expected["date_posted"],
        "validThrough": expected["valid_through"],
    }
    quantity = job["baseSalary"]["value"]
    assert quantity.get("minValue") == expected["min_raw"]
    assert quantity.get("maxValue") == expected["max_raw"]
    if job_id == "6867299":
        assert record.salary_status == SalaryStatus.NEGOTIABLE
    else:
        assert record.salary_status == SalaryStatus.DISCLOSED
    if job_id in ("6867299", "6883577"):
        assert "minValue" not in quantity and "maxValue" not in quantity
    if job_id == "6866937":
        assert record.period_raw == "YEAR"


# All captured details are valid, so simulate missing markup in memory only.
@pytest.mark.parametrize("body", [b"<title>No job</title>", b""])
def test_missing_posting(body: bytes) -> None:
    request, page = _fetch(_expected(JOB_IDS[0])["canonical_url"], RequestKind.DETAIL)
    result = replace(page, body=body)
    adapter = JobokoAdapter()
    check = adapter.check_content(request, result)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
    with pytest.raises(ParseError):
        adapter.extract(request, result, "raw/key")


# Preserve absence and reject a record without its required title.
def test_missing_fields() -> None:
    request, page = _fetch(_expected(JOB_IDS[0])["canonical_url"], RequestKind.DETAIL)
    adapter = JobokoAdapter()
    (raw,) = adapter.extract(request, page, "raw/key")
    record = adapter.normalize(replace(raw, payload={"title": "Title"}))
    assert record.salary_status == SalaryStatus.UNSPECIFIED
    assert record.salary_raw is record.currency_raw is record.period_raw is None
    assert record.experience_raw is None
    with pytest.raises(NormalizationError):
        adapter.normalize(replace(raw, payload={}))


# Record partial coverage honestly when the listing exceeds the fixture sample.
def test_offline_engine(tmp_path: Path) -> None:
    adapter = get_adapter("joboko")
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
    assert summary.pages_fetched == 3
    assert summary.requests == 33
    assert summary.jobs_extracted == len(JOB_IDS)
    assert summary.errors == 30 - len(JOB_IDS)
    manifest = json.loads(storage.get(summary.manifest_key))
    assert len(manifest["raw_keys"]) == 3 + len(JOB_IDS)
    assert {
        json.loads(storage.get(key))[0]["source_job_id"]
        for key in manifest["extracted_keys"]
    } == set(JOB_IDS)


# Missing or unrelated pagination links must never change the search.
def test_pagination_fallback() -> None:
    request, result = _fetch(LISTING, RequestKind.LISTING)
    request = replace(request, url=LISTING + "&city=hn&page=5")
    body = _anchors("/viec-lam-a-xvi001", "/jobs?ind=888&p=2")
    found = JobokoAdapter().discover(request, replace(result, body=body))
    assert found.next_page.url == "https://vn.joboko.com/jobs?ind=124&city=hn&p=2"


# Fail closed if the wrong parameter is configured.
def test_invalid_page_parameter() -> None:
    profile = load_source_profile(PROFILE)
    profile.options["page_param"] = "page"
    with pytest.raises(ValueError):
        JobokoAdapter().seed_requests(profile)


# Detect identity conflicts between consecutive pages.
def test_collision_across_pages() -> None:
    adapter = JobokoAdapter()
    request, result = _fetch(LISTING, RequestKind.LISTING)
    first = replace(result, body=_anchors("/viec-lam-a-xvi01"))
    second = replace(result, body=_anchors("/viec-lam-b-xvi01"))
    found = adapter.discover(request, first)
    with pytest.raises(ParseError, match="01"):
        adapter.discover(found.next_page, second)


# Stop repeated listings without leaking ID history into a later run.
def test_no_new_jobs() -> None:
    adapter = JobokoAdapter()
    request, result = _fetch(LISTING, RequestKind.LISTING)
    first = adapter.discover(request, result)
    assert first.next_page is not None
    repeated = adapter.discover(first.next_page, result)
    assert repeated.stop_reason == StopReason.NO_NEW_JOBS
    assert not repeated.detail_urls
    assert repeated.next_page is None
    assert adapter.discover(request, replace(result, run_id="another")) == first


# Prefer the observed next link even when its parameter order differs.
def test_forward_link() -> None:
    request, result = _fetch(LISTING, RequestKind.LISTING)
    body = _anchors("/viec-lam-a-xvi001", "/jobs?p=2&ind=124")
    found = JobokoAdapter().discover(request, replace(result, body=body))
    assert found.next_page.url == "https://vn.joboko.com/jobs?p=2&ind=124"


# Invalid page numbers cannot establish successful completion.
@pytest.mark.parametrize("value", ["0", "bad", "1&p=2"])
def test_invalid_page_number(value: str) -> None:
    request, result = _fetch(LISTING, RequestKind.LISTING)
    invalid = replace(request, url=LISTING[:-1] + value)
    check = JobokoAdapter().check_content(invalid, result)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
