"""Run engine: ties adapter, fetcher, frontier and storage into one crawl run.

The engine knows no source and does no network I/O itself. Everything it
needs is passed in, so a whole run can be tested offline.
"""

import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from crawler.core.manifest import build_manifest, write_manifest
from crawler.core.validator import validate_response
from crawler.fetchers.base import (
    AccessDeniedError,
    AgentUnavailableError,
    Fetcher,
    FetcherError,
)
from crawler.models import (
    FetchRequest,
    FetchResult,
    RawJob,
    RequestKind,
    RunStatus,
    SourceProfile,
    StopReason,
    ValidationVerdict,
)
from crawler.sources.base import AdapterError, ParseError, SourceAdapter
from crawler.state.db import finish_run, start_run
from crawler.state.frontier import Frontier
from crawler.storage.base import Storage
from crawler.storage.keys import extracted_key, raw_key

# Module logger; configured by the entry point.
logger = logging.getLogger(__name__)

# A clean run may finish at the source boundary or the incremental cutoff.
_NATURAL_END = {
    StopReason.NO_NEXT,
    StopReason.CAUGHT_UP,
    StopReason.EMPTY_PAGE,
    StopReason.LAST_PAGE,
}


# Result of one run, also written to the runs table.
@dataclass
class RunSummary:
    run_id: str
    status: RunStatus = RunStatus.RUNNING
    stop_reason: StopReason = StopReason.NO_NEXT
    requests: int = 0
    pages_fetched: int = 0
    jobs_extracted: int = 0
    errors: int = 0
    # Internal flags used while the run is in progress.
    consecutive_old_pages: int = 0
    hit_page_limit: bool = False
    failed: bool = False
    last_discovery_stop: StopReason | None = None
    manifest_key: str | None = None


