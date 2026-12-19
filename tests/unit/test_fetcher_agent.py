"""Exercise the agent protocol on loopback with a fake upstream."""

from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

import pytest
import requests

from crawler.agent import __main__ as agent_cli
from crawler.agent.server import (
    MAX_REQUEST,
    MAX_RESPONSE,
    AgentServer,
    ResponseTooLarge,
    Route,
    SiteSession,
    select_route,
)
from crawler.config import load_source_profile
from crawler.fetchers.agent import AgentFetcher
from crawler.fetchers.base import AccessDeniedError, AgentUnavailableError, FetcherError
from crawler.fetchers.http import RequestsFetcher
from crawler.models import AccessPolicy, FetchRequest, HttpConfig, RequestKind

TOKEN = "test-only-agent-token"
URL = "https://example.test/jobs"
REQUEST = FetchRequest("sample", URL, RequestKind.LISTING)


# A real policy checker runs before the mocked site session.
@pytest.fixture
def agent() -> Iterator[tuple[str, Mock, AccessPolicy]]:
    upstream = Mock()
    upstream.request.return_value = Mock(
        status_code=403, headers={"Content-Type": "image/png"}, content=b"\xff\x00"
    )
    policy = AccessPolicy(True, ["example.test"])
    fetcher = RequestsFetcher(upstream, HttpConfig(), policy)
    route = Route("sample", ("example.test",), fetcher)
    with AgentServer(("127.0.0.1", 0), TOKEN, [route]) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", upstream, policy
        finally:
            server.shutdown()
            thread.join()


# Reject weak startup credentials before binding.
@pytest.mark.parametrize("token", ["", "a" * 15])
def test_short_token(token: str) -> None:
    with pytest.raises(ValueError, match="AGENT_TOKEN"):
        AgentServer(("127.0.0.1", 0), token, [])


# Authentication precedes routing and payload parsing.
def test_authenticated_health(agent: tuple[str, Mock, AccessPolicy]) -> None:
    url, upstream, _ = agent
    with requests.Session() as session:
        session.trust_env = False
        assert session.get(url + "/health", timeout=3).status_code == 401
        session.headers["X-Agent-Token"] = TOKEN
        response = session.get(url + "/health", timeout=3)
        assert response.json() == {
            "status": "ok", "source": "sample", "sources": ["sample"]
        }
        for body, code in [(b"{", 400), (b"x" * (MAX_REQUEST + 1), 413)]:
            result = session.post(url + "/fetch", data=body, timeout=3)
            assert result.status_code == code
    with pytest.raises(AgentUnavailableError):
        AgentFetcher(url, TOKEN + "wrong").fetch(REQUEST, "run")
    upstream.request.assert_not_called()


# Either policy gate prevents contact with the upstream.
@pytest.mark.parametrize("enabled", [True, False])
def test_refusal(agent: tuple[str, Mock, AccessPolicy], enabled: bool) -> None:
    url, upstream, policy = agent
    policy.live_enabled = enabled
    target = "https://other.test/jobs" if enabled else URL
    with pytest.raises(AccessDeniedError):
        AgentFetcher(url, TOKEN).fetch(
            FetchRequest("sample", target, RequestKind.LISTING), "run"
        )
    upstream.request.assert_not_called()


# Preserve binary bodies both ways and keep site 403 as a normal result.
def test_binary_post(agent: tuple[str, Mock, AccessPolicy]) -> None:
    url, upstream, _ = agent
    request = FetchRequest(
        "sample", URL, RequestKind.API_PAGE, method="POST",
        headers={"Accept": "image/png"}, body=b"\x00\xfe",
    )
    result = AgentFetcher(url, TOKEN).fetch(request, "run")
    upstream.request.assert_called_once()
    assert upstream.request.call_args.kwargs["data"] == request.body
    assert upstream.request.call_args.kwargs["headers"] == request.headers
    assert result.status_code == 403
    assert result.body == b"\xff\x00"
    assert result.headers["Content-Type"] == "image/png"
    assert result.run_id == "run"


# Oversized results are never serialized to the worker.
def test_response_limit(agent: tuple[str, Mock, AccessPolicy]) -> None:
    url, upstream, _ = agent
    upstream.request.return_value.content = b"x" * (MAX_RESPONSE + 1)
    with pytest.raises(FetcherError, match="process request"):
        AgentFetcher(url, TOKEN).fetch(REQUEST, "run")


# A failed agent connection must not trigger client retries.
def test_agent_connection_error() -> None:
    with patch("requests.Session.post", side_effect=requests.ConnectionError) as post:
        with pytest.raises(AgentUnavailableError):
            AgentFetcher("http://127.0.0.1:8765", TOKEN).fetch(REQUEST, "run")
        post.assert_called_once()


# Read the stream once, exposing bounded bytes to the existing RequestsFetcher.
def test_stream_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("crawler.agent.server.MAX_RESPONSE", 3)
    with SiteSession() as session, patch("requests.Session.request") as send:
        response = requests.Response()
        response.status_code = 200
        response.raw = BytesIO(b"abc")
        send.return_value = response
        assert session.request("GET", URL).content == b"abc"
        response = requests.Response()
        response.raw = BytesIO(b"abcd")
        send.return_value = response
        with pytest.raises(ResponseTooLarge):
            session.request("GET", URL)


