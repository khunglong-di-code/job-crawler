"""Offline tests for the fixed-host diagnostic."""

import json
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest
import requests

from scripts.probe_sources import HOSTS, fetch_front, probe, report


# Provide a buffered fake response without opening a socket.
def _response(status: int, body: bytes = b"") -> Mock:
    response = Mock(status_code=status, content=body, headers={})
    context = Mock()
    context.__enter__ = Mock(return_value=response)
    context.__exit__ = Mock(return_value=False)
    return context


# Exercise each site outcome and verify the exact sequence of calls and sleeps.
def test_probe_outcomes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    robots = b"User-agent: *\nDisallow: /private\nUser-agent: bot\nDisallow: /"
    blocked = b"User-Agent: Bot\nUser-agent: *\nDisallow: /a\nDisallow: / # all"
    page = _response(200, b"<title>Jobs &amp; Work</title>PRIVATE" + b"x" * 4096
                     + b"captcha")
    page.__enter__.return_value.headers = {
        "server": "example", "set-cookie": "PRIVATE", "authorization": "PRIVATE"
    }
    redirect = _response(301)
    redirect.__enter__.return_value.headers = {"location": "https://other.test/"}
    session = Mock(spec=requests.Session())
    session.cookies = Mock()
    session.get.side_effect = [
        _response(200, robots), page,
        _response(403, b"<title>Just a moment...</title>"),
        _response(200, blocked),
        _response(200), _response(401),
        requests.Timeout("test timeout"),
        redirect,
    ]
    with patch("scripts.probe_sources.time.sleep") as sleep:
        sites = probe(session)
    path = report(sites, tmp_path)

    # The only home requests follow permitted robots responses.
    expected = [
        f"https://{host}{path}"
        for host in HOSTS
        for path in (["/robots.txt", "/"] if host in (HOSTS[0], HOSTS[3])
                     else ["/robots.txt"])
    ]
    assert session.get.call_args_list == [
        call(url, allow_redirects=False, timeout=20) for url in expected
    ]
    assert session.trust_env is False
    assert session.cookies.clear.call_count == len(expected)
    assert sleep.call_args_list == [call(5)] * (len(expected) - 1)
    assert list(tmp_path.iterdir()) == [path]
    text = path.read_text(encoding="utf-8")
    assert "PRIVATE" not in text + capsys.readouterr().out
    assert "User-agent" not in text
    assert "<title>" not in text
    rows = json.loads(text)
    assert [row["classification"] for row in rows] == [
        "OPEN", "CHALLENGED", "ROBOTS_DISALLOW", "DENIED", "ERROR", None
    ]
    first, home = rows[0]["requests"]
    assert first["disallow_count"] == 1
    assert first["disallow_root"] is False
    assert home["title"] == "Jobs & Work"
    assert home["challenge_marker"] is False
    assert home["headers"] == {"server": "example"}
    assert rows[2]["requests"][0]["disallow_count"] == 2
    assert rows[4]["requests"][0]["error"] == "Timeout: test timeout"
    assert rows[5]["requests"][0]["headers"]["location"] == "https://other.test/"


# Even an open LinkedIn robots response must never lead to a front-page GET.
def test_linkedin_and_spacing() -> None:
    events = Mock()
    session = Mock()
    events.attach_mock(session.get, "get")
    session.get.side_effect = [_response(200) for _ in range(11)]
    with patch("scripts.probe_sources.time.sleep") as sleep:
        events.attach_mock(sleep, "sleep")
        sites = probe(session)

    assert [len(site) for site in sites] == [2, 2, 2, 2, 2, 1]
    assert sites[-1][0].host == "www.linkedin.com"
    assert sites[-1][0].path == "/robots.txt"
    assert [event[0] for event in events.mock_calls] == ["get", "sleep"] * 10 + ["get"]


# A challenge header suffices even if no marker occurs in the document.
@pytest.mark.parametrize("status", [403, 429, 503])
def test_header_challenge_stops_site(status: int) -> None:
    response = _response(status)
    response.__enter__.return_value.headers = {"cf-mitigated": "challenge"}
    session = Mock()
    session.get.return_value = response
    with patch("scripts.probe_sources.time.sleep"):
        sites = probe(session)

    assert session.get.call_count == len(HOSTS)
    assert all(site[0].classification == "CHALLENGED" for site in sites)


# Isolate all sample writes and supply a cached TASK-03 report.
@pytest.fixture
def front_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    directory = tmp_path / "var/probe"
    directory.mkdir(parents=True)
    (directory / "probe.json").write_text("[]", encoding="utf-8")
    return tmp_path / "scratch/samples"


# Verify request order, global spacing, no redirects and byte-for-byte output.
def test_front_samples(front_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    events = Mock()
    session = Mock()
    events.attach_mock(session.get, "get")
    html = b"<html>PRIVATE\xff</html>"
    redirect = _response(302, b"PRIVATE redirect")
    redirect.__enter__.return_value.headers = {"location": "https://other.test/"}
    session.get.side_effect = [
        _response(200, html), redirect, _response(403, b"Just a moment"),
    ]
    with patch("scripts.probe_sources.time.sleep") as sleep:
        events.attach_mock(sleep, "sleep")
        fetch_front(session)

    assert events.mock_calls == [
        call.get("https://www.vietnamworks.com/", allow_redirects=False, timeout=20),
        call.sleep(5),
        call.get("https://saramin.vn/", allow_redirects=False, timeout=20),
        call.sleep(5),
        call.get("https://joboko.com/", allow_redirects=False, timeout=20),
    ]
    assert session.trust_env is False
    assert session.cookies.clear.call_count == 3
    (saved,) = front_dir.iterdir()
    assert saved.name.startswith("www.vietnamworks.com-")
    assert saved.name.endswith("Z.html")
    assert saved.read_bytes() == html
    output = capsys.readouterr().out
    assert "Location: https://other.test/" in output
    assert "PRIVATE" not in output
    assert "CHALLENGED" in output
    assert len(list(Path("var/probe").iterdir())) == 1


# A challenge anywhere in a successful body or header must prevent saving.
def test_front_challenges(front_dir: Path) -> None:
    header = _response(200, b"page")
    header.__enter__.return_value.headers = {"cf-mitigated": "challenge"}
    session = Mock()
    session.get.side_effect = [
        _response(200, b"ATTENTION REQUIRED"),
        _response(200, b"x" * 5000 + b"Captcha"),
        header,
    ]
    with patch("scripts.probe_sources.time.sleep"):
        fetch_front(session)
    assert not front_dir.exists()


# Never contact a prohibited root, retry TLS errors or save denials.
def test_front_skips_blocked(
    front_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = [{
        "host": "saramin.vn",
        "requests": [{"path": "/robots.txt", "disallow_root": True}],
    }]
    Path("var/probe/older.json").write_text(json.dumps(report), encoding="utf-8")
    session = Mock()
    session.get.side_effect = [
        requests.exceptions.SSLError("TLS failed"), _response(429, b"PRIVATE"),
    ]
    with patch("scripts.probe_sources.time.sleep") as sleep:
        fetch_front(session)
    assert session.get.call_args_list == [
        call("https://www.vietnamworks.com/", allow_redirects=False, timeout=20),
        call("https://joboko.com/", allow_redirects=False, timeout=20),
    ]
    sleep.assert_called_once_with(5)
    output = capsys.readouterr().out
    assert "ROBOTS_DISALLOW" in output
    assert "SSLError" in output
    assert "DENIED" in output
    assert not front_dir.exists()
