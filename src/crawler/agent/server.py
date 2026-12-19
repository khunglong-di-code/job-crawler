"""Authenticated, serialized HTTP bridge to per-source fetchers."""

import base64
import hmac
import json
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import requests

from crawler.fetchers.base import AccessDeniedError, Fetcher, FetcherError
from crawler.models import FetchRequest, RequestKind
from crawler.normalize.url import is_allowed_url

MAX_REQUEST = 1024 * 1024
MAX_RESPONSE = 10 * MAX_REQUEST


# Signal a size violation without retrying the upstream request.
class ResponseTooLarge(FetcherError):
    """The decoded site body exceeds the agent limit."""


# Bound decompressed content before RequestsFetcher reads response.content.
class SiteSession(requests.Session):
    """Use direct, cookie-free exchanges with bounded response buffering."""

    # Stream each attempt separately, including retries inside RequestsFetcher.
    def request(self, method: str, url: str, **kwargs: object) -> requests.Response:
        self.cookies.clear()
        with super().request(method, url, stream=True, **kwargs) as response:
            body = bytearray()
            for chunk in response.iter_content(65536):
                if len(body) + len(chunk) > MAX_RESPONSE:
                    raise ResponseTooLarge()
                body.extend(chunk)
            # Restore the consumed stream for RequestsFetcher's content API.
            response._content = bytes(body)
            return response


# Bind each policy to the fetcher that owns its rate limiter.
@dataclass(frozen=True)
class Route:
    source: str
    domains: tuple[str, ...]
    fetcher: Fetcher


# Parent domains also cover their subdomains under the shared URL policy.
def _validate_routes(routes: list[Route]) -> None:
    if not routes:
        raise ValueError("At least one profile is required")
    sources = set()
    domains: set[str] = set()
    for route in routes:
        if route.source in sources:
            raise ValueError(f"Duplicate source_id: {route.source}")
        sources.add(route.source)
        for domain in route.domains:
            name = domain.lower()
            if any(
                name == other
                or name.endswith("." + other)
                or other.endswith("." + name)
                for other in domains
            ):
                raise ValueError(f"Overlapping domains: {name}")
            domains.add(name)


# Require a unique policy match even if the route table changes.
def select_route(url: str, routes: list[Route]) -> Route:
    matches = [
        route for route in routes if is_allowed_url(url, list(route.domains))
    ]
    if len(matches) != 1:
        raise AccessDeniedError("Expected exactly one matching profile")
    return matches[0]


# Validate the wire format before handing policy checks to RequestsFetcher.
def _decode(raw: bytes, routes: list[Route]) -> tuple[Route, FetchRequest]:
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("url"), str):
        raise ValueError("Invalid payload")
    headers = data.get("headers", {})
    if not isinstance(headers, dict):
        raise ValueError("Invalid headers")
    for name, value in headers.items():
        if not isinstance(value, str) or name.lower() not in {"accept", "content-type"}:
            raise ValueError("Invalid header")
    url = data["url"]
    if "\\" in url or urlsplit(url).username is not None:
        raise ValueError("Invalid URL")
    route = select_route(url, routes)
    if route.source == "vietnamworks" and headers != {
        "Content-Type": "application/json"
    }:
        raise ValueError("Expected only the JSON content type")
    encoded = data.get("body_b64")
    body = None if encoded is None else base64.b64decode(encoded, validate=True)
    # Transport does not use the discovery role.
    return route, FetchRequest(
        route.source, url, RequestKind.API_PAGE, method=data["method"],
        headers=headers, body=body,
    )


# Share the source policy and rate limiter across all clients.
class AgentServer(HTTPServer):
    """Serialize all upstream requests across the loaded profiles."""

    # Reject unusable credentials before binding the socket.
    def __init__(
        self, address: tuple[str, int], token: str, routes: list[Route]
    ) -> None:
        if len(token.strip()) < 16:
            raise ValueError("AGENT_TOKEN must contain at least 16 characters")
        self.token = token.encode()
        _validate_routes(routes)
        self.routes = list(routes)
        self.lock = threading.Lock()
        super().__init__(address, _Handler)


# Expose only the authenticated health and fetch endpoints.
class _Handler(BaseHTTPRequestHandler):
    server: AgentServer
    timeout = 15

    # Suppress default request-line and parse-error logging.
    def log_message(self, format: str, *args: object) -> None:
        return

    # Authenticate before dispatch, including unknown methods and paths.
    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        supplied = self.headers.get("X-Agent-Token", "").encode("latin-1")
        if not hmac.compare_digest(supplied, self.server.token):
            self._reply(401, error="Unauthorized")
            return False
        return True

    # Return JSON without reflecting client input in errors.
    def _reply(self, code: int, **fields: object) -> None:
        body = json.dumps(fields).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # Report readiness without contacting the site.
    def do_GET(self) -> None:
        if self.path != "/health":
            self._reply(404, error="Unknown endpoint")
            return
        sources = sorted(route.source for route in self.server.routes)
        legacy = {"source": sources[0]} if len(sources) == 1 else {}
        self._reply(200, status="ok", sources=sources, **legacy)

    # Limit the JSON envelope and distinguish agent failures from site results.
    def do_POST(self) -> None:
        if self.path != "/fetch":
            self._reply(404, error="Unknown endpoint")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size > MAX_REQUEST:
                self._reply(413, agent_error="request_size", error="Request too large")
                return
            if size <= 0 or "Transfer-Encoding" in self.headers:
                raise ValueError("Invalid length")
            route, request = _decode(self.rfile.read(size), self.server.routes)
        except AccessDeniedError:
            self._reply(403, agent_error="policy", error="Access denied")
            return
        except (ValueError, TypeError, KeyError, RecursionError):
            self._reply(400, agent_error="invalid", error="Invalid request")
            return

        try:
            with self.server.lock:
                result = route.fetcher.fetch(request, "agent")
            if len(result.body) > MAX_RESPONSE:
                raise ResponseTooLarge()
        except AccessDeniedError:
            self._reply(403, agent_error="policy", error="Access denied")
            return
        except ResponseTooLarge:
            self._reply(413, agent_error="response_size", error="Response too large")
            return
        except FetcherError:
            self._reply(502, agent_error="fetch", error="Fetch failed")
            return

        self._reply(
            200,
            status_code=result.status_code,
            headers=result.headers,
            body_b64=base64.b64encode(result.body).decode("ascii"),
            elapsed_s=result.elapsed_s,
            error=result.error,
        )
