"""Stable identity of a request, used later as the frontier's dedup key."""
 
import hashlib
 
from crawler.models import FetchRequest
from crawler.normalize.url import canonicalize_url
 
 
# Build a hex key that is equal for equivalent requests and different otherwise.
def request_key(request: FetchRequest, drop_params: list[str] | None = None) -> str:
    """Return sha256(method, canonical URL, body hash) as a hex string.
 
    Headers are not part of the identity. A missing body and an empty body
    are treated the same. Raises ValueError for a non-absolute URL.
    """
    # The canonical URL removes tracking params, fragments and case noise.
    canonical = canonicalize_url(request.url, drop_params)
 
    # Hash the body separately so POST requests with different payloads
    # (for example API page 0 and page 1) get different keys.
    body_hash = hashlib.sha256(request.body or b"").hexdigest()
 
    # Join with newlines: they cannot appear inside a method or a URL.
    identity = "\n".join((request.method, canonical, body_hash))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()
 