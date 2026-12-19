"""Offline tests for the shared JSON-LD parser, using small inline HTML."""

from crawler.normalize.jsonld import (
    INVALID_BLOCK,
    UNEXPECTED_BLOCK,
    extract_jsonld,
    find_typed,
    select_by_url,
)


# Wrap JSON texts into an HTML page, one JSON-LD script tag per text.
def page(*blocks: str) -> bytes:
    scripts = "".join(
        f'<script type="application/ld+json">{block}</script>' for block in blocks
    )
    return f"<html><head>{scripts}</head><body>x</body></html>".encode()


# ---------------------------------------------------------------------------
# extract_jsonld
# ---------------------------------------------------------------------------


# A single object block is returned as one dict.
def test_single_object() -> None:
    result = extract_jsonld(page('{"@type": "JobPosting", "title": "Dev"}'))

    assert result.objects == [{"@type": "JobPosting", "title": "Dev"}]
    assert result.warnings == []


# A list block is flattened into separate objects.
def test_list_block() -> None:
    result = extract_jsonld(page('[{"@type": "A"}, {"@type": "B"}]'))

    assert [obj["@type"] for obj in result.objects] == ["A", "B"]


# Objects inside "@graph" are returned; the container itself is not.
def test_graph_block() -> None:
    block = '{"@context": "https://schema.org", "@graph": [{"@type": "A"}]}'

    result = extract_jsonld(page(block))

    assert result.objects == [{"@type": "A"}]


# Several script tags are all read, in document order.
def test_multiple_blocks() -> None:
    result = extract_jsonld(page('{"@type": "A"}', '{"@type": "B"}'))

    assert [obj["@type"] for obj in result.objects] == ["A", "B"]


# A broken block is reported and the good blocks still work.
def test_invalid_block_is_skipped_with_warning() -> None:
    result = extract_jsonld(page('{"@type": "A"', '{"@type": "B"}'))

    assert [obj["@type"] for obj in result.objects] == ["B"]
    assert result.warnings == [INVALID_BLOCK]


# A block that is valid JSON but not an object is reported.
def test_non_object_block_is_reported() -> None:
    result = extract_jsonld(page("123"))

    assert result.objects == []
    assert result.warnings == [UNEXPECTED_BLOCK]


# A page without JSON-LD gives an empty result and no warnings.
def test_page_without_jsonld() -> None:
    result = extract_jsonld(b"<html><body>No data</body></html>")

    assert result.objects == []
    assert result.warnings == []


# Other script types are ignored.
def test_other_scripts_are_ignored() -> None:
    html = b'<script type="text/javascript">var a = {"@type": "A"};</script>'

    assert extract_jsonld(html).objects == []


# Vietnamese text and escaped characters survive unchanged.
def test_unicode_is_preserved() -> None:
    body = page('{"@type": "JobPosting", "title": "Kỹ sư dữ liệu"}')

    assert extract_jsonld(body).objects[0]["title"] == "Kỹ sư dữ liệu"


# Raw newlines inside JSON strings (seen in real descriptions) are accepted.
def test_control_characters_in_strings() -> None:
    block = '{"@type": "JobPosting", "description": "line1\nline2"}'

    result = extract_jsonld(page(block))

    assert result.objects[0]["description"] == "line1\nline2"
    assert result.warnings == []


# str input works as well as bytes.
def test_accepts_str() -> None:
    html = page('{"@type": "A"}').decode()

    assert extract_jsonld(html).objects == [{"@type": "A"}]


# ---------------------------------------------------------------------------
# find_typed
# ---------------------------------------------------------------------------


# Only objects with the requested type are returned.
def test_find_typed_filters_by_type() -> None:
    objects = [{"@type": "JobPosting"}, {"@type": "Organization"}, {"x": 1}]

    assert find_typed(objects, "JobPosting") == [{"@type": "JobPosting"}]


# "@type" may be a list of names.
def test_find_typed_with_type_list() -> None:
    objects = [{"@type": ["Thing", "JobPosting"]}]

    assert find_typed(objects, "JobPosting") == objects


# No match gives an empty list.
def test_find_typed_no_match() -> None:
    assert find_typed([{"@type": "A"}], "JobPosting") == []


# ---------------------------------------------------------------------------
# select_by_url
# ---------------------------------------------------------------------------

# Two postings on one page, e.g. a main job and a "similar job" teaser.
CANDIDATES = [
    {"@type": "JobPosting", "title": "Other", "url": "https://itviec.com/it-jobs/b-2"},
    {"@type": "JobPosting", "title": "Main", "url": "https://itviec.com/it-jobs/a-1"},
]


# With several candidates the one whose url matches the page is chosen.
def test_select_by_url_matches_page() -> None:
    chosen = select_by_url(CANDIDATES, "https://itviec.com/it-jobs/a-1")

    assert chosen is not None
    assert chosen["title"] == "Main"


# Tracking parameters on the page URL do not break matching.
def test_select_by_url_ignores_tracking_params() -> None:
    chosen = select_by_url(
        CANDIDATES,
        "https://itviec.com/it-jobs/a-1?click_source=home",
        ["click_source"],
    )

    assert chosen is not None
    assert chosen["title"] == "Main"


# Several candidates with no match: do not guess.
def test_select_by_url_no_match_returns_none() -> None:
    assert select_by_url(CANDIDATES, "https://itviec.com/it-jobs/zzz-9") is None


# A single candidate is returned even without a url field.
def test_select_by_url_single_candidate() -> None:
    only = [{"@type": "JobPosting", "title": "Solo"}]

    assert select_by_url(only, "https://itviec.com/it-jobs/a-1") == only[0]


# No candidates gives None.
def test_select_by_url_empty() -> None:
    assert select_by_url([], "https://itviec.com/it-jobs/a-1") is None


# A malformed url inside the data is skipped, not fatal.
def test_select_by_url_ignores_bad_candidate_url() -> None:
    candidates = [
        {"@type": "JobPosting", "title": "Bad", "url": "/relative"},
        {"@type": "JobPosting", "title": "Main", "url": "https://itviec.com/x-1"},
    ]

    chosen = select_by_url(candidates, "https://itviec.com/x-1")

    assert chosen is not None
    assert chosen["title"] == "Main"
