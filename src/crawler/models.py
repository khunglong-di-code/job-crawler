"""Shared contracts for the crawler; no I/O or crawling logic.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from math import isfinite


# Enumerations

class RequestKind(StrEnum):
    """Identify the role of a request.
    """

    LISTING = "LISTING"
    PAGINATION = "PAGINATION"
    DETAIL = "DETAIL"
    API_PAGE = "API_PAGE"


class ValidationVerdict(StrEnum):
    """Classify a fetch result, not its run's completion.
    """

    OK = "OK"
    BLOCKED = "BLOCKED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    EMPTY = "EMPTY"
    NOT_FOUND = "NOT_FOUND"
    TRANSIENT = "TRANSIENT"
    HTTP_ERROR = "HTTP_ERROR"
    SCHEMA_ERROR = "SCHEMA_ERROR"


class StopReason(StrEnum):
    """Describe why discovery or a run stopped.
    """

    NO_NEXT = "NO_NEXT"
    EMPTY_PAGE = "EMPTY_PAGE"
    LAST_PAGE = "LAST_PAGE"
    CAUGHT_UP = "CAUGHT_UP"
    NO_NEW_JOBS = "NO_NEW_JOBS"
    MAX_PAGES = "MAX_PAGES"
    MAX_REQUESTS = "MAX_REQUESTS"
    MAX_RUNTIME = "MAX_RUNTIME"
    REPEATED_PAGE = "REPEATED_PAGE"
    BLOCKED = "BLOCKED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ERROR = "ERROR"


class RunStatus(StrEnum):
    """Represent persisted crawl-run status.
    """

    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    FAILED = "FAILED"


class TaskStatus(StrEnum):
    """Represent frontier task status.
    """

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class JobLifecycle(StrEnum):
    """Represent a job's lifecycle, independently of task status.
    """

    ACTIVE = "ACTIVE"
    EXPIRED_BY_DATE = "EXPIRED_BY_DATE"
    NOT_FOUND = "NOT_FOUND"
    GONE = "GONE"
    ACCESS_ERROR = "ACCESS_ERROR"
    PARSE_ERROR = "PARSE_ERROR"


class ChangeType(StrEnum):
    """Classify changes determined by the job registry.
    """

    NEW = "NEW"
    CHANGED = "CHANGED"
    UNCHANGED = "UNCHANGED"


class SalaryStatus(StrEnum):
    """Represent disclosure status.
    """

    DISCLOSED = "DISCLOSED"
    NEGOTIABLE = "NEGOTIABLE"
    UNSPECIFIED = "UNSPECIFIED"
    HIDDEN = "HIDDEN"


class SalaryBasis(StrEnum):
    """Represent the gross/net distinction.
    """

    NET = "NET"
    GROSS = "GROSS"
    UNKNOWN = "UNKNOWN"


class SalaryCurrency(StrEnum):
    """Represent supported MVP currencies.
    """

    VND = "VND"
    USD = "USD"


class SalaryPeriod(StrEnum):
    """Preserve the source compensation period.
    """

    MONTH = "MONTH"
    YEAR = "YEAR"


class JDSource(StrEnum):
    """Identify where the job description originates.
    """

    JSON_LD = "jsonld"
    SEARCH_API = "search_api"


class JDCompleteness(StrEnum):
    """Describe available JD evidence without claiming completeness.
    """

    SCHEMA_PRESENT = "schema_present"
    PARTIAL = "partial"


# Small checks for structural invariants 

def _require_text(value: str, name: str) -> None:
    """Reject absent or invalid required strings.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _require_aware(value: datetime, name: str) -> None:
    """Require an explicit timezone for timestamps.
    """
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")


# Fetching and discovery


@dataclass
class FetchRequest:
    """Describe a request; the fetcher performs the transport.
    """

    source: str
    url: str
    kind: RequestKind
    method: str = "GET"
    
    # Each request owns its default headers.
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    
    # Bytes support POST search payloads without lossy decoding.
    body: bytes | None = field(default=None, repr=False)
    page_no: int | None = None

    def __post_init__(self) -> None:
        """Check basic request invariants.
        """
        _require_text(self.source, "source")
        _require_text(self.url, "url")
        if self.method not in ("GET", "POST"):
            raise ValueError("method must be GET or POST")
        if self.body is not None and not isinstance(self.body, bytes):
            raise ValueError("body must be bytes or None")
        if self.page_no is not None and self.page_no < 0:
            raise ValueError("page_no must be non-negative")


