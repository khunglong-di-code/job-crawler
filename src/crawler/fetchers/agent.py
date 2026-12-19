"""Single-attempt transport to the Windows fetch agent."""

import base64
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

from crawler.fetchers.base import AccessDeniedError, AgentUnavailableError, FetcherError
from crawler.models import FetchRequest, FetchResult


# Leave all site retry decisions to the remote RequestsFetcher.
class AgentFetcher:
    """Relay one request and restore its local run metadata."""

    # Validate configuration before the engine claims any work.
    def __init__(self, url: str, token: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("AGENT_URL must be an HTTP(S) URL")
        if len(token.strip()) < 16:
            raise ValueError("AGENT_TOKEN must contain at least 16 characters")
        self._endpoint = url.rstrip("/") + "/fetch"
        self._token = token

    # Keep the agent HTTP status separate from the site's status in JSON.
    def fetch(self, request: FetchRequest, run_id: str) -> FetchResult:
        payload = {
            "method": request.method,
            "url": request.url,
            "headers": request.headers,
        }
        if request.body is not None:
            payload["body_b64"] = base64.b64encode(request.body).decode("ascii")
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(
                    self._endpoint,
                    headers={"X-Agent-Token": self._token},
                    json=payload,
                    allow_redirects=False,
                    # Allow the agent's full retry and delay budget.
                    timeout=(5, 180),
                )
            if response.status_code == 401:
                raise AgentUnavailableError("Agent authentication failed")
            data = response.json()
            if not isinstance(data, dict):
                raise AgentUnavailableError("Invalid agent response")
            if response.status_code == 403 and data.get("agent_error"):
                raise AccessDeniedError("Agent policy refused request")
            if response.status_code in (400, 413, 502) and data.get("agent_error"):
                raise FetcherError("Agent could not process request")
            if response.status_code != 200:
                raise AgentUnavailableError("Unexpected agent status")
            status = data["status_code"]
            if status is not None and type(status) is not int:
                raise AgentUnavailableError("Invalid site status")
            if not isinstance(data["headers"], dict):
                raise AgentUnavailableError("Invalid site headers")
            return FetchResult(
                run_id=run_id,
                source=request.source,
                url=request.url,
                method=request.method,
                status_code=status,
                headers=data["headers"],
                body=base64.b64decode(data["body_b64"], validate=True),
                elapsed_s=data["elapsed_s"],
                fetched_at=datetime.now(timezone.utc),
                error=data["error"],
            )
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise AgentUnavailableError("Agent exchange failed") from exc
