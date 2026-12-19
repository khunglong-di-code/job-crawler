"""Classify a FetchResult into a ValidationVerdict.
 
The validator only labels the result. What to do next (store, retry later,
stop the run) is decided by the engine.
"""
 
from crawler.models import FetchResult, ValidationResult, ValidationVerdict
 
# Marker of Cloudflare's challenge script. The survey found it on ITviec pages
# that were NOT blocked, so it only produces a warning.
_CHALLENGE_MARKER = b"challenge-platform"
 
 
# Turn an HTTP outcome into a verdict the engine can act on.
def validate_response(result: FetchResult) -> ValidationResult:
    """Return a verdict based on the status code and the body.
 
    Source-specific content checks (for example a missing JSON-LD block)
    belong to SourceAdapter.check_content, not here.
    """
    status = result.status_code
 
    # No HTTP response at all (timeout, connection error): worth trying later.
    if status is None:
        return ValidationResult(ValidationVerdict.TRANSIENT, result.error)
 
    # Access problems: the crawler must not push through these.
    if status == 401:
        return ValidationResult(ValidationVerdict.AUTH_REQUIRED, f"HTTP {status}")
    if status in (403, 429):
        return ValidationResult(ValidationVerdict.BLOCKED, f"HTTP {status}")
 
    # The page does not exist (anymore).
    if status in (404, 410):
        return ValidationResult(ValidationVerdict.NOT_FOUND, f"HTTP {status}")
 
    # Server-side failures may recover on a later run.
    if 500 <= status < 600:
        return ValidationResult(ValidationVerdict.TRANSIENT, f"HTTP {status}")
 
    # Anything else outside 2xx (redirects, other 4xx, 1xx) is a plain error.
    if not 200 <= status < 300:
        return ValidationResult(ValidationVerdict.HTTP_ERROR, f"HTTP {status}")
 
    # A successful status with no content is not a usable page.
    if not result.body.strip():
        return ValidationResult(ValidationVerdict.EMPTY, "empty body")
 
    # Usable content; flag the Cloudflare marker without treating it as a block.
    warnings: list[str] = []
    if _CHALLENGE_MARKER in result.body:
        warnings.append("CHALLENGE_PLATFORM_MARKER")
    return ValidationResult(ValidationVerdict.OK, warnings=warnings)
 