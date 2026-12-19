"""Build small offline fixtures from the approved JobOKO captures."""

import json
import re
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scratch/joboko-src"
OUTPUT = ROOT / "tests/fixtures/joboko"
HOST = "https://vn.joboko.com"
CONTACT = re.compile(
    r"[\w.+-]+@[\w.-]+|(?:\+84|0084|0)[235789](?:[ .()-]*\d){8,9}\b"
    r"|https?://\S+|(?:mailto|tel):\S+",
    re.I,
)


# Collect only the title, safe links and structured data in bounded reads.
class _Capture(HTMLParser):
    # Restrict parser state to the current input.
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.title = ""
        self.links: dict[str, str] = {}
        self.postings: list[dict] = []
        self._in_title = False
        self._in_data = False
        with path.open(encoding="utf-8") as stream:
            while chunk := stream.read(4096):
                self.feed(chunk)
        self.close()

    # Keep only observed same-host routes and the pagination anchor.
    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        fields = dict(attrs)
        self._in_title = tag == "title"
        self._in_data = tag == "script" and fields.get("type") == "application/ld+json"
        if tag != "a":
            return
        href = fields.get("href") or ""
        url = urljoin(HOST, href)
        if re.fullmatch(re.escape(HOST) + r"/viec-lam-[\w-]+-xvi\d+", url):
            self.links[href] = ""
        elif re.fullmatch(r"/jobs\?ind=124&p=\d+", href):
            self.links[href] = ' class="btn btn-nw-success-ol"'
            if fields.get("rel") == "nofollow":
                self.links[href] += ' rel="nofollow"'

    # End capture before any unrelated text or scripts.
    def handle_endtag(self, tag: str) -> None:
        self._in_title = self._in_data = False

    # Retain just the JobPosting object for a detail page.
    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data.strip()
        if self._in_data and data.strip():
            job = json.loads(data, strict=False)
            if job.get("@type") == "JobPosting":
                self.postings.append(job)


# Group observed salary formats without converting any amounts.
def _variant(job: dict) -> tuple:
    quantity = job["baseSalary"]["value"]
    text = quantity["value"].casefold()
    form = next(
        (word for word in ("thỏa", "tối đa", "thu nhập", ".000") if word in text),
        "range",
    )
    return quantity["unitText"], form, "minValue" in quantity, "maxValue" in quantity


# Remove embedded markup, external resources and contact information.
def _sanitize(job: dict) -> None:
    organization = job["hiringOrganization"]
    for field in ("logo", "sameAs"):
        organization.pop(field, None)
    soup = BeautifulSoup(job["description"], "html.parser")
    for node in soup.select("script, style, a, form"):
        node.decompose()
    job["description"] = CONTACT.sub("[removed]", soup.get_text(" ", strip=True))


# Record review facts independently of crawler code.
def _expected(job: dict, job_id: str, url: str) -> dict:
    salary = job["baseSalary"]
    quantity = salary["value"]
    return {
        "source_job_id": job_id,
        "canonical_url": url,
        "title": job["title"].strip(),
        "company_name": job["hiringOrganization"]["name"],
        "salary_raw": quantity["value"],
        "currency_raw": salary["currency"],
        "period_raw": quantity["unitText"],
        "min_raw": quantity.get("minValue"),
        "max_raw": quantity.get("maxValue"),
        "experience_raw": job.get("experienceRequirements"),
        "employment_type_raw": job["employmentType"],
        "locations_count": len(job["jobLocation"]),
        "date_posted": job["datePosted"],
        "valid_through": job["validThrough"],
    }


# Write stable UTF-8 JSON for review and fixture replay.
def _write_json(name: str, data: object) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    (OUTPUT / name).write_text(text + "\n", encoding="utf-8")


# Choose the first numeric filename in each observed salary group.
def main() -> None:
    """Rebuild the indexed offline sample from local captures."""
    (OUTPUT / "expected").mkdir(parents=True, exist_ok=True)
    index = []
    listed = set()
    for page in range(1, 4):
        capture = _Capture(SOURCE / f"joboko_page_{page}.html")
        lines = [f"<title>{escape(capture.title)}</title>"]
        for href, attrs in capture.links.items():
            lines.append(f'<a href="{escape(href)}"{attrs}></a>')
            listed.add(urljoin(HOST, href))
        name = f"listing_p{page}.html"
        (OUTPUT / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        index.append({"url": f"{HOST}/jobs?ind=124&p={page}", "file": name})

    samples = {}
    for path in sorted(SOURCE.glob("[0-9]*.html")):
        if not path.stem.isdecimal():
            continue
        (job,) = _Capture(path).postings
        samples.setdefault(_variant(job), (path, job))
    if len(samples) > 6:
        raise ValueError("Review new salary variants before expanding fixtures")
    for path, job in samples.values():
        meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        url = meta["url"]
        if url not in listed or not url.endswith(f"-xvi{path.stem}"):
            raise ValueError(f"Unmatched detail {path.stem}")
        _sanitize(job)
        data = json.dumps(job, ensure_ascii=False).replace("<", r"\u003c")
        html = f'<script type="application/ld+json">{data}</script>\n'
        (OUTPUT / path.name).write_text(html, encoding="utf-8")
        _write_json(f"expected/{path.stem}.json", _expected(job, path.stem, url))
        index.append({"url": url, "file": path.name})
    _write_json("index.json", index)


if __name__ == "__main__":
    main()
