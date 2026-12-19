"""Common interface and errors for fetchers (the only code doing transport)."""
 
from typing import Protocol, runtime_checkable
 
from crawler.models import FetchRequest, FetchResult
 
 
# Base class for fetcher failures that are not HTTP results.
class FetcherError(Exception):
    """Base error for fetchers."""
 
 
# Raised before any network access when policy forbids the request.
class AccessDeniedError(FetcherError):
    """Live access is disabled or the URL is outside the allowed domains."""
 
 
# Raised when a fixture fetcher has no recorded response for a request.
class FixtureNotFoundError(FetcherError):
    """No fixture is registered for the requested method, URL and body."""
 
 
# Interface shared by the offline and the live fetcher.
@runtime_checkable
class Fetcher(Protocol):
    """Turn a FetchRequest into a FetchResult."""
 
    # Perform the request. HTTP error codes are results, not exceptions.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        """Return the response (or the transport failure) as a FetchResult."""
        ...
 

# Separate agent outages from upstream HTTP failures.
class AgentUnavailableError(FetcherError):
    """The agent could not authenticate or complete the exchange."""
