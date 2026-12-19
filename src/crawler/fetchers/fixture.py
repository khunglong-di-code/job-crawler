"""Offline fetcher that replays saved responses from a fixture directory.
 
The directory contains an index.json like:
 
    [
      {"url": "https://itviec.com/it-jobs", "file": "listing_page1.html"},
      {"method": "POST", "url": "https://api.example.com/search",
       "body": "{\\"page\\": 0}", "file": "api_page0.json", "status": 200}
    ]
 
"method" (default GET), "body", "status" (default 200) and "headers" are
optional. File names are relative to the fixture directory.
"""
 
import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
 
from crawler.core.identity import request_key
from crawler.fetchers.base import FixtureNotFoundError
from crawler.models import FetchRequest, FetchResult, RequestKind
 
# Module logger; configured by the entry point.
logger = logging.getLogger(__name__)
 
 
# Replays recorded responses; never touches the network.
class FixtureFetcher:
    """Fetcher backed by files on disk, matched by request identity."""
 
    # Load and index the fixture directory once, when the fetcher is created.
    def __init__(
        self,
        fixture_dir: Path,
        drop_params: list[str] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._dir = Path(fixture_dir).resolve()
        self._drop_params = drop_params
        self._now = now
        self._entries: dict[str, dict[str, object]] = {}
 
        # index.json is required: it is the table of contents of the fixtures.
        index_path = self._dir / "index.json"
        if not index_path.is_file():
            raise FixtureNotFoundError(f"missing index file: {index_path}")
        entries = json.loads(index_path.read_text(encoding="utf-8"))
 
        # Index every entry by request identity so lookups ignore tracking params.
        for entry in entries:
            key = request_key(self._entry_request(entry), drop_params)
            if key in self._entries:
                raise ValueError(f"duplicate fixture entry for {entry['url']!r}")
            self._entries[key] = entry
 
    # Build the request an index entry stands for (only used to compute its key).
    @staticmethod
    def _entry_request(entry: dict[str, object]) -> FetchRequest:
        body = entry.get("body")
        return FetchRequest(
            source="fixture",
            url=str(entry["url"]),
            kind=RequestKind.DETAIL,
            method=str(entry.get("method", "GET")),
            body=str(body).encode("utf-8") if body is not None else None,
        )
 
    # Return the recorded response for a request, or raise if there is none.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        entry = self._entries.get(request_key(request, self._drop_params))
        if entry is None:
            raise FixtureNotFoundError(
                f"no fixture for {request.method} {request.url}"
            )
 
        # The file must stay inside the fixture directory.
        path = (self._dir / str(entry["file"])).resolve()
        if not path.is_relative_to(self._dir) or not path.is_file():
            raise FixtureNotFoundError(f"bad fixture file: {entry['file']!r}")
 
        # Bytes are returned untouched; nothing is decoded here.
        logger.debug("Fixture hit: %s %s", request.method, request.url)
        return FetchResult(
            run_id=run_id,
            source=request.source,
            url=request.url,
            method=request.method,
            status_code=int(entry.get("status", 200)),
            headers=dict(entry.get("headers", {})),
            body=path.read_bytes(),
            elapsed_s=0.0,
            fetched_at=self._now(),
        )
 