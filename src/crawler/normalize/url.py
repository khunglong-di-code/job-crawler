"""Pure helpers to normalize URLs and check them against an allow-list.
 
No network access and no side effects: the same input always gives the same
output, so these functions are easy to test.
"""
 
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
 
# Ports that are implied by the scheme and therefore removed.
_DEFAULT_PORTS = {"http": 80, "https": 443}
 
 
# Return a stable form of a URL so equivalent URLs compare equal.
def canonicalize_url(url: str, drop_params: list[str] | None = None) -> str:
    """Normalize scheme/host case, port, fragment and query parameters.
 
    The path is kept exactly as given, so IDs such as "0039" are untouched.
    Raises ValueError for URLs without a scheme or host.
    """
    parts = urlsplit(url.strip())
 
    # Scheme and host are case-insensitive; the rest of the URL is not.
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not scheme or not host:
        raise ValueError(f"URL must be absolute: {url!r}")
 
    # IPv6 hosts need brackets when written back into a URL.
    if ":" in host:
        host = f"[{host}]"
 
    # Keep the port only when it is not the default one for the scheme.
    port = parts.port
    netloc = host
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        netloc = f"{host}:{port}"
 
    # An empty path becomes "/" so "https://a.com" equals "https://a.com/".
    path = parts.path or "/"
 
    # Drop tracking parameters (names compared in lower case), keep blank
    # values, and sort the rest so parameter order does not matter.
    dropped = {name.lower() for name in (drop_params or [])}
    pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in dropped
    ]
    query = urlencode(sorted(pairs))
 
    # The fragment never reaches the server, so it is always removed.
    return urlunsplit((scheme, netloc, path, query, ""))
 
 
# Check that a URL is https and belongs to one of the allowed domains.
def is_allowed_url(url: str, allowed_domains: list[str]) -> bool:
    """Return True for https URLs on an allowed domain or its subdomains."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
 
    # Only absolute https URLs can be crawled.
    if parts.scheme.lower() != "https" or not host:
        return False
 
    # Exact match or a real subdomain: "www.itviec.com" yes, "evil-itviec.com" no.
    for domain in allowed_domains:
        domain = domain.lower()
        if host == domain or host.endswith(f".{domain}"):
            return True
    return False
 