@dataclass
class FetchResult:
    """Carry response bytes and execution metadata, even on failure.
    Mang response bytes và metadata thực thi, kể cả khi có lỗi.
    """

    run_id: str
    source: str
    url: str
    method: str
    # None means there was no HTTP response.
    # None nghĩa là không nhận được HTTP response.
    status_code: int | None
    headers: dict[str, str] = field(repr=False)
    body: bytes = field(repr=False)
    elapsed_s: float
    fetched_at: datetime
    error: str | None = None

    def __post_init__(self) -> None:
        _require_aware(self.fetched_at, "fetched_at")
        if not isfinite(self.elapsed_s) or self.elapsed_s < 0:
            raise ValueError("elapsed_s must be finite and non-negative")
        if not isinstance(self.body, bytes):
            raise ValueError("body must be bytes")


@dataclass
class Discovery:
    """Return discovered targets, without deciding whether jobs are new.
    """

    detail_urls: list[str] = field(default_factory=list)
    # A full request supports POST API pagination as well as GET.
    next_page: FetchRequest | None = None
    stop_reason: StopReason | None = None


@dataclass
class ValidationResult:
    """Store a validator decision; the engine decides the next action.
    """

    verdict: ValidationVerdict
    reason: str | None = None
    warnings: list[str] = field(default_factory=list)


# Extraction and normalization


@dataclass
class RawJob:
    """Carry source-specific job data and its raw-object provenance.
    """

    source: str
    run_id: str
    fetched_at: datetime
    raw_key: str
    jd_source: JDSource
    
    # Preserve original fields and their types before normalization.
    payload: dict[str, object] = field(default_factory=dict, repr=False)
    
    # Missing IDs or URLs are representable before validation.
    source_job_id: str | None = None
    canonical_url: str | None = None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        _require_aware(self.fetched_at, "fetched_at")


