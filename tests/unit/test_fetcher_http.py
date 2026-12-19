"""Offline tests for the live fetcher, using a fake session and fake time."""

import pytest
import requests

from crawler.fetchers.base import AccessDeniedError, Fetcher, FetcherError
from crawler.fetchers.http import RequestsFetcher
from crawler.models import AccessPolicy, FetchRequest, HttpConfig, RequestKind

# Live access enabled for one domain; used by most tests.
POLICY = AccessPolicy(live_enabled=True, allowed_domains=["example.com"])
# 3 attempts, 3 seconds between requests.
HTTP = HttpConfig(
    connect_timeout_seconds=5,
    read_timeout_seconds=30,
    max_attempts=3,
    request_delay_seconds=3,
)


# Stand-in for requests.Response with only the fields the fetcher reads.
class FakeResponse:
    def __init__(self, status_code: int, body: bytes = b"ok") -> None:
        self.status_code = status_code
        self.headers = {"Content-Type": "text/html"}
        self.content = body


# Stand-in for requests.Session: plays back scripted outcomes in order.
class FakeSession:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, object]] = []

    # Record the call, then return or raise the next scripted outcome.
    def request(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


# Fake time: sleeping simply moves the clock forward, nothing really waits.
class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# Build a fetcher wired to the fake session and fake time.
def make_fetcher(
    outcomes: list[object],
    policy: AccessPolicy = POLICY,
) -> tuple[RequestsFetcher, FakeSession, FakeTime]:
    session = FakeSession(outcomes)
    fake_time = FakeTime()
    fetcher = RequestsFetcher(
        session,  # type: ignore[arg-type]
        HTTP,
        policy,
        clock=fake_time.clock,
        sleep=fake_time.sleep,
    )
    return fetcher, session, fake_time


# Build a GET request on the allowed domain.
def make_request(path: str = "/jobs") -> FetchRequest:
    return FetchRequest("sample", f"https://example.com{path}", RequestKind.LISTING)


# The fetcher satisfies the Fetcher interface.
def test_is_a_fetcher() -> None:
    fetcher, _, _ = make_fetcher([])

    assert isinstance(fetcher, Fetcher)


# ---------------------------------------------------------------------------
# Policy: fail closed before any network access
# ---------------------------------------------------------------------------


# With live_enabled false nothing is sent.
def test_live_disabled_blocks_request() -> None:
    policy = AccessPolicy(live_enabled=False, allowed_domains=["example.com"])
    fetcher, session, _ = make_fetcher([FakeResponse(200)], policy)

    with pytest.raises(AccessDeniedError):
        fetcher.fetch(make_request(), "run-1")

    assert session.calls == []


# A URL outside the allowed domains is refused.
def test_outside_domain_blocks_request() -> None:
    fetcher, session, _ = make_fetcher([FakeResponse(200)])
    request = FetchRequest("sample", "https://evil.com/jobs", RequestKind.LISTING)

    with pytest.raises(AccessDeniedError):
        fetcher.fetch(request, "run-1")

    assert session.calls == []


# ---------------------------------------------------------------------------
# Successful request
# ---------------------------------------------------------------------------


# A 200 response becomes a FetchResult with the body, headers and run id.
def test_success_returns_result() -> None:
    fetcher, _, _ = make_fetcher([FakeResponse(200, b"<html>")])

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code == 200
    assert result.body == b"<html>"
    assert result.headers == {"Content-Type": "text/html"}
    assert result.run_id == "run-1"
    assert result.error is None


# Timeouts, redirect handling, method and body are passed to the session.
def test_session_arguments() -> None:
    fetcher, session, _ = make_fetcher([FakeResponse(200)])
    request = FetchRequest(
        "sample",
        "https://example.com/api",
        RequestKind.API_PAGE,
        "POST",
        body=b'{"page": 0}',
    )

    fetcher.fetch(request, "run-1")

    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["data"] == b'{"page": 0}'
    assert call["timeout"] == (5, 30)
    assert call["allow_redirects"] is False


# ---------------------------------------------------------------------------
# Rate limit
# ---------------------------------------------------------------------------


# The first request does not wait; the second waits request_delay_seconds.
def test_rate_limit_between_requests() -> None:
    fetcher, _, fake_time = make_fetcher([FakeResponse(200), FakeResponse(200)])

    fetcher.fetch(make_request("/a"), "run-1")
    assert fake_time.sleeps == []
    fetcher.fetch(make_request("/b"), "run-1")

    assert fake_time.sleeps == [3.0]


# No extra wait when enough time has already passed.
def test_no_wait_when_delay_already_elapsed() -> None:
    fetcher, _, fake_time = make_fetcher([FakeResponse(200), FakeResponse(200)])

    fetcher.fetch(make_request("/a"), "run-1")
    fake_time.now += 10
    fetcher.fetch(make_request("/b"), "run-1")

    assert fake_time.sleeps == []


# ---------------------------------------------------------------------------
# Retry
# ---------------------------------------------------------------------------


# A 503 is retried and the later success is returned.
def test_retries_5xx_then_succeeds() -> None:
    fetcher, session, fake_time = make_fetcher([FakeResponse(503), FakeResponse(200)])

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code == 200
    assert len(session.calls) == 2
    # First sleep is the 2-second backoff.
    assert fake_time.sleeps[0] == 2.0


# After max_attempts failures the last failure is returned, with backoff 2 then 4.
def test_gives_up_after_max_attempts() -> None:
    outcomes = [FakeResponse(503), FakeResponse(502), FakeResponse(500)]
    fetcher, session, fake_time = make_fetcher(outcomes)

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code == 500
    assert len(session.calls) == 3
    assert 2.0 in fake_time.sleeps
    assert 4.0 in fake_time.sleeps


# Timeouts are retried; if they recover the response is returned.
def test_retries_timeout_then_succeeds() -> None:
    fetcher, session, _ = make_fetcher(
        [requests.exceptions.ReadTimeout(), FakeResponse(200)]
    )

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code == 200
    assert len(session.calls) == 2


# If every attempt times out the result has no status and names the error.
def test_all_timeouts_return_error_result() -> None:
    fetcher, session, _ = make_fetcher([requests.exceptions.ConnectTimeout()] * 3)

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code is None
    assert result.error == "ConnectTimeout"
    assert result.body == b""
    assert len(session.calls) == 3


# These statuses stop immediately: access problems and client errors.
@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_no_retry_for_client_errors_and_blocks(status: int) -> None:
    fetcher, session, fake_time = make_fetcher([FakeResponse(status)])

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code == status
    assert len(session.calls) == 1
    assert fake_time.sleeps == []


# A redirect is returned as-is instead of being followed.
def test_redirect_is_not_followed() -> None:
    fetcher, session, _ = make_fetcher([FakeResponse(301)])

    result = fetcher.fetch(make_request(), "run-1")

    assert result.status_code == 301
    assert len(session.calls) == 1


# A non-transient requests error is raised, not retried.
def test_non_transient_error_raises() -> None:
    fetcher, session, _ = make_fetcher([requests.exceptions.InvalidURL()])

    with pytest.raises(FetcherError):
        fetcher.fetch(make_request(), "run-1")

    assert len(session.calls) == 1
