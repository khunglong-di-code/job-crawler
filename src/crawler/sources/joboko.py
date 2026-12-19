"""Offline JobOKO HTML discovery and raw JobPosting extraction."""

import json
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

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
from crawler.normalize.html import parse_html
from crawler.normalize.jsonld import extract_jsonld, find_typed, select_by_url
from crawler.normalize.url import canonicalize_url
from crawler.sources.base import NormalizationError, ParseError

_JOB_PATH = re.compile(r"/viec-lam-[^/]+-xvi([0-9]+)")


# Keep leading zeros in the job identity.
def job_id_from_url(url: str) -> str | None:
    """Read the xvi suffix of a relative or same-host detail URL."""
    parts = urlsplit(url)
    if parts.netloc and parts.netloc.lower() != "vn.joboko.com":
        return None
    match = _JOB_PATH.fullmatch(parts.path)
    return match.group(1) if match else None


# Follow only a forward link for the current search, retaining all filters.
def _listing(request: FetchRequest, body: bytes) -> tuple[dict[str, str], str, int]:
    parts = urlsplit(request.url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    pages = [value for key, value in query if key == "p"]
    current = pages[-1] if pages else str(request.page_no or 1)
    try:
        number = int(current)
    except ValueError as exc:
        raise ParseError("invalid JobOKO page number") from exc
    if number < 1 or len(set(pages)) > 1:
        raise ParseError("invalid JobOKO page number")
    filters = [(k, v) for k, v in query if k not in ("p", "page")]
    filters.append(("p", str(number + 1)))
    target = parts._replace(query=urlencode(filters), fragment="").geturl()
    expected = sorted(filters)
    next_url = None
    links: dict[str, str] = {}
    for anchor in parse_html(body).find_all("a", href=True):
        try:
            url = urljoin(request.url, anchor["href"])
            candidate = urlsplit(url)
        except ValueError:
            continue
        if candidate.scheme != "https" or candidate.netloc.lower() != "vn.joboko.com":
            continue
        if candidate.path == parts.path:
            values = parse_qsl(candidate.query, keep_blank_values=True)
            if sorted(values) == expected:
                next_url = candidate._replace(fragment="").geturl()
            continue
        job_id = job_id_from_url(url)
        if job_id is None:
            continue
        clean = canonicalize_url(url)
        if links.setdefault(job_id, clean) != clean:
            raise ParseError(f"Conflicting JobOKO URLs for job {job_id}")
    return links, next_url or target, number + 1


# Implement the source contract without network, state or storage dependencies.
class JobokoAdapter:
    """Read listing anchors and preserve each detail's full JobPosting."""

    source_id = "joboko"

    # Keep job identity history local to the current crawl.
    def __init__(self) -> None:
        self._run_id: str | None = None
        self._seen: dict[str, str] = {}

    # Keep all query parameters in request identity.
    @property
    def drop_params(self) -> list[str]:
        return []

    # Start from the configured listing URLs.
    def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
        if profile.options.get("page_param", "p") != "p":
            raise ValueError("JobOKO requires options.page_param=p")
        self._seen.clear()
        return [
            FetchRequest(self.source_id, url, RequestKind.LISTING, page_no=1)
            for url in profile.seed_urls
        ]

    # Reject missing or ambiguous job data before extraction.
    def check_content(
        self, request: FetchRequest, result: FetchResult
    ) -> ValidationResult:
        if request.kind == RequestKind.DETAIL:
            data = extract_jsonld(result.body)
            jobs = find_typed(data.objects, "JobPosting")
            if select_by_url(jobs, request.url, self.drop_params) is None:
                return ValidationResult(
                    ValidationVerdict.SCHEMA_ERROR,
                    "missing or ambiguous JobPosting",
                    data.warnings,
                )
            return ValidationResult(ValidationVerdict.OK, warnings=data.warnings)
        try:
            links, _, _ = _listing(request, result.body)
        except ParseError as exc:
            return ValidationResult(ValidationVerdict.SCHEMA_ERROR, str(exc))
        if not links:
            return ValidationResult(ValidationVerdict.SCHEMA_ERROR, "invalid listing")
        return ValidationResult(ValidationVerdict.OK)

    # Use the server's page numbers and let the engine enforce its page budget.
    def discover(self, request: FetchRequest, result: FetchResult) -> Discovery:
        links, next_url, next_number = _listing(request, result.body)
        if not links:
            return Discovery(stop_reason=StopReason.EMPTY_PAGE)
        if result.run_id != self._run_id:
            self._seen.clear()
            self._run_id = result.run_id
        for job_id, url in links.items():
            if job_id in self._seen and self._seen[job_id] != url:
                raise ParseError(f"Conflicting JobOKO URLs for job {job_id}")
        new_urls = [url for job_id, url in links.items() if job_id not in self._seen]
        if not new_urls:
            return Discovery(stop_reason=StopReason.NO_NEW_JOBS)
        self._seen.update(links)
        next_page = FetchRequest(
            self.source_id, next_url, RequestKind.PAGINATION, page_no=next_number
        )
        return Discovery(detail_urls=new_urls, next_page=next_page)

    # Extract the entire posting, retaining the exact request and run provenance.
    def extract(
        self, request: FetchRequest, result: FetchResult, raw_key: str
    ) -> list[RawJob]:
        data = extract_jsonld(result.body)
        jobs = find_typed(data.objects, "JobPosting")
        posting = select_by_url(jobs, request.url, self.drop_params)
        if posting is None:
            raise ParseError("missing or ambiguous JobPosting")
        job_id = job_id_from_url(request.url)
        if job_id is None:
            raise ParseError("missing JobOKO job ID")
        return [
            RawJob(
                source=self.source_id,
                run_id=result.run_id,
                fetched_at=result.fetched_at,
                raw_key=raw_key,
                jd_source=JDSource.JSON_LD,
                payload=posting,
                source_job_id=job_id,
                canonical_url=canonicalize_url(request.url, self.drop_params),
                warnings=list(data.warnings),
            )
        ]

    # Keep salary, experience, location and date evidence in source form.
    def normalize(self, raw: RawJob) -> JobRecord:
        job = raw.payload
        title = job.get("title")
        if not isinstance(title, str) or not title.strip():
            raise NormalizationError("title is missing")
        if not raw.source_job_id or not raw.canonical_url:
            raise NormalizationError("job id or URL is missing")

        organization = job.get("hiringOrganization")
        company = organization.get("name") if isinstance(organization, dict) else None
        places = job.get("jobLocation")
        places = places if isinstance(places, list) else [places]
        employment = job.get("employmentType")
        types = employment if isinstance(employment, list) else [employment]
        experience = job.get("experienceRequirements")
        if experience is not None and not isinstance(experience, str):
            experience = json.dumps(experience, ensure_ascii=False, sort_keys=True)
        skills = job.get("skills")
        description = job.get("description")

        # Only label the observed disclosure forms, without interpreting bounds.
        salary = job.get("baseSalary")
        salary = salary if isinstance(salary, dict) else {}
        quantity = salary.get("value")
        quantity = quantity if isinstance(quantity, dict) else {}
        text = quantity.get("value")
        text = text if isinstance(text, str) else None
        status = SalaryStatus.UNSPECIFIED
        if text and text.strip().casefold() == "thỏa thuận":
            status = SalaryStatus.NEGOTIABLE
        elif text and text.strip():
            status = SalaryStatus.DISCLOSED

        try:
            return JobRecord(
                source=raw.source,
                source_job_id=raw.source_job_id,
                canonical_url=raw.canonical_url,
                title=title.strip(),
                run_id=raw.run_id,
                fetched_at=raw.fetched_at,
                raw_key=raw.raw_key,
                jd_source=JDSource.JSON_LD,
                jd_completeness=JDCompleteness.SCHEMA_PRESENT,
                salary_status=status,
                salary_raw=text,
                currency_raw=salary.get("currency"),
                period_raw=quantity.get("unitText"),
                company_name=company if isinstance(company, str) else None,
                locations=[JobLocation(raw=p) for p in places if isinstance(p, dict)],
                employment_types_raw=[t for t in types if isinstance(t, str)],
                experience_raw=experience,
                skills=(
                    [item.strip() for item in skills.split(",") if item.strip()]
                    if isinstance(skills, str)
                    else []
                ),
                dates_raw={
                    key: job[key]
                    for key in ("datePosted", "validThrough")
                    if isinstance(job.get(key), str)
                },
                description=description if isinstance(description, str) else None,
                warnings=list(raw.warnings),
            )
        except ValueError as exc:
            raise NormalizationError(str(exc)) from exc
