"""Shared HTML parsing for listing and detail pages."""

from bs4 import BeautifulSoup, FeatureNotFound


# Fall back only when BeautifulSoup cannot load its optional lxml builder.
def parse_html(body: bytes | str) -> BeautifulSoup:
    """Parse HTML using lxml when available or Python's built-in parser."""
    try:
        return BeautifulSoup(body, "lxml")
    except FeatureNotFound:
        return BeautifulSoup(body, "html.parser")
