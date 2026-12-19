"""Offline tests for URL normalization and the domain allow-list."""

import pytest

from crawler.normalize.url import canonicalize_url, is_allowed_url

# Tracking parameters listed in configs/sources/itviec.yaml (survey section 8.4).
DROP = ["lab_feature", "track_action", "click_source", "source", "query"]


# Tracking parameters are removed and the clean URL is returned.
def test_drops_tracking_params() -> None:
    url = "https://itviec.com/it-jobs/dev-0039?click_source=home&lab_feature=x"

    assert canonicalize_url(url, DROP) == "https://itviec.com/it-jobs/dev-0039"


# Parameters that are not tracking are kept.
def test_keeps_other_params() -> None:
    url = "https://itviec.com/it-jobs?page=2&click_source=home"

    assert canonicalize_url(url, DROP) == "https://itviec.com/it-jobs?page=2"


# Parameter order does not change the result.
def test_sorts_query_params() -> None:
    first = canonicalize_url("https://a.com/x?b=2&a=1")
    second = canonicalize_url("https://a.com/x?a=1&b=2")

    assert first == second == "https://a.com/x?a=1&b=2"


# Scheme and host are lower-cased, the path case is preserved.
def test_lowercases_scheme_and_host_only() -> None:
    url = canonicalize_url("HTTPS://ITviec.COM/It-Jobs")

    assert url == "https://itviec.com/It-Jobs"


# Fragments are removed.
def test_removes_fragment() -> None:
    assert canonicalize_url("https://a.com/x#top") == "https://a.com/x"


# The default port goes away, a custom port stays.
def test_default_port_is_removed() -> None:
    assert canonicalize_url("https://a.com:443/x") == "https://a.com/x"
    assert canonicalize_url("https://a.com:8443/x") == "https://a.com:8443/x"


# An empty path is written as "/".
def test_empty_path_becomes_slash() -> None:
    assert canonicalize_url("https://a.com") == "https://a.com/"


# Leading zeros in IDs are never touched.
def test_leading_zero_id_is_preserved() -> None:
    url = "https://itviec.com/it-jobs/data-engineer-0039"

    assert canonicalize_url(url, DROP).endswith("-0039")


# Parameter names to drop are matched case-insensitively.
def test_drop_params_ignore_case() -> None:
    url = canonicalize_url("https://a.com/x?Click_Source=1", DROP)

    assert url == "https://a.com/x"


# Blank values are kept because they can be meaningful.
def test_blank_values_are_kept() -> None:
    assert canonicalize_url("https://a.com/x?q=") == "https://a.com/x?q="


# Canonicalizing twice gives the same result.
def test_is_idempotent() -> None:
    once = canonicalize_url("HTTPS://A.com:443/x?b=2&a=1#f", DROP)

    assert canonicalize_url(once, DROP) == once


# Relative or host-less URLs are rejected.
@pytest.mark.parametrize("url", ["/it-jobs", "itviec.com/it-jobs", "", "https://"])
def test_rejects_non_absolute_url(url: str) -> None:
    with pytest.raises(ValueError):
        canonicalize_url(url)


# Allowed domain, its subdomain, and different letter case are accepted.
@pytest.mark.parametrize(
    "url",
    [
        "https://itviec.com/it-jobs",
        "https://www.itviec.com/it-jobs",
        "https://ITVIEC.com/it-jobs",
    ],
)
def test_allowed_urls(url: str) -> None:
    assert is_allowed_url(url, ["itviec.com"])


# Look-alike hosts, other domains, plain http and non-URLs are rejected.
@pytest.mark.parametrize(
    "url",
    [
        "https://evil-itviec.com/it-jobs",
        "https://itviec.com.evil.com/it-jobs",
        "https://example.com/it-jobs",
        "http://itviec.com/it-jobs",
        "ftp://itviec.com/it-jobs",
        "/it-jobs",
        "",
    ],
)
def test_rejected_urls(url: str) -> None:
    assert not is_allowed_url(url, ["itviec.com"])


# With no allowed domains nothing is allowed (fail closed).
def test_empty_allow_list_rejects_everything() -> None:
    assert not is_allowed_url("https://itviec.com/x", [])
