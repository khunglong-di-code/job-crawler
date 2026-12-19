"""Offline search API contract, extraction and engine replay."""

import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from crawler.config import load_source_profile
from crawler.core.engine import Engine
from crawler.core.identity import request_key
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
from crawler.sources.base import NormalizationError, ParseError, SourceAdapter
from crawler.sources.registry import get_adapter
from crawler.sources.vietnamworks import VietnamWorksAdapter, search_request
from crawler.state.db import connect, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.local import LocalStorage

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "configs/sources/vietnamworks.yaml"
FIXTURES = ROOT / "tests/fixtures/vietnamworks"
URL = "https://ms.vietnamworks.com/job-search/v1.0/search"
HEADERS = {"Content-Type": "application/json"}


# Replay isolated end pages without inventing intervening search results.
def _fetch(page: int) -> tuple[FetchRequest, FetchResult]:
    body = load_source_profile(PROFILE).options["search_body"]
    request = search_request(URL, body, page)
    return request, FixtureFetcher(FIXTURES).fetch(request, "sample")


# Verify both the default filter and the exact POST transport contract.
def test_seed_and_increment() -> None:
    adapter = get_adapter("vietnamworks")
    assert isinstance(adapter, VietnamWorksAdapter)
    assert isinstance(adapter, SourceAdapter)
    profile = load_source_profile(PROFILE)
    assert profile.policy.allowed_domains == ["ms.vietnamworks.com"]
    assert not profile.policy.live_enabled
    assert profile.http.request_delay_seconds == 3
    (seed,) = adapter.seed_requests(profile)
    assert seed.url == URL
    body = json.loads(seed.body)
    assert body == profile.options["search_body"]
    assert body["query"] == ""
    assert body["hitsPerPage"] == 50
    assert body["filter"] == [{
        "field": "jobFunction",
        "value": '[{"parentId":5,"childrenIds":[-1]}]',
    }]
    assert {"jobId", "prettySalary", "onlineOn"} <= set(body["retrieveFields"])
    request = seed
    for page in (0, 1):
        assert request.kind == RequestKind.API_PAGE
        assert request.method == "POST"
        assert request.headers == HEADERS
        assert request.page_no == page
        assert json.loads(request.body) == {**body, "page": page}
        result = FixtureFetcher(FIXTURES).fetch(request, "sample")
        discovery = adapter.discover(request, result)
        assert discovery.detail_urls == []
        assert discovery.stop_reason is None
        assert discovery.next_page.url == URL
        assert request_key(discovery.next_page) != request_key(request)
        request = discovery.next_page
    assert json.loads(request.body) == {**body, "page": 2}
    assert profile.options["search_body"]["page"] == 0


# Default searches must omit contact and account fields before transport.
def test_default_body_excludes_contact_and_account_fields() -> None:
    (seed,) = VietnamWorksAdapter().seed_requests(load_source_profile(PROFILE))
    excluded = {"contactName", "emailAddress", "userId", "createdBy"}
    assert excluded.isdisjoint(json.loads(seed.body)["retrieveFields"])


# The configured field list can change independently of the adapter.
def test_configurable_fields() -> None:
    profile = load_source_profile(PROFILE)
    profile.options["search_body"]["retrieveFields"] = ["jobId", "jobUrl"]
    (seed,) = VietnamWorksAdapter().seed_requests(profile)
    assert json.loads(seed.body)["retrieveFields"] == ["jobId", "jobUrl"]
    profile.options.clear()
    with pytest.raises(ValueError):
        VietnamWorksAdapter().seed_requests(profile)


