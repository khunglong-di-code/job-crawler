"""Live HTTP fetcher built on requests, with policy, rate limit and retry.
 
This is the single place where retries happen. Callers (frontier, engine)
must not retry again, to avoid multiplying attempts.
"""
 
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
 
import requests
 
from crawler.fetchers.base import AccessDeniedError, FetcherError
from crawler.models import AccessPolicy, FetchRequest, FetchResult, HttpConfig
from crawler.normalize.url import is_allowed_url
 
# Module logger. Never log headers, cookies or bodies here.
logger = logging.getLogger(__name__)
 
 
# Fetcher for real websites; refuses to run unless policy allows it.
class RequestsFetcher:
    """Send requests one at a time, politely, with bounded retries."""
 
    # Dependencies are injected so tests need no network and no real waiting.
    def __init__(
        self,
        session: requests.Session,
        http: HttpConfig,
        policy: AccessPolicy,
        *,
        backoff_base_seconds: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._session = session
        self._http = http
        self._policy = policy
        self._backoff_base = backoff_base_seconds
        self._clock = clock
        self._sleep = sleep
        self._now = now
        # When the previous request finished; None before the first request.
        self._last_finished: float | None = None
 
    # Fetch one request: check policy, then try up to max_attempts times.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        self._check_access(request)
 
        result: FetchResult | None = None
        for attempt in range(1, self._http.max_attempts + 1):
            # Keep at least request_delay_seconds between two requests.
            self._wait_for_rate_limit()
            result = self._send_once(request, run_id)
            self._last_finished = self._clock()
 
            # Anything except a transport error or 5xx is final, including
            # 401, 403, 404 and 429 (never retried).
            if not self._is_retryable(result):
                return result
 
            # Exponential backoff before the next attempt: 2, 4, 8 ... seconds.
            if attempt < self._http.max_attempts:
                delay = self._backoff_base * 2 ** (attempt - 1)
                logger.warning(
                    "Retry %s/%s for %s %s in %.1fs (status=%s, error=%s)",
                    attempt,
                    self._http.max_attempts,
                    request.method,
                    request.url,
                    delay,
                    result.status_code,
                    result.error,
                )
                self._sleep(delay)
 
        # All attempts failed: return the last failure as the result.
        assert result is not None
        return result
 
    # Refuse before any network access when policy does not allow the request.
    def _check_access(self, request: FetchRequest) -> None:
        if not self._policy.live_enabled:
            raise AccessDeniedError("live access is disabled by policy")
        if not is_allowed_url(request.url, self._policy.allowed_domains):
            raise AccessDeniedError(f"URL is outside allowed domains: {request.url}")
 
    # Sleep just long enough to respect the per-source request delay.
    def _wait_for_rate_limit(self) -> None:
        if self._last_finished is None:
            return
        remaining = self._http.request_delay_seconds - (
            self._clock() - self._last_finished
        )
        if remaining > 0:
            self._sleep(remaining)
 
    # A failure worth retrying: no HTTP response at all, or a 5xx status.
    @staticmethod
    def _is_retryable(result: FetchResult) -> bool:
        if result.status_code is None:
            return True
        return 500 <= result.status_code < 600
 
    # Perform one HTTP exchange and describe it as a FetchResult.
    def _send_once(self, request: FetchRequest, run_id: str) -> FetchResult:
        started = self._clock()
        common = {
            "run_id": run_id,
            "source": request.source,
            "url": request.url,
            "method": request.method,
        }
        try:
            response = self._session.request(
                request.method,
                request.url,
                headers=request.headers or None,
                data=request.body,
                # (connect, read) timeouts from the source profile.
                timeout=(
                    self._http.connect_timeout_seconds,
                    self._http.read_timeout_seconds,
                ),
                # Redirects could leave the allowed domains; return 3xx as is.
                allow_redirects=False,
            )
        except (requests.Timeout, requests.ConnectionError) as exc:
            # Transient transport failure: no response, keep only the error name.
            return FetchResult(
                **common,
                status_code=None,
                headers={},
                body=b"",
                elapsed_s=max(self._clock() - started, 0.0),
                fetched_at=self._now(),
                error=type(exc).__name__,
            )
        except requests.RequestException as exc:
            # Not transient (e.g. invalid URL): fail loudly, do not retry.
            raise FetcherError(f"request failed: {type(exc).__name__}") from exc
 
        return FetchResult(
            **common,
            status_code=response.status_code,
            headers=dict(response.headers),
            body=response.content,
            elapsed_s=max(self._clock() - started, 0.0),
            fetched_at=self._now(),
        )
 