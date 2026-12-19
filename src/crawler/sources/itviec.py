"""ITviec source adapter (raw-first, lakehouse style).

Listing pages carry a JSON-LD ItemList; detail pages carry a JSON-LD
JobPosting. The adapter keeps the whole JobPosting as the raw payload and
copies fields into a JobRecord without interpreting them.

The adapter performs no HTTP, database or storage access.
"""

import json
import logging
import re
from urllib.parse import urljoin, urlsplit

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

# Module logger; configured by the entry point.
logger = logging.getLogger(__name__)

BASE_URL = "https://itviec.com"

# Query parameters that only track clicks (from the survey, section 5.1).
DEFAULT_DROP_PARAMS = [
    "lab_feature",
    "track_action",
    "click_source",
    "source",
    "query",
]

# A job detail path: /it-jobs/<slug>-<numeric id>. Skill pages such as
# /it-jobs/python have no numeric suffix and do not match.
_JOB_PATH = re.compile(r"^/it-jobs/[^/]+-(\d+)/?$")
# Warning codes.
NO_JOB_ID = "NO_JOB_ID_IN_URL"


# Return the numeric job id at the end of a job URL, as text ("0039" stays).
def job_id_from_url(url: str) -> str | None:
    match = _JOB_PATH.match(urlsplit(url).path)
    return match.group(1) if match else None


