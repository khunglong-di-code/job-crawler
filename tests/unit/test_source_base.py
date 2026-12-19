"""Offline tests for the SourceAdapter contract, using a tiny fake adapter."""

from datetime import datetime, timezone

import pytest

from crawler.models import (
    Discovery,
    FetchRequest,
    FetchResult,
    JDCompleteness,
    JDSource,
    JobRecord,
    RawJob,
    RequestKind,
    SalaryStatus,
    SourceProfile,
    StopReason,
    ValidationResult,
    ValidationVerdict,
    AccessPolicy,
)
from crawler.sources.base import (
    AdapterError,
    NormalizationError,
    ParseError,
    SourceAdapter,
    check_adapter_profile,
)

# Fixed timestamp keeps results reproducible.
NOW = datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc)

# Profile used by every test.
PROFILE = SourceProfile(
    source_id="fake",
    base_url="https://example.com",
    seed_urls=["https://example.com/jobs"],
    policy=AccessPolicy(allowed_domains=["example.com"]),
)


# Minimal adapter for a made-up source.
# Listing body: one job id per line. Detail body: "<id>|<title>".
class FakeAdapter:
    source_id = "fake"

    # One GET listing request per seed URL, starting at page 1.
    def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
        return [
            FetchRequest(self.source_id, url, RequestKind.LISTING, page_no=1)
            for url in profile.seed_urls
        ]

    # A body containing "challenge" is treated as a block page.
    def check_content(
        self, request: FetchRequest, result: FetchResult
    ) -> ValidationResult:
        if b"challenge" in result.body:
            return ValidationResult(ValidationVerdict.BLOCKED, "challenge page")
        return ValidationResult(ValidationVerdict.OK)

    # Read job ids from the listing; stop with evidence when the page is empty.
    def discover(self, request: FetchRequest, result: FetchResult) -> Discovery:
        # Split the body into non-empty lines.
        ids = [line for line in result.body.decode().splitlines() if line]
        if not ids:
            return Discovery(stop_reason=StopReason.EMPTY_PAGE)

        # Detail URLs keep ids as strings (leading zeros preserved).
        detail_urls = [f"https://example.com/jobs/{job_id}" for job_id in ids]

        # Next page uses the same URL with page_no + 1.
        page_no = (request.page_no or 1) + 1
        next_page = FetchRequest(
            self.source_id,
            f"https://example.com/jobs?page={page_no}",
            RequestKind.PAGINATION,
            page_no=page_no,
        )
        return Discovery(detail_urls=detail_urls, next_page=next_page)

    # Parse "<id>|<title>"; anything else is a ParseError, never [].
    def extract(
        self, request: FetchRequest, result: FetchResult, raw_key: str
    ) -> list[RawJob]:
        text = result.body.decode()
        if "|" not in text:
            raise ParseError(f"unexpected detail body at {result.url}")

        # Keep the original fields in payload before normalization.
        job_id, title = text.split("|", 1)
        return [
            RawJob(
                source=self.source_id,
                run_id=result.run_id,
                fetched_at=result.fetched_at,
                raw_key=raw_key,
                jd_source=JDSource.JSON_LD,
                payload={"id": job_id, "title": title},
                source_job_id=job_id,
                canonical_url=result.url,
            )
        ]

    # Build a JobRecord; a missing title becomes a NormalizationError.
    def normalize(self, raw: RawJob) -> JobRecord:
        title = raw.payload.get("title")
        if not isinstance(title, str) or not title.strip():
            raise NormalizationError("title is missing")
        return JobRecord(
            source=raw.source,
            source_job_id=raw.source_job_id or "",
            canonical_url=raw.canonical_url or "",
            title=title,
            run_id=raw.run_id,
            fetched_at=raw.fetched_at,
            raw_key=raw.raw_key,
            jd_source=raw.jd_source,
            jd_completeness=JDCompleteness.SCHEMA_PRESENT,
            salary_status=SalaryStatus.UNSPECIFIED,
        )


# Build a successful FetchResult with the given URL and body.
def make_result(url: str, body: bytes) -> FetchResult:
    return FetchResult(
        run_id="run-1",
        source="fake",
        url=url,
        method="GET",
        status_code=200,
        headers={},
        body=body,
        elapsed_s=0.1,
        fetched_at=NOW,
    )


# ---------------------------------------------------------------------------
# Interface shape
# ---------------------------------------------------------------------------