# Verify every retained hit and preserve raw dates and salary visibility.
@pytest.mark.parametrize(("page", "count"), [(0, 4), (1, 3), (10, 4), (11, 0)])
def test_raw_hits(page: int, count: int) -> None:
    adapter = VietnamWorksAdapter()
    request, result = _fetch(page)
    assert adapter.check_content(request, result).verdict == ValidationVerdict.OK
    jobs = adapter.extract(request, result, "raw/key")
    assert len(jobs) == count
    assert [raw.payload for raw in jobs] == json.loads(result.body)["data"]
    for raw in jobs:
        assert isinstance(raw.source_job_id, str)
        path = FIXTURES / "expected" / f"{raw.source_job_id}.json"
        expected = json.loads(path.read_text(encoding="utf-8"))
        record = adapter.normalize(raw)
        assert record.source_job_id == expected["source_job_id"]
        assert record.canonical_url == expected["jobUrl"]
        assert record.title == expected["jobTitle"]
        assert record.company_name == expected["companyName"]
        assert record.raw_key == "raw/key" and record.run_id == "sample"
        assert record.jd_source == raw.jd_source == JDSource.SEARCH_API
        assert record.jd_completeness == JDCompleteness.PARTIAL
        assert record.description == raw.payload["jobDescription"]
        assert record.requirements == raw.payload["jobRequirement"]
        assert len(record.locations) == expected["locations_count"]
        assert [p.raw for p in record.locations] == raw.payload["workingLocations"]
        assert record.salary_raw == expected["prettySalary"]
        assert record.currency_raw == expected["salaryCurrency"]
        assert record.salary_min is record.salary_max is None
        assert raw.payload["salary"] == expected["salary"]
        if expected["isSalaryVisible"]:
            assert record.salary_status == SalaryStatus.DISCLOSED
        else:
            assert record.salary_status == SalaryStatus.HIDDEN
            assert raw.payload["salary"] == 0
        for name in ("approvedOn", "onlineOn"):
            assert record.dates_raw[name] == expected[name]
        assert "datePosted" not in record.dates_raw
        assert record.date_posted is record.approved_at is None


# Bad metadata and malformed hits cannot signal successful completion.
@pytest.mark.parametrize("body", [
    b"", b"[]", b"{}", b'{"meta":{"nbPages":11}}',
    b'{"meta":{"nbPages":true},"data":[]}',
    b'{"meta":{"nbPages":11,"page":1},"data":[]}',
    b'{"meta":{"nbPages":11},"data":[{"jobId":1,"jobUrl":"a-2-jv"}]}',
])
def test_invalid_page(body: bytes) -> None:
    request, result = _fetch(0)
    broken = replace(result, body=body)
    adapter = VietnamWorksAdapter()
    check = adapter.check_content(request, broken)
    assert check.verdict == ValidationVerdict.SCHEMA_ERROR
    with pytest.raises(ParseError):
        adapter.discover(request, broken)


# Preserve string IDs and distinguish absent values from a hidden salary.
def test_missing_fields() -> None:
    request, result = _fetch(0)
    hit = {"jobId": "0001", "jobUrl": "https://www.vietnamworks.com/a-0001-jv"}
    body = json.dumps({"meta": {"nbPages": 1}, "data": [hit]}).encode()
    adapter = VietnamWorksAdapter()
    (raw,) = adapter.extract(request, replace(result, body=body), "raw/key")
    assert raw.source_job_id == "0001"
    with pytest.raises(NormalizationError):
        adapter.normalize(raw)
    record = adapter.normalize(replace(raw, payload={**hit, "jobTitle": "Title"}))
    assert record.salary_status == SalaryStatus.UNSPECIFIED
    assert record.salary_raw is record.description is record.requirements is None
    assert record.dates_raw == {}


# Check the actual request after the engine reconstructs it from SQLite.
class _Replay(FixtureFetcher):
    # Optionally duplicate a hit within and across pages or change its URL.
    def __init__(self, duplicate: bool = False, conflict: bool = False) -> None:
        super().__init__(FIXTURES)
        self.duplicate = duplicate
        self.conflict = conflict

    # Retain real metadata even when simulating duplicate jobs.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        assert request.headers == HEADERS
        assert request.method == "POST" and request.kind == RequestKind.API_PAGE
        result = super().fetch(request, run_id)
        if not self.duplicate:
            return result
        data = json.loads(result.body)
        hit = json.loads(_fetch(0)[1].body)["data"][0]
        if self.conflict and request.page_no == 1:
            hit["jobUrl"] = hit["jobUrl"].replace("/it-", "/other-")
        data["data"].append(hit)
        return replace(result, body=json.dumps(data).encode())


