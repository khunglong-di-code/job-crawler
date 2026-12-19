"""Shared JSON-LD extraction for sources that embed schema.org data.

Pure functions: no network and no side effects. Interpreting the fields
(salary, dates, location) is the job of the adapter and the normalizers.
"""

import json
import logging
from dataclasses import dataclass, field

from crawler.normalize.html import parse_html
from crawler.normalize.url import canonicalize_url

# Module logger; configured by the entry point.
logger = logging.getLogger(__name__)

# Warning code added for a JSON-LD block that is not valid JSON.
INVALID_BLOCK = "INVALID_JSONLD_BLOCK"
# Warning code added for a block whose JSON is not an object or a list.
UNEXPECTED_BLOCK = "UNEXPECTED_JSONLD_VALUE"


# Result of reading all JSON-LD blocks of one HTML page.
@dataclass
class JsonLdExtraction:
    """Flattened JSON-LD objects plus warnings about unreadable blocks."""

    objects: list[dict[str, object]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# Read every <script type="application/ld+json"> block of an HTML page.
def extract_jsonld(body: bytes | str) -> JsonLdExtraction:
    """Return all JSON-LD objects found in the page, flattened.

    A block may be one object, a list of objects, or an object with
    "@graph". A broken block is skipped and reported in warnings; it never
    stops the other blocks from being read.
    """
    result = JsonLdExtraction()
    soup = parse_html(body)

    # Find every JSON-LD script tag, in document order.
    for index, tag in enumerate(soup.find_all("script", type="application/ld+json")):
        text = tag.get_text().strip()
        try:
            # strict=False allows raw control characters inside strings,
            # which some sites emit in descriptions.
            value = json.loads(text, strict=False)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON-LD block at index %s", index)
            result.warnings.append(INVALID_BLOCK)
            continue

        # Flatten the block; anything that is not an object is reported.
        flattened = _flatten(value)
        if not flattened:
            result.warnings.append(UNEXPECTED_BLOCK)
        result.objects.extend(flattened)
    return result


# Turn one parsed JSON value into a flat list of JSON-LD objects.
def _flatten(value: object) -> list[dict[str, object]]:
    # A list holds several objects (or nested lists).
    if isinstance(value, list):
        return [obj for item in value for obj in _flatten(item)]

    # Anything else that is not an object cannot be JSON-LD data.
    if not isinstance(value, dict):
        return []

    # "@graph" is a container: its members are the real objects. An object
    # that also has its own "@type" is kept as well.
    flattened: list[dict[str, object]] = []
    if "@type" in value:
        flattened.append(value)
    flattened.extend(_flatten(value.get("@graph", [])))
    return flattened


# Keep only the objects whose @type equals type_name.
def find_typed(
    objects: list[dict[str, object]], type_name: str
) -> list[dict[str, object]]:
    """Return objects whose "@type" is type_name (string or list of strings)."""
    matches: list[dict[str, object]] = []
    for obj in objects:
        declared = obj.get("@type")
        # "@type" can be one name or a list of names.
        names = declared if isinstance(declared, list) else [declared]
        if type_name in names:
            matches.append(obj)
    return matches


# Pick the object that describes the page being read.
def select_by_url(
    candidates: list[dict[str, object]],
    url: str,
    drop_params: list[str] | None = None,
) -> dict[str, object] | None:
    """Choose the candidate whose "url" equals the page URL.

    A single candidate is returned as is. With several candidates and no
    matching "url", return None instead of guessing.
    """
    if len(candidates) == 1:
        return candidates[0]

    # Compare canonical forms so tracking parameters do not matter.
    wanted = canonicalize_url(url, drop_params)
    for candidate in candidates:
        candidate_url = candidate.get("url")
        if not isinstance(candidate_url, str):
            continue
        try:
            if canonicalize_url(candidate_url, drop_params) == wanted:
                return candidate
        except ValueError:
            # A relative or malformed "url" in the data simply does not match.
            continue
    return None
