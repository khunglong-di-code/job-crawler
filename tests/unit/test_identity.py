"""Offline tests for request identity keys."""

import pytest

from crawler.core.identity import request_key
from crawler.models import FetchRequest, RequestKind

# Tracking parameters to ignore, as configured for ITviec.
DROP = ["click_source", "lab_feature"]


# Build a GET listing request for the given URL.
def make_get(url: str) -> FetchRequest:
    return FetchRequest("itviec", url, RequestKind.LISTING)


# Build a POST API request with the given body.
def make_post(body: bytes | None, url: str = "https://a.com/search") -> FetchRequest:
    return FetchRequest("vietnamworks", url, RequestKind.API_PAGE, "POST", body=body)


# The key is a 64-character sha256 hex string.
def test_key_is_sha256_hex() -> None:
    key = request_key(make_get("https://a.com/x"))

    assert len(key) == 64
    int(key, 16)


# The same request always gives the same key.
def test_key_is_deterministic() -> None:
    request = make_get("https://a.com/x")

    assert request_key(request) == request_key(request)


# Tracking parameters, fragments and host case do not change the key.
def test_equivalent_urls_share_a_key() -> None:
    clean = make_get("https://itviec.com/it-jobs/dev-0039")
    noisy = make_get("https://ITviec.com/it-jobs/dev-0039?click_source=home#top")

    assert request_key(clean, DROP) == request_key(noisy, DROP)


# Without drop_params the tracking parameter is part of the identity.
def test_tracking_param_matters_when_not_dropped() -> None:
    clean = make_get("https://a.com/x")
    noisy = make_get("https://a.com/x?click_source=home")

    assert request_key(clean) != request_key(noisy)


# Different pages are different requests.
def test_different_pages_have_different_keys() -> None:
    first = make_get("https://a.com/it-jobs?page=1")
    second = make_get("https://a.com/it-jobs?page=2")

    assert request_key(first) != request_key(second)


# Same URL with GET and POST are different requests.
def test_method_is_part_of_identity() -> None:
    get = make_get("https://a.com/search")
    post = make_post(None, "https://a.com/search")

    assert request_key(get) != request_key(post)


# POST requests to one URL with different bodies must not collide.
def test_post_body_is_part_of_identity() -> None:
    page0 = make_post(b'{"page": 0}')
    page1 = make_post(b'{"page": 1}')

    assert request_key(page0) != request_key(page1)


# Identical POST bodies give identical keys.
def test_same_post_body_shares_a_key() -> None:
    assert request_key(make_post(b'{"page": 0}')) == request_key(
        make_post(b'{"page": 0}')
    )


# A missing body and an empty body are the same request.
def test_none_and_empty_body_are_equal() -> None:
    assert request_key(make_post(None)) == request_key(make_post(b""))


# Headers do not affect identity.
def test_headers_are_ignored() -> None:
    plain = make_get("https://a.com/x")
    with_header = make_get("https://a.com/x")
    with_header.headers["Accept"] = "text/html"

    assert request_key(plain) == request_key(with_header)


# A relative URL cannot be given an identity.
def test_relative_url_is_rejected() -> None:
    with pytest.raises(ValueError):
        request_key(make_get("/it-jobs"))
