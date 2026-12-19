"""Offline VietnamWorks search pages with partial descriptions."""

import json
import re
from urllib.parse import urlsplit

from crawler.models import (
    Discovery,
    FetchRequest,
    FetchResult,
    JDCompleteness,
    JDSource,
    JobLocation,
    JobRecord,
    RawJob,
    RequestKind,
    SalaryStatus,
    SourceProfile,
    StopReason,
    ValidationResult,
    ValidationVerdict,
)
from crawler.sources.base import NormalizationError, ParseError


_CONTENT_TYPE = "application/json"


# Use deterministic bytes because the frontier hashes the exact POST body.
def search_request(url: str, body: dict, page: int) -> FetchRequest:
    """Build an independent request, leaving the configured search unchanged."""
    data = json.dumps({**body, "page": page}, sort_keys=True, separators=(",", ":"))
    return FetchRequest(
        "vietnamworks", url, RequestKind.API_PAGE, method="POST",
        headers={"Content-Type": _CONTENT_TYPE},
        body=data.encode("utf-8"), page_no=page,
    )


# Validate both sources of identity before accepting a hit.
def _validate_identity(hit: dict) -> None:
    value = hit.get("jobId")
    url = hit.get("jobUrl")
    if type(value) not in (int, str) or not re.fullmatch("[0-9]+", str(value)):
        raise ParseError("invalid jobId")
    if not isinstance(url, str):
        raise ParseError("missing jobUrl")
    try:
        path = urlsplit(url).path
    except ValueError as exc:
        raise ParseError("invalid jobUrl") from exc
    if not path.endswith(f"-{value}-jv"):
        raise ParseError("jobUrl disagrees with jobId")


# Reject malformed pages instead of interpreting them as an empty terminal page.
def _page(request: FetchRequest, result: FetchResult) -> tuple[list[dict], int]:
    try:
        data = json.loads(result.body)
    except ValueError as exc:
        raise ParseError("invalid search JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("meta"), dict):
        raise ParseError("missing search metadata")
    meta = data["meta"]
    hits = data.get("data")
    pages = meta.get("nbPages")
    if (
        meta.get("code", 200) != 200
        or type(pages) is not int
        or pages < 0
        or type(request.page_no) is not int
        or type(meta.get("page", request.page_no)) is not int
        or meta.get("page", request.page_no) != request.page_no
        or not isinstance(hits, list)
        or (hits and pages == 0)
    ):
        raise ParseError("invalid search page")
    for hit in hits:
        if not isinstance(hit, dict):
            raise ParseError("invalid search hit")
        _validate_identity(hit)
    return hits, pages


# Search responses carry the jobs themselves and never require detail requests.
class VietnamWorksAdapter:
    """Extract search hits without interpreting amounts or source dates."""

    source_id = "vietnamworks"
    api_content_type = _CONTENT_TYPE

    # Preserve all URL parameters as part of request identity.
    @property
    def drop_params(self) -> list[str]:
        return []

    # Always begin at page zero using the configured filter and field list.
    def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
        body = profile.options.get("search_body")
        if not isinstance(body, dict) or not isinstance(
            body.get("retrieveFields"), list
        ):
            raise ValueError("options.search_body requires retrieveFields")
        return [search_request(url, body, 0) for url in profile.seed_urls]

    # Surface source schema problems through the normal validation verdict.
    def check_content(
        self, request: FetchRequest, result: FetchResult
    ) -> ValidationResult:
        try:
            _page(request, result)
        except ParseError as exc:
            return ValidationResult(ValidationVerdict.SCHEMA_ERROR, str(exc))
        return ValidationResult(ValidationVerdict.OK)

    # A short page alone is insufficient evidence of completion.
    def discover(self, request: FetchRequest, result: FetchResult) -> Discovery:
        hits, pages = _page(request, result)
        if not hits:
            return Discovery(stop_reason=StopReason.EMPTY_PAGE)
        assert request.page_no is not None
        page = request.page_no + 1
        if page >= pages:
            return Discovery(stop_reason=StopReason.LAST_PAGE)
        try:
            body = json.loads(request.body or b"")
        except ValueError as exc:
            raise ParseError("invalid search request body") from exc
        if not isinstance(body, dict):
            raise ParseError("missing search request body")
        return Discovery(next_page=search_request(request.url, body, page))

    # Retain the source hit verbatim and refer back to its stored search page.
    def extract(
        self, request: FetchRequest, result: FetchResult, raw_key: str
    ) -> list[RawJob]:
        hits, _ = _page(request, result)
        return [
            RawJob(
                source=self.source_id,
                run_id=result.run_id,
                fetched_at=result.fetched_at,
                raw_key=raw_key,
                jd_source=JDSource.SEARCH_API,
                payload=hit,
                source_job_id=str(hit["jobId"]),
                canonical_url=hit["jobUrl"],
            )
            for hit in hits
        ]

    # Opt into extraction on API pages through the existing extraction contract.
    listing_records = extract

    # Copy raw evidence only, keeping zero amounts and visibility in the hit.
    def normalize(self, raw: RawJob) -> JobRecord:
        hit = raw.payload
        title = hit.get("jobTitle")
        if not isinstance(title, str) or not title.strip():
            raise NormalizationError("missing jobTitle")
        if not raw.source_job_id or not raw.canonical_url:
            raise NormalizationError("missing job identity")
        visible = hit.get("isSalaryVisible")
        status = SalaryStatus.UNSPECIFIED
        if visible is True:
            status = SalaryStatus.DISCLOSED
        elif visible is False:
            status = SalaryStatus.HIDDEN
        places = hit.get("workingLocations")
        return JobRecord(
            source=raw.source,
            source_job_id=raw.source_job_id,
            canonical_url=raw.canonical_url,
            title=title,
            run_id=raw.run_id,
            fetched_at=raw.fetched_at,
            raw_key=raw.raw_key,
            jd_source=JDSource.SEARCH_API,
            jd_completeness=JDCompleteness.PARTIAL,
            salary_status=status,
            salary_raw=hit.get("prettySalary"),
            currency_raw=hit.get("salaryCurrency"),
            company_name=hit.get("companyName"),
            description=hit.get("jobDescription"),
            requirements=hit.get("jobRequirement"),
            locations=[
                JobLocation(raw=place)
                for place in (places if isinstance(places, list) else [])
                if isinstance(place, dict)
            ],
            dates_raw={
                key: value for key, value in hit.items()
                if key.endswith("On") and isinstance(value, str)
            },
            warnings=list(raw.warnings),
        )
