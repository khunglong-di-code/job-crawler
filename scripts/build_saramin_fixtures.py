"""Rebuild the slim Saramin fixtures from the approved local snapshots."""

import json
import re
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from crawler.sources.saramin import listing_fields

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "scratch/saramin-src"
OUTPUT = ROOT / "tests/fixtures/saramin"
LISTING = "https://saramin.vn/viec-lam/tim-kiem"
JOB_PATH = re.compile(r"/viec-lam/[^/]+-([0-9]+)/?")
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
PHONE = re.compile(r"(?<!\w)(?:\+84|0)(?:[ .()-]*\d){9,10}(?!\d)")
UNSAFE = re.compile(r"csrf|api[_-]?key|token|mailto:|tel:|<script\b", re.I)


# Collect only title, structured job data and selected navigation attributes.
class Snapshot(HTMLParser):
    """Stream input in small chunks without constructing the source DOM."""

    # Keep parser state local to one page.
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.title = ""
        self.jobs: list[dict] = []
        self.links: list[str] = []
        self.meta: dict[str, int] = {}
        self._listing = path.name == "saramin_listing_requests.html"
        self._script = False
        self.pagination: list[str] = []
        self._title = False
        self._ld = False
        self._nav = False
        with path.open(encoding="utf-8") as stream:
            while chunk := stream.read(8192):
                self.feed(chunk)
        self.close()

    # Reconstruct links from safe attributes rather than copying source tags.
    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        values = dict(attrs)
        if tag == "title":
            self._title = True
        elif tag == "script":
            self._script = True
            self._ld = values.get("type") == "application/ld+json"
        elif tag == "nav":
            self._nav = values.get("aria-label") == "pagination"
        elif tag == "a" and self._nav:
            attributes = "".join(
                f' {name}="{escape(value)}"'
                for name, value in attrs
                if name in ("aria-label", "aria-current") and value
            )
            self.pagination.append(f"<a{attributes}>")

    # Preserve only JobPosting blocks and visible pagination numbers.
    def handle_data(self, data: str) -> None:
        if self._ld:
            block = json.loads(data, strict=False)
            if isinstance(block, dict) and block.get("@type") == "JobPosting":
                self.jobs.append(block)
        elif self._script and self._listing:
            fields = listing_fields(data)
            if fields is None:
                return
            if self.meta:
                raise ValueError("Ambiguous Saramin listing")
            meta, urls = fields
            self.meta = {
                key: meta[key]
                for key in ("total", "per_page", "current_page", "last_page")
                if key in meta
            }
            for url in urls:
                parts = urlsplit(url)
                if parts.netloc == "saramin.vn" and JOB_PATH.fullmatch(parts.path):
                    self.links.append(parts.path)
        elif self._title:
            self.title += data
        elif self._nav and data.strip().isdigit():
            self.pagination.append(data.strip())

    # End the current capture without retaining scripts or inline state.
    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._script = False
            self._ld = False
        elif tag == "title":
            self._title = False
        elif tag == "nav":
            self._nav = False
        elif tag == "a" and self._nav:
            self.pagination.append("</a>")


# Redact contacts and reject unexpected secrets before any output is written.
def _safe(text: str) -> str:
    text = PHONE.sub("[redacted]", EMAIL.sub("[redacted]", text))
    if UNSAFE.search(text):
        raise ValueError("Unexpected sensitive content in fixture")
    return text


# Choose deterministic representatives of the observed salary and field shapes.
def _select(pages: dict[str, Snapshot]) -> list[str]:
    variants: dict[tuple, str] = {}
    extras = []
    for job_id, page in pages.items():
        if len(page.jobs) > 1:
            raise ValueError(f"Ambiguous JobPosting for {job_id}")
        if not page.jobs:
            variants.setdefault(("missing posting",), job_id)
            continue
        job = page.jobs[0]
        salary = job.get("baseSalary") or {}
        quantity = salary.get("value") or {}
        value = quantity.get("value")
        kind = value if value in (None, "Negotiable") else "disclosed"
        variants.setdefault((kind, salary.get("currency")), job_id)
        multiple_types = len(job.get("employmentType") or []) > 1
        if not job.get("experienceRequirements") or multiple_types:
            extras.append(job_id)
    if len(variants) > 6:
        raise ValueError("More than six salary or posting variants")
    return list(dict.fromkeys([*variants.values(), *extras]))[:6]


