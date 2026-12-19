"""Lookup of source adapters by source id."""

from collections.abc import Callable

from crawler.sources.base import SourceAdapter
from crawler.sources.itviec import ItviecAdapter
from crawler.sources.joboko import JobokoAdapter
from crawler.sources.saramin import SaraminAdapter
from crawler.sources.vietnamworks import VietnamWorksAdapter

# Map of source id -> factory that builds a new adapter.
_FACTORIES: dict[str, Callable[[], SourceAdapter]] = {
    "itviec": ItviecAdapter,
    "joboko": JobokoAdapter,
    "saramin": SaraminAdapter,
    "vietnamworks": VietnamWorksAdapter,
}


# Register (or replace) an adapter factory under a source id.
def register(source_id: str, factory: Callable[[], SourceAdapter]) -> None:
    _FACTORIES[source_id] = factory


# Build the adapter for a source id; unknown ids list the known ones.
def get_adapter(source_id: str) -> SourceAdapter:
    try:
        factory = _FACTORIES[source_id]
    except KeyError:
        known = ", ".join(sorted(_FACTORIES)) or "none"
        raise KeyError(f"unknown source {source_id!r}; known: {known}") from None
    return factory()


# Source ids that can be crawled, sorted.
def available_sources() -> list[str]:
    return sorted(_FACTORIES)