# Use each real terminal page as an isolated seed for engine and manifest checks.
@pytest.mark.parametrize(("page", "reason", "count"), [
    (10, StopReason.LAST_PAGE, 4),
    (11, StopReason.EMPTY_PAGE, 0),
])
def test_terminal_run(
    tmp_path: Path, page: int, reason: StopReason, count: int
) -> None:
    adapter = VietnamWorksAdapter()
    seed, result = _fetch(page)
    discovery = adapter.discover(seed, result)
    assert discovery.next_page is None and discovery.stop_reason == reason
    storage = LocalStorage(tmp_path)
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        engine = Engine(
            load_source_profile(PROFILE), adapter, _Replay(),
            conn, Frontier(conn), storage,
        )
        with patch.object(adapter, "seed_requests", return_value=[seed]):
            summary = engine.run("end")
    assert summary.status == RunStatus.COMPLETE
    assert summary.stop_reason == reason
    assert summary.pages_fetched == summary.requests == 1
    assert summary.jobs_extracted == count and summary.errors == 0
    manifest = json.loads(storage.get(summary.manifest_key))
    assert len(manifest["raw_keys"]) == 1
    assert len(manifest["extracted_keys"]) == int(count > 0)


# Replaying a new run must not retain prior IDs or skip finished API rows.
@pytest.mark.parametrize("conflict", [False, True])
def test_engine_dedup_and_collision(tmp_path: Path, conflict: bool) -> None:
    storage = LocalStorage(tmp_path)
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        engine = Engine(
            load_source_profile(PROFILE), VietnamWorksAdapter(),
            _Replay(duplicate=True, conflict=conflict), conn, Frontier(conn), storage,
        )
        for run in ("first", "second"):
            summary = engine.run(run)
            assert summary.status == RunStatus.INCOMPLETE
            assert summary.requests == 2
            assert summary.errors == int(conflict)
            if not conflict:
                assert summary.stop_reason == StopReason.MAX_PAGES
            manifest = json.loads(storage.get(summary.manifest_key))
            assert len(manifest["raw_keys"]) == 2
            jobs = []
            for key in manifest["extracted_keys"]:
                batch = json.loads(storage.get(key))
                for job in batch:
                    assert job["raw_key"] in manifest["raw_keys"]
                    assert job["run_id"] == run
                    assert job["source_job_id"] == str(job["payload"]["jobId"])
                jobs.extend(batch)
            assert len(jobs) == summary.jobs_extracted == (4 if conflict else 7)
            assert len({job["source_job_id"] for job in jobs}) == len(jobs)


# Bound the default replay to the two consecutive pages available offline.
def test_default_run(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    with closing(connect(":memory:")) as conn:
        init_schema(conn)
        engine = Engine(
            load_source_profile(PROFILE), get_adapter("vietnamworks"),
            FixtureFetcher(FIXTURES), conn, Frontier(conn), storage,
        )
        summary = engine.run("initial")
    assert summary.status == RunStatus.INCOMPLETE
    assert summary.stop_reason == StopReason.MAX_PAGES
    assert summary.requests == summary.pages_fetched == 2
    assert summary.jobs_extracted == 7 and summary.errors == 0
    manifest = json.loads(storage.get(summary.manifest_key))
    assert len(manifest["raw_keys"]) == len(manifest["extracted_keys"]) == 2
    for page in (0, 1):
        request, result = _fetch(page)
        key = request_key(request)
        (path,) = [p for p in manifest["extracted_keys"] if p.endswith(f"{key}.json")]
        batch = json.loads(storage.get(path))
        assert [job["payload"] for job in batch] == json.loads(result.body)["data"]