# Orchestrates one crawl run for one source.
class Engine:
    """Fetch, validate, store, discover and extract within budget limits."""

    # Inject the source, transport, persistence and clock for a crawl.
    def __init__(
        self,
        profile: SourceProfile,
        adapter: SourceAdapter,
        fetcher: Fetcher,
        conn: sqlite3.Connection,
        frontier: Frontier,
        storage: Storage,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._profile = profile
        self._adapter = adapter
        self._fetcher = fetcher
        self._conn = conn
        self._frontier = frontier
        self._storage = storage
        self._now = now
        self._listing_records = getattr(adapter, "listing_records", None)
        self._job_urls: dict[tuple[str, str], str] = {}

    # Run until the queue is empty, a limit is hit or the source blocks us.
    def run(self, run_id: str) -> RunSummary:
        source = self._profile.source_id
        budget = self._profile.budget
        summary = RunSummary(run_id)
        self._job_urls.clear()
        started = self._now()
        start_run(self._conn, run_id, source, started)

        try:
            # Resume after a crash and re-crawl listing pages for this run.
            self._frontier.recover_stale(started)
            kinds = [RequestKind.LISTING]
            if not budget.stop_after_old_pages or self._listing_records is not None:
                kinds.append(RequestKind.PAGINATION)
            if self._listing_records is not None:
                kinds.append(RequestKind.API_PAGE)
            self._frontier.reset_done(source, kinds, started)
            for seed in self._adapter.seed_requests(self._profile):
                self._frontier.enqueue(seed, started, run_id)

            stop: StopReason | None = None
            while stop is None:
                current = self._now()
                # Budget checks come before taking more work.
                if (current - started).total_seconds() >= budget.max_runtime_seconds:
                    stop = StopReason.MAX_RUNTIME
                    break
                if summary.requests >= budget.max_requests:
                    stop = StopReason.MAX_REQUESTS
                    break
                row = self._frontier.claim_next(source, current)
                if row is None:
                    break
                summary.requests += 1
                stop = self._process(row, run_id, summary)
        except BaseException:
            # Never leave a run marked as running after an unexpected error.
            finish_run(
                self._conn, run_id, str(RunStatus.FAILED), self._now(),
                str(StopReason.ERROR),
            )
            raise

        self._finish(summary, stop)
        self._publish_manifest(summary, started)
        return summary

    # Decide the final reason and status, then record them.
    def _finish(self, summary: RunSummary, stop: StopReason | None) -> None:
        if summary.failed:
            reason, status = StopReason.ERROR, RunStatus.FAILED
        elif stop is not None:
            reason, status = stop, RunStatus.INCOMPLETE
        elif summary.hit_page_limit:
            reason, status = StopReason.MAX_PAGES, RunStatus.INCOMPLETE
        else:
            reason = summary.last_discovery_stop or StopReason.NO_NEXT
            counts = self._frontier.counts(self._profile.source_id)
            waiting = counts.get("pending", 0) + counts.get("in_progress", 0)
            clean = (
                reason in _NATURAL_END and summary.errors == 0 and waiting == 0
            )
            status = RunStatus.COMPLETE if clean else RunStatus.INCOMPLETE

        summary.status, summary.stop_reason = status, reason
        finish_run(
            self._conn, summary.run_id, str(status), self._now(), str(reason)
        )

    # Write the manifest last, when every output of the run is already stored.
    def _publish_manifest(self, summary: RunSummary, started: datetime) -> None:
        source = self._profile.source_id
        manifest = build_manifest(
            run_id=summary.run_id,
            source=source,
            status=str(summary.status),
            stop_reason=str(summary.stop_reason),
            started_at=started,
            finished_at=self._now(),
            requests=summary.requests,
            pages_fetched=summary.pages_fetched,
            jobs_extracted=summary.jobs_extracted,
            errors=summary.errors,
            frontier_counts=self._frontier.counts(source),
            storage=self._storage,
        )
        summary.manifest_key = write_manifest(
            self._storage, source, started, manifest
        )

    # Handle one claimed request; return a reason to stop the whole run.
    def _process(
        self, row: sqlite3.Row, run_id: str, summary: RunSummary
    ) -> StopReason | None:
        key = row["request_key"]
        request = FetchRequest(
            row["source"],
            row["url"],
            RequestKind(row["kind"]),
            method=row["method"],
            body=row["body"],
            page_no=row["page_no"],
        )

        # The frontier persists POST bytes but intentionally omits headers.
        if request.kind == RequestKind.API_PAGE and self._listing_records is not None:
            content_type = getattr(self._adapter, "api_content_type", None)
            if content_type and request.method == "POST":
                request.headers["Content-Type"] = content_type

        # Transport: policy denials end the run, other failures only this row.
        try:
            result = self._fetcher.fetch(request, run_id)
        except AgentUnavailableError:
            # An agent outage must not exhaust the source request's attempts.
            self._frontier.release(key, self._now())
            summary.errors += 1
            summary.failed = True
            return StopReason.ERROR
        except AccessDeniedError as exc:
            self._dead(key, str(exc), summary)
            summary.failed = True
            return StopReason.ERROR
        except FetcherError as exc:
            self._dead(key, str(exc), summary)
            return None

        # Generic checks first, then the source's own structure checks.
        check = validate_response(result)
        if check.verdict == ValidationVerdict.OK:
            check = self._adapter.check_content(request, result)
        reason = check.reason or str(check.verdict)

        # Keep the raw body for pages we could read, even if the structure is off.
        stored_key = raw_key(request.source, self._now(), run_id, key)
        if check.verdict in (ValidationVerdict.OK, ValidationVerdict.SCHEMA_ERROR):
            self._storage.put(stored_key, result.body)

        verdict = check.verdict
        if verdict == ValidationVerdict.OK:
            return self._handle_ok(request, result, key, stored_key, run_id, summary)

        # Blocks and login walls: stop, never push through.
        if verdict in (ValidationVerdict.BLOCKED, ValidationVerdict.AUTH_REQUIRED):
            self._dead(key, reason, summary)
            if verdict == ValidationVerdict.BLOCKED:
                return StopReason.BLOCKED
            return StopReason.AUTH_REQUIRED

        # Temporary problems are retried later with backoff.
        if verdict in (ValidationVerdict.TRANSIENT, ValidationVerdict.HTTP_ERROR):
            outcome = self._frontier.mark_failed(key, reason, True, self._now())
            if outcome == "dead":
                summary.errors += 1
            return None

        # NOT_FOUND, EMPTY and SCHEMA_ERROR will not fix themselves.
        self._dead(key, reason, summary)
        return None

    # Process a response that passed all checks.
    def _handle_ok(
        self,
        request: FetchRequest,
        result: FetchResult,
        key: str,
        stored_key: str,
        run_id: str,
        summary: RunSummary,
    ) -> StopReason | None:
        try:
            api = request.kind == RequestKind.API_PAGE
            if request.kind == RequestKind.DETAIL or (
                api and self._listing_records is not None
            ):
                self._extract(request, result, key, stored_key, run_id, summary)
            if request.kind != RequestKind.DETAIL:
                self._discover(request, result, run_id, summary)
        except AdapterError as exc:
            self._dead(key, str(exc), summary)
            return None
        self._frontier.mark_done(key, self._now())
        return None

    # Listing page: queue the job URLs and the next page (within max_pages).
    def _discover(
        self, request: FetchRequest, result: FetchResult, run_id: str,
        summary: RunSummary,
    ) -> None:
        discovery = self._adapter.discover(request, result)
        summary.pages_fetched += 1
        now = self._now()

        details = [
            FetchRequest(request.source, url, RequestKind.DETAIL)
            for url in discovery.detail_urls
        ]
        # API pages carry their own records and have no detail history to compare.
        threshold = self._profile.budget.stop_after_old_pages
        incremental = threshold > 0 and request.kind != RequestKind.API_PAGE
        if incremental:
            known = self._frontier.count_done(details)
            if details and known == len(details):
                summary.consecutive_old_pages += 1
            else:
                summary.consecutive_old_pages = 0
            if summary.consecutive_old_pages >= threshold:
                summary.last_discovery_stop = StopReason.CAUGHT_UP
                return

        for detail in details:
            self._frontier.enqueue(detail, now, run_id)

        if discovery.stop_reason is not None:
            summary.last_discovery_stop = discovery.stop_reason
        if discovery.next_page is not None:
            # The page budget limits only listing pages, never detail pages.
            if summary.pages_fetched < self._profile.budget.max_pages:
                if incremental:
                    self._frontier.enqueue_page(discovery.next_page, now, run_id)
                else:
                    self._frontier.enqueue(discovery.next_page, now, run_id)
            else:
                summary.hit_page_limit = True

    # Validate the entire batch before publishing any part of a conflicting page.
    def _unique_jobs(self, jobs: list[RawJob]) -> list[RawJob]:
        fresh: dict[tuple[str, str], RawJob] = {}
        for job in jobs:
            if not job.source_job_id or not job.canonical_url:
                raise ParseError("missing API job identity")
            identity = (job.source, job.source_job_id)
            previous = self._job_urls.get(identity)
            if identity in fresh:
                previous = fresh[identity].canonical_url
            if previous is None:
                fresh[identity] = job
            elif previous != job.canonical_url:
                raise ParseError(f"conflicting URLs for job {job.source_job_id}")
        return list(fresh.values())

    # Store the jobs of one detail or listing request under its normal key.
    def _extract(
        self,
        request: FetchRequest,
        result: FetchResult,
        key: str,
        stored_key: str,
        run_id: str,
        summary: RunSummary,
    ) -> None:
        if request.kind == RequestKind.API_PAGE:
            jobs = self._listing_records(request, result, stored_key)
            raw_jobs = self._unique_jobs(jobs)
            if not raw_jobs:
                return
        else:
            raw_jobs = self._adapter.extract(request, result, stored_key)
        document = [
            {
                "source": job.source,
                "run_id": job.run_id,
                "fetched_at": job.fetched_at.isoformat(),
                "raw_key": job.raw_key,
                "jd_source": str(job.jd_source),
                "source_job_id": job.source_job_id,
                "canonical_url": job.canonical_url,
                "warnings": job.warnings,
                "payload": job.payload,
            }
            for job in raw_jobs
        ]
        out_key = extracted_key(request.source, self._now(), run_id, key)
        data = json.dumps(document, ensure_ascii=False, default=str).encode("utf-8")
        self._storage.put(out_key, data)
        if request.kind == RequestKind.API_PAGE:
            for job in raw_jobs:
                self._job_urls[(job.source, job.source_job_id)] = job.canonical_url
        summary.jobs_extracted += len(raw_jobs)

    # Give up on a request for good and count the error.
    def _dead(self, key: str, error: str, summary: RunSummary) -> None:
        self._frontier.mark_failed(key, error, False, self._now())
        summary.errors += 1
        logger.warning("request %s failed: %s", key[:12], error)