# Reject duplicate IDs and parent/child matches before binding any socket.
@pytest.mark.parametrize(("source", "domain", "reason"), [
    ("one", "other.test", "Duplicate"),
    ("two", "EXAMPLE.test", "Overlapping"),
    ("two", "jobs.example.test", "Overlapping"),
])
def test_invalid_routes(source: str, domain: str, reason: str) -> None:
    routes = [Route("one", ("example.test",), Mock()), Route(source, (domain,), Mock())]
    with pytest.raises(ValueError, match=reason):
        AgentServer(("127.0.0.1", 0), TOKEN, routes)


# Fail closed even if an ambiguous table reaches dispatch.
def test_ambiguous_dispatch() -> None:
    routes = [Route(name, ("example.test",), Mock()) for name in ("one", "two")]
    with pytest.raises(AccessDeniedError):
        select_route(URL, routes)


# Check exact live limits without enabling the corresponding offline profiles.
@pytest.mark.parametrize("source", ["itviec", "saramin", "joboko", "vietnamworks"])
def test_live_profiles(source: str) -> None:
    root = Path(__file__).resolve().parents[2] / "configs"
    live = load_source_profile(root / "live" / f"{source}.yaml")
    offline = load_source_profile(root / "sources" / f"{source}.yaml")
    assert not offline.policy.live_enabled
    assert live.policy.live_enabled and live.http.request_delay_seconds == 3
    if source == "vietnamworks":
        assert not live.enabled
        assert live.budget.max_pages == 1 and live.budget.max_requests == 2
        assert live.budget.stop_after_old_pages == 0
    else:
        assert live.enabled
        assert live.budget.max_pages == 5 and live.budget.max_requests == 100
        assert live.budget.stop_after_old_pages == 2
        assert live.budget.max_runtime_seconds == 3600
    offline.policy.live_enabled = True
    offline.budget = live.budget
    offline.enabled = live.enabled
    assert live == offline


# Exercise authenticated routing on loopback with independent mocked transports.
def test_multiple_profiles() -> None:
    routes = []
    upstreams = {}
    for source in ("vietnamworks", "itviec"):
        upstream = Mock()
        upstream.request.return_value = Mock(status_code=200, headers={}, content=b"ok")
        upstreams[source] = upstream
        domain = f"{source}.test"
        policy = AccessPolicy(True, [domain])
        fetcher = RequestsFetcher(upstream, HttpConfig(), policy)
        routes.append(Route(source, (domain,), fetcher))
    with AgentServer(("127.0.0.1", 0), TOKEN, routes) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            with requests.Session() as client:
                client.trust_env = False
                client.headers["X-Agent-Token"] = TOKEN
                health = client.get(url + "/health", timeout=3)
                assert health.json() == {
                    "status": "ok", "sources": ["itviec", "vietnamworks"]
                }
                payload = {"url": "https://other.test/", "method": "GET"}
                denied = client.post(url + "/fetch", json=payload, timeout=3)
                assert denied.status_code == 403
                assert denied.json()["agent_error"] == "policy"
                payload["url"] = "https://itviec.test/"
                for name in ("Origin", "Referer", "Cookie", "X-Source", "User-Agent"):
                    blocked = client.post(
                        url + "/fetch", json={**payload, "headers": {name: "bad"}},
                        timeout=3,
                    )
                    assert blocked.status_code == 400
            for upstream in upstreams.values():
                upstream.request.assert_not_called()
            bridge = AgentFetcher(url, TOKEN)
            listing = FetchRequest("itviec", payload["url"], RequestKind.LISTING)
            bridge.fetch(listing, "run")
            upstreams["itviec"].request.assert_called_once()
            upstreams["vietnamworks"].request.assert_not_called()
            request = FetchRequest(
                "vietnamworks", "https://ms.vietnamworks.test/search",
                RequestKind.API_PAGE, method="POST",
                headers={"Content-Type": "application/json"}, body=b"{}",
            )
            bridge.fetch(request, "run")
            send = upstreams["vietnamworks"].request
            send.assert_called_once()
            assert send.call_args.kwargs["headers"] == request.headers
            assert send.call_args.kwargs["data"] == request.body
        finally:
            server.shutdown()
            thread.join()


# Verify repeatable CLI options without binding a socket or starting the agent.
@pytest.mark.parametrize("names", [
    ["itviec"], ["itviec", "saramin", "joboko"],
])
def test_agent_cli(names: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path(__file__).resolve().parents[2] / "configs/live"
    args = ["crawler.agent"]
    for name in names:
        args.extend(["--profile", str(root / f"{name}.yaml")])
    monkeypatch.setattr("sys.argv", args)
    monkeypatch.setenv("AGENT_TOKEN", TOKEN)
    with patch.object(agent_cli, "AgentServer") as server:
        agent_cli.main()
    address, token, routes = server.call_args.args
    assert address == ("127.0.0.1", 8765) and token == TOKEN
    assert [route.source for route in routes] == names
    assert len({id(route.fetcher) for route in routes}) == len(names)
    for route in routes:
        assert isinstance(route.fetcher, RequestsFetcher)
        profile = load_source_profile(root / f"{route.source}.yaml")
        assert select_route(profile.seed_urls[0], routes) is route


# The disabled live VietnamWorks profile must never be loadable by the agent.
def test_agent_refuses_disabled_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    path = Path(__file__).resolve().parents[2] / "configs/live/vietnamworks.yaml"
    assert load_source_profile(path).enabled is False
    monkeypatch.setattr("sys.argv", ["crawler.agent", "--profile", str(path)])
    monkeypatch.setenv("AGENT_TOKEN", TOKEN)
    with patch.object(agent_cli, "AgentServer") as server:
        with pytest.raises(SystemExit) as exit_info:
            agent_cli.main()
    assert exit_info.value.code == 2
    server.assert_not_called()
