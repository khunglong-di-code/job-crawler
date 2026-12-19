"""One-shot WSL access diagnostic. Results do not grant crawl permission."""

import argparse
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from html import unescape
from pathlib import Path

import requests

HOSTS = (
    "www.vietnamworks.com",
    "saramin.vn",
    "www.joboko.com",
    "www.topcv.vn",
    "nodeflair.com",
    "www.linkedin.com",
)
FRONT_HOSTS = ("www.vietnamworks.com", "saramin.vn", "joboko.com")
HEADERS = (
    "server", "cf-ray", "cf-mitigated", "content-type", "location", "retry-after",
)
MARKERS = ("just a moment", "captcha", "access denied", "challenge", "blocked")
ROBOTS = "/robots.txt"


# Retain only the permitted diagnostics, never a response or its body.
@dataclass
class Observation:
    """Metadata for a single GET, including transport failures."""

    host: str
    path: str
    status: int | None = None
    elapsed_s: float = 0.0
    error: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    title: str | None = None
    challenge_marker: bool | None = None
    disallow_count: int | None = None
    disallow_root: bool | None = None

    # Respect explicit challenge headers even when the HTML is minimal.
    @property
    def challenged(self) -> bool:
        return bool(self.challenge_marker) or (
            self.headers.get("cf-mitigated", "").lower() == "challenge"
        )

    # Redirects retain the HTTP status with no invented classification.
    @property
    def classification(self) -> str | None:
        if self.disallow_root:
            return "ROBOTS_DISALLOW"
        if self.status is None:
            return "ERROR"
        if self.status in (403, 429, 503) and self.challenged:
            return "CHALLENGED"
        if 400 <= self.status < 600:
            return "DENIED"
        if 200 <= self.status < 300:
            return "OPEN"
        return None


# Count wildcard rules across groups, including shared user-agent groups.
def _robots_rules(content: bytes) -> tuple[int, bool]:
    wildcard = False
    rules_started = False
    count = 0
    root = False
    for line in content.decode("utf-8-sig", errors="replace").splitlines():
        key, separator, value = line.partition("#")[0].partition(":")
        if not separator:
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if rules_started:
                wildcard = False
                rules_started = False
            wildcard = wildcard or value == "*"
        elif key in ("allow", "disallow"):
            rules_started = True
            if wildcard and key == "disallow":
                count += 1
                root = root or value == "/"
    return count, root


# Only the explicit sample mode may keep an eligible response body.
def _request(
    session: requests.Session, host: str, path: str, *, sample: bool = False
) -> tuple[Observation, bytes | None]:
    result = Observation(host, path)
    body = None
    session.cookies.clear()
    started = time.monotonic()
    try:
        with session.get(
            f"https://{host}{path}", allow_redirects=False, timeout=20
        ) as response:
            result.status = response.status_code
            result.headers = {
                key: response.headers[key] for key in HEADERS if key in response.headers
            }
            prefix = response.content[:4096].decode("utf-8", errors="replace")
            title = re.search(r"<title\b[^>]*>(.*?)</title\s*>", prefix, re.I | re.S)
            if title:
                result.title = " ".join(unescape(title.group(1)).split())
            lowered = prefix.lower()
            result.challenge_marker = any(marker in lowered for marker in MARKERS)
            if path == ROBOTS:
                result.disallow_count, result.disallow_root = _robots_rules(
                    response.content
                )
            elif sample:
                # Check the entire sample before persisting even a 200 response.
                content = response.content.lower()
                markers = (*MARKERS, "attention required")
                result.challenge_marker = any(m.encode() in content for m in markers)
                if result.status == 200 and not result.challenged:
                    body = response.content
    except requests.RequestException as exc:
        result.error = f"{type(exc).__name__}: {exc}"
    result.elapsed_s = round(time.monotonic() - started, 3)
    return result, body


# Space requests globally and stop before visiting a restricted home page.
def probe(session: requests.Session) -> list[list[Observation]]:
    """Check each fixed host once, without cookies, retries or redirects."""
    session.trust_env = False
    sites: list[list[Observation]] = []
    for host in HOSTS:
        if sites:
            time.sleep(5)
        robots, _ = _request(session, host, ROBOTS)
        site = [robots]
        sites.append(site)
        if host == "www.linkedin.com" or robots.disallow_root or robots.challenged:
            continue
        # Missing robots files are distinct from inaccessible or redirected ones.
        if robots.classification != "OPEN" and robots.status not in (404, 410):
            continue
        time.sleep(5)
        home, _ = _request(session, host, "/")
        site.append(home)
    return sites


# Render only the allow-listed metadata and one summary row per host.
def report(sites: list[list[Observation]], directory: Path) -> Path:
    """Write a timestamped JSON report and print the HTTP status table."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"probe-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.json"
    rows = []
    print(f"{'Host':24} {'robots.txt':12} {'/':12} Classification")
    for site in sites:
        host = site[0].host
        label = site[-1].classification
        rows.append({
            "host": host,
            "classification": label,
            "requests": [asdict(item) for item in site],
        })
        robots = site[0].status or "ERROR"
        home = (site[1].status or "ERROR") if len(site) == 2 else "-"
        print(f"{host:24} {robots!s:12} {home!s:12} {label or ''}")
    with path.open("x", encoding="utf-8") as output:
        json.dump(rows, output, indent=2, ensure_ascii=False)
    return path


# Honor every recorded wildcard root restriction without refreshing robots.txt.
def _disallowed_hosts() -> set[str]:
    reports = list(Path("var/probe").glob("*.json"))
    if not reports:
        raise FileNotFoundError("Missing TASK-03 reports in var/probe")
    blocked = set()
    for path in reports:
        for site in json.loads(path.read_text(encoding="utf-8")):
            for item in site["requests"]:
                if item["path"] == ROBOTS and item["disallow_root"]:
                    blocked.add(site["host"])
    return blocked


# Save samples only in the ignored directory and report failures without raw data.
def fetch_front(session: requests.Session) -> None:
    """Fetch the three approved front pages once, subject to saved exclusions."""
    blocked = _disallowed_hosts()
    directory = Path("scratch/samples")
    if directory.resolve() != Path.cwd() / directory:
        raise ValueError("Sample directory must not be a symlink")
    session.trust_env = False
    requested = False
    print(f"{'Host':24} {'HTTP':5} {'Classification':16} File or reason")
    for host in FRONT_HOSTS:
        if host in blocked:
            print(f"{host:24} {'-':5} {'ROBOTS_DISALLOW':16} Disallow: /")
            continue
        if requested:
            time.sleep(5)
        requested = True
        result, body = _request(session, host, "/", sample=True)
        if body is not None:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            path = directory / f"{host}-{stamp}.html"
            with path.open("xb") as output:
                output.write(body)
            detail = str(path)
        elif result.error:
            detail = result.error
        elif "location" in result.headers:
            detail = "Location: " + result.headers["location"]
        elif result.challenged:
            detail = "challenge marker"
        else:
            detail = f"HTTP {result.status}"
        status = str(result.status or "-")
        label = result.classification or ""
        print(f"{host:24} {status:5} {label:16} {detail}")


# Keep the metadata-only diagnostic separate from the one-shot HTML fetch.
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--fetch-front", action="store_true")
    with requests.Session() as client:
        if parser.parse_args().fetch_front:
            fetch_front(client)
        else:
            print(report(probe(client), Path("var/probe")))
