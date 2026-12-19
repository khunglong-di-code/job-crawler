"""Offline tests for the shared response validator."""

from datetime import datetime, timezone

import pytest

from crawler.core.validator import validate_response
from crawler.models import FetchResult, ValidationVerdict

# Fixed timestamp keeps results reproducible.
NOW = datetime(2026, 12, 18, 1, 0, tzinfo=timezone.utc)


# Build a FetchResult with the given status, body and error.
def make_result(
    status_code: int | None,
    body: bytes = b"<html>content</html>",
    error: str | None = None,
) -> FetchResult:
    return FetchResult(
        run_id="run-1",
        source="itviec",
        url="https://itviec.com/it-jobs",
        method="GET",
        status_code=status_code,
        headers={},
        body=body,
        elapsed_s=0.1,
        fetched_at=NOW,
        error=error,
    )


# Each row: (status code, expected verdict) for results that carry a body.
@pytest.mark.parametrize(
    ("status", "verdict"),
    [
        (200, ValidationVerdict.OK),
        (204, ValidationVerdict.OK),
        (401, ValidationVerdict.AUTH_REQUIRED),
        (403, ValidationVerdict.BLOCKED),
        (429, ValidationVerdict.BLOCKED),
        (404, ValidationVerdict.NOT_FOUND),
        (410, ValidationVerdict.NOT_FOUND),
        (500, ValidationVerdict.TRANSIENT),
        (503, ValidationVerdict.TRANSIENT),
        (301, ValidationVerdict.HTTP_ERROR),
        (302, ValidationVerdict.HTTP_ERROR),
        (400, ValidationVerdict.HTTP_ERROR),
        (418, ValidationVerdict.HTTP_ERROR),
    ],
)
def test_status_code_maps_to_verdict(status: int, verdict: ValidationVerdict) -> None:
    assert validate_response(make_result(status)).verdict == verdict


# No response (timeout) is transient and keeps the error name as the reason.
def test_transport_failure_is_transient() -> None:
    result = make_result(None, body=b"", error="ReadTimeout")

    outcome = validate_response(result)

    assert outcome.verdict == ValidationVerdict.TRANSIENT
    assert outcome.reason == "ReadTimeout"


# A 200 with an empty or whitespace-only body is EMPTY.
@pytest.mark.parametrize("body", [b"", b"  \n\t "])
def test_empty_body_is_empty(body: bytes) -> None:
    outcome = validate_response(make_result(200, body=body))

    assert outcome.verdict == ValidationVerdict.EMPTY


# The reason names the status code only, never the body.
def test_reason_does_not_leak_body() -> None:
    outcome = validate_response(make_result(403, body=b"secret token"))

    assert outcome.reason == "HTTP 403"


# The Cloudflare marker on a 200 page is a warning, not a block.
def test_challenge_marker_is_only_a_warning() -> None:
    body = b'<script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>'

    outcome = validate_response(make_result(200, body=body))

    assert outcome.verdict == ValidationVerdict.OK
    assert outcome.warnings == ["CHALLENGE_PLATFORM_MARKER"]


# A normal page has no warnings.
def test_clean_page_has_no_warnings() -> None:
    assert validate_response(make_result(200)).warnings == []


# Binary bodies that are not valid UTF-8 are handled without decoding.
def test_binary_body_is_accepted() -> None:
    outcome = validate_response(make_result(200, body=b"\x00\xff\xfe data"))

    assert outcome.verdict == ValidationVerdict.OK