@dataclass
class JobLocation:
    """Keep original location data beside normalized fields.
    """

    raw: dict[str, object] = field(default_factory=dict)
    city: str | None = None
    district: str | None = None
    address: str | None = None
    country: str | None = None
    postal_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class JobRecord:
    """Represent a normalized job before final registry/publication checks.
    """

    # Stable source-local identity and raw provenance.
    source: str
    source_job_id: str
    canonical_url: str
    title: str
    run_id: str
    fetched_at: datetime
    raw_key: str
    jd_source: JDSource
    jd_completeness: JDCompleteness
    salary_status: SalaryStatus
    salary_basis: SalaryBasis = SalaryBasis.UNKNOWN

    # Company and location may be missing without discarding the job.
    company_name: str | None = None
    locations: list[JobLocation] = field(default_factory=list)

    # Preserve source salary text and nullable normalized values.
    salary_raw: str | None = None
    salary_text: str | None = None
    currency_raw: str | None = None
    period_raw: str | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: SalaryCurrency | None = None
    salary_period: SalaryPeriod | None = None
    salary_provenance: str | None = None

    # Do not infer employment type or seniority from unverified codes.

    employment_types_raw: list[str] = field(default_factory=list)
    employment_types: list[str] = field(default_factory=list)
    experience_months: int | None = None
    experience_raw: str | None = None
    experience_no_requirement: bool = False
    job_level_raw: str | None = None
    job_level: str | None = None
    seniority_from_title: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    description: str | None = field(default=None, repr=False)
    requirements: str | None = field(default=None, repr=False)

    # A date-only value stays a date, not a guessed midnight timestamp.

    date_posted: date | datetime | None = None
    approved_at: date | datetime | None = None
    created_at: date | datetime | None = None
    valid_through: date | datetime | None = None
    dates_raw: dict[str, str] = field(default_factory=dict)

    # The registry sets change_type before final publication.

    change_type: ChangeType | None = None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Check required identity, dates and numeric salary bounds.
        Kiểm tra định danh, ngày giờ và giới hạn lương.
        """
        for name in (
            "source", "source_job_id", "canonical_url", "title",
            "run_id", "raw_key",
        ):
            _require_text(getattr(self, name), name)
        _require_aware(self.fetched_at, "fetched_at")
        for name in ("date_posted", "approved_at", "created_at", "valid_through"):
            value = getattr(self, name)
            if isinstance(value, datetime):
                _require_aware(value, name)
            elif value is not None and not isinstance(value, date):
                raise ValueError(f"{name} must be a date, datetime or None")
        for name in ("salary_min", "salary_max"):
            amount = getattr(self, name)
            if amount is not None and (
                not isinstance(amount, Decimal)
                or not amount.is_finite()
                or amount <= 0
            ):
                raise ValueError(f"{name} must be a positive finite Decimal")
        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_min > self.salary_max
        ):
            raise ValueError("salary_min must not exceed salary_max")
        if self.salary_status == SalaryStatus.HIDDEN and any(
            value is not None
            for value in (self.salary_min, self.salary_max, self.salary_currency)
        ):
            raise ValueError("hidden salary must not expose normalized amounts")
        if self.experience_months is not None and self.experience_months < 0:
            raise ValueError("experience_months must be non-negative")
        if self.experience_no_requirement and self.experience_months is not None:
            raise ValueError("no-requirement experience must not have months")


# Run state / Trạng thái lần chạy.


@dataclass
class CrawlRun:
    """Carry run identity and counters; repositories own state transitions.

    """

    run_id: str
    source: str
    # Calendar date of the run in the configured business timezone.

    logical_date: date
    started_at: datetime
    status: RunStatus = RunStatus.RUNNING
    stop_reason: StopReason | None = None
    finished_at: datetime | None = None
    pages_fetched: int = 0
    jobs_seen: int = 0
    jobs_new: int = 0
    jobs_changed: int = 0
    errors: int = 0

    def __post_init__(self) -> None:
        _require_text(self.run_id, "run_id")
        _require_text(self.source, "source")
        _require_aware(self.started_at, "started_at")
        if self.finished_at is not None:
            _require_aware(self.finished_at, "finished_at")
            if self.finished_at < self.started_at:
                raise ValueError("finished_at must not precede started_at")


# Source configuration
# These classes do not read YAML or grant network access.


@dataclass
class AccessPolicy:
    """Default to disabled live access.
    Mặc định tắt truy cập website thật.
    """

    live_enabled: bool = False
    allowed_domains: list[str] = field(default_factory=list)


@dataclass
class HttpConfig:
    """Hold transport settings; enforcement belongs to the fetcher.
    Chứa cấu hình HTTP; Fetcher thực thi các giới hạn này.
    """

    connect_timeout_seconds: float = 10
    read_timeout_seconds: float = 20
    max_attempts: int = 3
    request_delay_seconds: float = 3


@dataclass
class CrawlBudget:
    """Hold bounded-run settings; the engine enforces them.
    Chứa giới hạn run; Engine chịu trách nhiệm thực thi.
    """

    max_pages: int = 40
    max_requests: int = 300
    max_runtime_seconds: int = 1800
    stop_after_old_pages: int = 0


@dataclass
class UrlNormalizeConfig:
    """List parameters explicitly approved for removal.
    Liệt kê các query parameter được phép loại bỏ.
    """

    drop_params: list[str] = field(default_factory=list)


@dataclass
class SourceProfile:
    """Represent a source's typed configuration after YAML loading.
    Biểu diễn cấu hình nguồn có kiểu sau khi đọc YAML.
    """

    source_id: str
    base_url: str
    enabled: bool = True
    seed_urls: list[str] = field(default_factory=list)
    policy: AccessPolicy = field(default_factory=AccessPolicy)
    http: HttpConfig = field(default_factory=HttpConfig)
    budget: CrawlBudget = field(default_factory=CrawlBudget)
    url_normalize: UrlNormalizeConfig = field(default_factory=UrlNormalizeConfig)
    detail_refresh_days: int = 7
    # Adapter-specific settings, e.g. a POST seed payload.
    # Cấu hình riêng của adapter, ví dụ payload POST của seed.
    options: dict[str, object] = field(default_factory=dict, repr=False)