# A class with all methods satisfies the Protocol without inheriting from it.
def test_fake_adapter_satisfies_protocol() -> None:
    assert isinstance(FakeAdapter(), SourceAdapter)


# A class missing methods is not a SourceAdapter.
def test_incomplete_class_is_not_an_adapter() -> None:
    # Only one of the required members.
    class Incomplete:
        source_id = "x"

        def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
            return []

    assert not isinstance(Incomplete(), SourceAdapter)


# Specific adapter errors can be caught through the shared base class.
def test_error_hierarchy() -> None:
    assert issubclass(ParseError, AdapterError)
    assert issubclass(NormalizationError, AdapterError)


# ---------------------------------------------------------------------------
# Wiring check
# ---------------------------------------------------------------------------


# Matching adapter and profile pass silently.
def test_check_adapter_profile_accepts_match() -> None:
    check_adapter_profile(FakeAdapter(), PROFILE)


# An adapter paired with another source's profile is rejected.
def test_check_adapter_profile_rejects_mismatch() -> None:
    other = SourceProfile(
        source_id="other",
        base_url="https://example.com",
        policy=AccessPolicy(allowed_domains=["example.com"]),
    )
    with pytest.raises(ValueError, match="does not match"):
        check_adapter_profile(FakeAdapter(), other)


# ---------------------------------------------------------------------------
# End-to-end contract with the fake adapter (no network, no storage)
# ---------------------------------------------------------------------------


# seed -> discover -> extract -> normalize, the order the engine will use.
def test_full_flow_from_seed_to_job_record() -> None:
    adapter = FakeAdapter()

    # 1. Seeds come from the profile.
    [seed] = adapter.seed_requests(PROFILE)
    assert seed.kind == RequestKind.LISTING
    assert seed.page_no == 1

    # 2. Listing page gives detail URLs and the next page.
    listing = make_result(seed.url, b"0039\n0540\n")
    assert adapter.check_content(seed, listing).verdict == ValidationVerdict.OK
    discovery = adapter.discover(seed, listing)
    assert discovery.detail_urls == [
        "https://example.com/jobs/0039",
        "https://example.com/jobs/0540",
    ]
    assert discovery.next_page is not None
    assert discovery.next_page.page_no == 2

    # 3. Detail page gives a RawJob that keeps raw_key for traceability.
    detail_request = FetchRequest(
        "fake", discovery.detail_urls[0], RequestKind.DETAIL
    )
    detail = make_result(detail_request.url, b"0039|Data Engineer")
    [raw] = adapter.extract(detail_request, detail, raw_key="raw/fake/0039.html")
    assert raw.source_job_id == "0039"
    assert raw.raw_key == "raw/fake/0039.html"

    # 4. Normalization produces a valid JobRecord.
    record = adapter.normalize(raw)
    assert record.source_job_id == "0039"
    assert record.title == "Data Engineer"


# An empty listing stops with a reason instead of silently returning nothing.
def test_empty_listing_has_stop_reason() -> None:
    adapter = FakeAdapter()
    [seed] = adapter.seed_requests(PROFILE)

    discovery = adapter.discover(seed, make_result(seed.url, b""))

    assert discovery.detail_urls == []
    assert discovery.next_page is None
    assert discovery.stop_reason == StopReason.EMPTY_PAGE


# A block page served with HTTP 200 is caught by check_content.
def test_challenge_page_is_blocked() -> None:
    adapter = FakeAdapter()
    [seed] = adapter.seed_requests(PROFILE)

    verdict = adapter.check_content(seed, make_result(seed.url, b"challenge"))

    assert verdict.verdict == ValidationVerdict.BLOCKED


# Broken detail content raises ParseError rather than returning [].
def test_broken_detail_raises_parse_error() -> None:
    adapter = FakeAdapter()
    request = FetchRequest("fake", "https://example.com/jobs/1", RequestKind.DETAIL)

    with pytest.raises(ParseError):
        adapter.extract(request, make_result(request.url, b"garbage"), "raw/x")


# A RawJob without a title cannot be normalized.
def test_missing_title_raises_normalization_error() -> None:
    raw = RawJob(
        source="fake",
        run_id="run-1",
        fetched_at=NOW,
        raw_key="raw/x",
        jd_source=JDSource.JSON_LD,
        payload={"id": "1"},
        source_job_id="1",
        canonical_url="https://example.com/jobs/1",
    )

    with pytest.raises(NormalizationError):
        FakeAdapter().normalize(raw)
