"""Contract that every source adapter (ITviec, VietnamWorks, ...) must follow.

An adapter only turns fetched content into typed results. It never sends HTTP
requests, writes to the database or writes to object storage; the engine does
that and calls the adapter in between.

Expected call order inside the engine:

1. seed_requests(profile)        -> first requests of a run
2. fetcher.fetch(request)        -> FetchResult (not the adapter)
3. check_content(request, result) -> is the content usable for this source?
4. discover(request, result)     -> detail URLs and the next page (listing kinds)
5. extract(request, result, raw_key) -> RawJob list (detail / API kinds)
6. normalize(raw)                -> JobRecord
"""

from typing import Protocol, runtime_checkable

from crawler.models import (
    Discovery,
    FetchRequest,
    FetchResult,
    JobRecord,
    RawJob,
    SourceProfile,
    ValidationResult,
)


# Base class for every error an adapter raises on purpose.
class AdapterError(Exception):
    """Base error for source adapters."""


# Raised when content does not have the structure the adapter expects.
class ParseError(AdapterError):
    """Content could not be parsed (e.g. missing or broken JSON-LD).

    Adapters raise this instead of returning an empty result, so a broken
    page is never reported as "no jobs found".
    """


# Raised when a parsed job cannot become a valid JobRecord.
class NormalizationError(AdapterError):
    """A RawJob could not be turned into a valid JobRecord."""


# The interface every source adapter implements (structural typing).
@runtime_checkable
class SourceAdapter(Protocol):
    """Source-specific logic: seeds, content checks, discovery and extraction.

    Implementations must be deterministic and free of I/O side effects so
    they can be tested with offline fixtures only.
    """

    # Must equal SourceProfile.source_id, e.g. "itviec".
    source_id: str

    # Build the first requests of a run from the source profile.
    def seed_requests(self, profile: SourceProfile) -> list[FetchRequest]:
        """Return the starting requests (GET or POST) for one run."""
        ...

    # Decide whether a successful HTTP response contains usable content.
    def check_content(
        self, request: FetchRequest, result: FetchResult
    ) -> ValidationResult:
        """Return a source-specific verdict for an HTTP-OK response.

        The shared response validator has already handled status codes;
        this checks the body, e.g. SCHEMA_ERROR when expected JSON-LD is
        missing, or BLOCKED for a challenge page served with status 200.
        """
        ...

    # Find detail URLs and the next page from a listing or API page.
    def discover(self, request: FetchRequest, result: FetchResult) -> Discovery:
        """Return detail URLs, the next page request and/or a stop reason.

        An empty page must set stop_reason with evidence (e.g. EMPTY_PAGE);
        unexpected structure must raise ParseError.
        """
        ...

    # Turn a detail page or an API page into raw, source-shaped jobs.
    def extract(
        self, request: FetchRequest, result: FetchResult, raw_key: str
    ) -> list[RawJob]:
        """Return one RawJob per job found in the response.

        raw_key is where the engine stored the raw body; it is copied into
        each RawJob for traceability. A list is returned because API pages
        (e.g. VietnamWorks) carry many jobs in one response.
        """
        ...

    # Convert one RawJob into the shared JobRecord format.
    def normalize(self, raw: RawJob) -> JobRecord:
        """Return a validated JobRecord or raise NormalizationError."""
        ...


# Check that an adapter belongs to the profile it is paired with.
def check_adapter_profile(adapter: SourceAdapter, profile: SourceProfile) -> None:
    """Raise ValueError when adapter and profile describe different sources."""
    # Catch wiring mistakes such as running the ITviec adapter with saramin.yaml.
    if adapter.source_id != profile.source_id:
        raise ValueError(
            f"adapter {adapter.source_id!r} does not match "
            f"profile {profile.source_id!r}"
        )