# Adapter for itviec.com.
class ItviecAdapter:
    """Source adapter implementing the SourceAdapter contract for ITviec."""

    source_id = "itviec"

    # drop_params defaults to the tracking parameters seen on ITviec.
    def __init__(self, drop_params: list[str] | None = None) -> None:
        self._drop_params = (
            list(DEFAULT_DROP_PARAMS) if drop_params is None else list(drop_params)
        )

    # Tracking parameters this adapter removes from URLs.
    @property
    def drop_params(self) -> list[str]:
        return list(self._drop_params)

    # First requests of a run: page 1 of the listing for every seed URL.
    def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
        return [
            FetchRequest(self.source_id, url, RequestKind.LISTING, page_no=1)
            for url in profile.seed_urls
        ]

    # Check that the page has the structure this adapter relies on.
    def check_content(
        self, request: FetchRequest, result: FetchResult
    ) -> ValidationResult:
        # Detail pages must contain a JobPosting.
        if request.kind == RequestKind.DETAIL:
            extraction = extract_jsonld(result.body)
            if not find_typed(extraction.objects, "JobPosting"):
                return ValidationResult(
                    ValidationVerdict.SCHEMA_ERROR,
                    "no JobPosting JSON-LD",
                    extraction.warnings,
                )
            return ValidationResult(ValidationVerdict.OK, warnings=extraction.warnings)

        # Listing pages need an ItemList or at least one job link. A page with
        # neither is not treated as "no more jobs": that needs evidence.
        extraction = extract_jsonld(result.body)
        has_list = bool(find_typed(extraction.objects, "ItemList"))
        if not has_list and not self._anchor_urls(result.body):
            return ValidationResult(
                ValidationVerdict.SCHEMA_ERROR,
                "no ItemList and no job links",
                extraction.warnings,
            )
        return ValidationResult(ValidationVerdict.OK, warnings=extraction.warnings)

    # Find job detail URLs and the next listing page.
    def discover(self, request: FetchRequest, result: FetchResult) -> Discovery:
        # Prefer the clean ItemList URLs; fall back to links on the page.
        urls = self._itemlist_urls(result.body) or self._anchor_urls(result.body)
        if not urls:
            return Discovery(stop_reason=StopReason.EMPTY_PAGE)

        # Propose the next page; the engine enforces budgets and stop rules.
        page_no = (request.page_no or 1) + 1
        next_page = FetchRequest(
            self.source_id,
            f"{BASE_URL}/it-jobs?page={page_no}",
            RequestKind.PAGINATION,
            page_no=page_no,
        )
        return Discovery(detail_urls=urls, next_page=next_page)

    # Keep the whole JobPosting as the raw payload.
    def extract(
        self, request: FetchRequest, result: FetchResult, raw_key: str
    ) -> list[RawJob]:
        extraction = extract_jsonld(result.body)
        postings = find_typed(extraction.objects, "JobPosting")
        job = select_by_url(postings, request.url, self._drop_params)
        if job is None:
            raise ParseError(f"no JobPosting found for {request.url}")

        # The id lives only in the URL: identifier is empty on ITviec pages.
        source_job_id = job_id_from_url(request.url.split("?")[0])
        if source_job_id is None:
            raise ParseError(f"no job id in URL {request.url}")

        return [
            RawJob(
                source=self.source_id,
                run_id=result.run_id,
                fetched_at=result.fetched_at,
                raw_key=raw_key,
                jd_source=JDSource.JSON_LD,
                payload=job,
                source_job_id=source_job_id,
                canonical_url=canonicalize_url(request.url, self._drop_params),
                warnings=list(extraction.warnings),
            )
        ]

    # Copy raw fields into a JobRecord without interpreting them.
    def normalize(self, raw: RawJob) -> JobRecord:
        job = raw.payload
        title = job.get("title")
        if not isinstance(title, str) or not title.strip():
            raise NormalizationError("title is missing")
        if not raw.source_job_id or not raw.canonical_url:
            raise NormalizationError("job id or URL is missing")

        warnings = list(raw.warnings)

        # Company name from hiringOrganization (None when absent).
        organization = job.get("hiringOrganization")
        company = organization.get("name") if isinstance(organization, dict) else None

        # One JobLocation per place; the original object is kept in raw.
        places = job.get("jobLocation")
        places = places if isinstance(places, list) else [places]
        locations = [JobLocation(raw=p) for p in places if isinstance(p, dict)]

        # Salary stays raw text; no numbers are parsed or converted.
        salary = job.get("baseSalary")
        quantity = salary.get("value") if isinstance(salary, dict) else None
        quantity = quantity if isinstance(quantity, dict) else {}
        salary_text = quantity.get("value")
        salary_text = salary_text if isinstance(salary_text, str) else None
        status = SalaryStatus.UNSPECIFIED
        if salary_text and salary_text.strip().lower() == "let's discuss":
            status = SalaryStatus.NEGOTIABLE
        elif salary_text and salary_text.strip().lower() != "you'll love it":
            status = SalaryStatus.DISCLOSED

        # Experience as given: text as is, objects as JSON text.
        experience = job.get("experienceRequirements")
        if experience is not None and not isinstance(experience, str):
            experience = json.dumps(experience, ensure_ascii=False, sort_keys=True)

        # Date texts are kept raw; parsing is left to later processing.
        dates_raw = {
            key: job[key]
            for key in ("datePosted", "validThrough")
            if isinstance(job.get(key), str)
        }

        # Skills come as one comma-separated text.
        skills_text = job.get("skills")
        skills = (
            [item.strip() for item in skills_text.split(",") if item.strip()]
            if isinstance(skills_text, str)
            else []
        )

        # employmentType may be one text or a list; keep the texts as given.
        employment = job.get("employmentType")
        employment_list = employment if isinstance(employment, list) else [employment]
        employment_raw = [item for item in employment_list if isinstance(item, str)]

        description = job.get("description")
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
                company_name=company if isinstance(company, str) else None,
                locations=locations,
                salary_raw=salary_text,
                currency_raw=(
                    salary.get("currency") if isinstance(salary, dict) else None
                ),
                period_raw=quantity.get("unitText"),
                employment_types_raw=employment_raw,
                experience_raw=experience,
                skills=skills,
                description=description if isinstance(description, str) else None,
                dates_raw=dates_raw,
                warnings=warnings,
            )
        except ValueError as exc:
            # Model invariants (for example a bad salary range) become one error.
            raise NormalizationError(str(exc)) from exc

    # Job URLs listed in the JSON-LD ItemList, cleaned and without duplicates.
    def _itemlist_urls(self, body: bytes) -> list[str]:
        urls: list[str] = []
        for item_list in find_typed(extract_jsonld(body).objects, "ItemList"):
            elements = item_list.get("itemListElement")
            for element in elements if isinstance(elements, list) else []:
                url = element.get("url") if isinstance(element, dict) else None
                if isinstance(url, str):
                    self._add_url(urls, url)
        return urls

    # Job URLs found in <a href> links, cleaned and without duplicates.
    def _anchor_urls(self, body: bytes) -> list[str]:
        urls: list[str] = []
        soup = parse_html(body)
        for anchor in soup.find_all("a", href=True):
            self._add_url(urls, urljoin(BASE_URL, str(anchor["href"])))
        return urls

    # Add a job URL once; pages that are not job details are ignored.
    def _add_url(self, urls: list[str], url: str) -> None:
        parts = urlsplit(url)
        if parts.hostname not in ("itviec.com", "www.itviec.com"):
            return
        if job_id_from_url(url) is None:
            return
        clean = canonicalize_url(url, self._drop_params)
        if clean not in urls:
            urls.append(clean)
