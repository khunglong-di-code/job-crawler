"""Offline Saramin HTML discovery and raw JobPosting extraction."""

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

_JOB_PATH = re.compile(r"/viec-lam/[^/]+-([0-9]+)/?")
_DROP_PARAMS = ["src", "medium"]


# Keep the slug suffix as text, independently of the JSON-LD identifier.
def job_id_from_url(url: str) -> str | None:
    """Return the numeric suffix of a Saramin detail path."""
    match = _JOB_PATH.fullmatch(urlsplit(url).path)
    return match.group(1) if match else None


# Extract just the observed pagination object and URL fields from a Next.js chunk.
def listing_fields(script: str) -> tuple[dict[str, int], list[str]] | None:
    """Ignore unrelated scripts, including other groups of recommended jobs."""
    if "current_page" not in script and "last_page" not in script:
        return None
    text = script.replace(r'\"', '"')
    match = re.search(r'"meta"\s*:\s*(\{[^{}]*\})', text)
    if not match:
        return None
    try:
        meta = json.loads(match[1])
    except json.JSONDecodeError as exc:
        raise ParseError("invalid Saramin pagination metadata") from exc
    for field in ("current_page", "last_page"):
        value = meta.get(field)
        if type(value) is not int or value < 1:
            raise ParseError(f"invalid Saramin {field}")
    urls = re.findall(r'"detail_url"\s*:\s*"([^"]+)"', text)
    return meta, urls


# Restrict discovery to the script with pagination evidence.
def _listing(
    request: FetchRequest, body: bytes
) -> tuple[dict[str, str], dict[str, int] | None]:
    fields = None
    for script in parse_html(body).find_all("script"):
        candidate = listing_fields(script.string or "")
        if candidate is not None:
            if fields is not None:
                raise ParseError("ambiguous Saramin pagination metadata")
            fields = candidate
    if fields is None:
        return {}, None
    meta, urls = fields
    links: dict[str, str] = {}
    for href in urls:
        url = urljoin(request.url, href)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc.lower() != "saramin.vn":
            continue
        job_id = job_id_from_url(url)
        if job_id is None:
            continue
        clean = canonicalize_url(url, _DROP_PARAMS)
        if links.setdefault(job_id, clean) != clean:
            raise ParseError(f"Conflicting Saramin URLs for job {job_id}")
    return links, meta


# Implement the source contract without network, state or storage dependencies.
class SaraminAdapter:
    """Read listing metadata and preserve each detail's full JobPosting."""

    source_id = "saramin"

    # Keep job identity history local to the current crawl.
    def __init__(self) -> None:
        self._page_param = "page"
        self._run_id: str | None = None
        self._seen: dict[str, str] = {}

    # Use the same tracking exclusions for discovery and request identity.
    @property
    def drop_params(self) -> list[str]:
        return list(_DROP_PARAMS)

    # Start from the configured listing URLs.
    def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
        parameter = profile.options.get("page_param", "page")
        if not isinstance(parameter, str) or not parameter.strip():
            raise ValueError("options.page_param must be a non-empty string")
        self._page_param = parameter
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
            links, meta = _listing(request, result.body)
        except ParseError as exc:
            return ValidationResult(ValidationVerdict.SCHEMA_ERROR, str(exc))
        if meta is None or (not links and meta.get("total") != 0):
            return ValidationResult(ValidationVerdict.SCHEMA_ERROR, "invalid listing")
        return ValidationResult(ValidationVerdict.OK)

    # Use the server's page numbers and let the engine enforce its page budget.
    def discover(self, request: FetchRequest, result: FetchResult) -> Discovery:
        links, meta = _listing(request, result.body)
        if not links or meta is None:
            return Discovery(stop_reason=StopReason.EMPTY_PAGE)
        if result.run_id != self._run_id:
            self._seen.clear()
            self._run_id = result.run_id
        for job_id, url in links.items():
            if job_id in self._seen and self._seen[job_id] != url:
                raise ParseError(f"Conflicting Saramin URLs for job {job_id}")
        new_urls = [url for job_id, url in links.items() if job_id not in self._seen]
        if not new_urls:
            return Discovery(stop_reason=StopReason.NO_NEW_JOBS)
        self._seen.update(links)
        current = meta["current_page"]
        if current >= meta["last_page"]:
            return Discovery(detail_urls=new_urls, stop_reason=StopReason.LAST_PAGE)

        # Keep filters and replace any previous occurrence of the page parameter.
        parts = urlsplit(request.url)
        query = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != self._page_param
        ]
        query.append((self._page_param, str(current + 1)))
        next_url = parts._replace(query=urlencode(query), fragment="").geturl()
        next_page = FetchRequest(
            self.source_id, next_url, RequestKind.PAGINATION, page_no=current + 1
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
            raise ParseError("missing Saramin job ID")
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
        if text and text.strip().casefold() == "negotiable":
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