# Derive review facts directly from the sanitized source, independently of the adapter.
def _expected(job_id: str, url: str, job: dict) -> dict:
    salary = job.get("baseSalary") or {}
    quantity = salary.get("value") or {}
    places = job.get("jobLocation") or []
    experience = job.get("experienceRequirements")
    if experience is not None and not isinstance(experience, str):
        experience = json.dumps(experience, ensure_ascii=False, sort_keys=True)
    return {
        "source_job_id": job_id,
        "canonical_url": url,
        "title": job.get("title"),
        "company_name": (job.get("hiringOrganization") or {}).get("name"),
        "salary_raw": quantity.get("value"),
        "currency_raw": salary.get("currency"),
        "period_raw": quantity.get("unitText"),
        "locations_count": len(places) if isinstance(places, list) else 1,
        "date_posted": job.get("datePosted"),
        "valid_through": job.get("validThrough"),
        "employment_type_raw": job.get("employmentType"),
        "experience_raw": experience,
    }


# Write only the sanitized listing, selected details, expected facts and index.
def main() -> None:
    listing = Snapshot(INPUT / "saramin_listing_requests.html")
    pages = {
        path.stem: Snapshot(path)
        for path in sorted(INPUT.glob("*.html"))
        if path.stem.isascii() and path.stem.isdigit()
    }
    links = list(dict.fromkeys(listing.links))
    if not links or not pages:
        raise ValueError("Missing Saramin snapshots or job links")
    lines = [f"<title>{escape(_safe(listing.title))}</title>"]
    # Keep an inert projection, never the executable Next.js state.
    projection = {
        "jobs": [{"detail_url": urljoin(LISTING, link)} for link in links],
        "meta": listing.meta,
    }
    data = _safe(json.dumps(projection, indent=2)).replace("<", r"\u003c")
    lines.append(f'<script type="application/json">{data}</script>')
    if listing.pagination:
        anchors = _safe("".join(listing.pagination))
        lines.append(f'<nav aria-label="pagination">{anchors}</nav>')
    files = {"listing_p1.html": "\n".join(lines)}
    index = [{"url": LISTING, "file": "listing_p1.html"}]
    for job_id in _select(pages):
        page = pages[job_id]
        meta = INPUT / f"{job_id}.meta.json"
        url = json.loads(meta.read_text(encoding="utf-8"))["url"]
        if url not in {urljoin(LISTING, link) for link in links} or not url.endswith(
            f"-{job_id}"
        ):
            raise ValueError(f"Detail URL mismatch for {job_id}")
        name = f"detail_{job_id}.html"
        index.append({"url": url, "file": name})
        html = f"<title>{escape(_safe(page.title))}</title>"
        job = {}
        if page.jobs:
            data = _safe(json.dumps(page.jobs[0], ensure_ascii=False))
            job = json.loads(data)
            data = data.replace("<", r"\u003c")
            html += f'\n<script type="application/ld+json">{data}</script>'
        files[name] = html
        files[f"expected/{job_id}.json"] = json.dumps(
            _expected(job_id, url, job), ensure_ascii=False, indent=2
        )
    files["index.json"] = _safe(json.dumps(index, ensure_ascii=False, indent=2))
    (OUTPUT / "expected").mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (OUTPUT / name).write_text(text + "\n", encoding="utf-8")
    print("Selected details:", ", ".join(item["file"] for item in index[1:]))


if __name__ == "__main__":
    main()
