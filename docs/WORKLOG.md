# Work log

Newest entries first. Every task adds an entry before it is reported as done
(see section 9 of `AGENT.md`): problem, what changed and why, how it was
verified, what is left, what to check first.

## 2026-12-19 · Repository README

- Renamed the root SYSTEM_DESIGN.md to README.md for GitHub and removed its ignore rule. Preserved the old local README in ignored scratch/README-before-rename.md.
- cmp confirmed both the backup and the renamed file match their originals. No runtime changes or pytest run. Check GitHub rendering after the user pushes.

## 2026-12-19 · Rename shared DAG file

- The ITviec filename obscured multi-source daily and backfill generation. Renamed it to dags/crawler_dags.py and updated tests/unit/test_dags.py and docs/SYSTEM_DESIGN.md links. Historical reports retain the original path.
- cmp against HEAD confirmed identical DAG code. Initial tests lacked python on the subprocess PATH. After activating .venv, python -m pytest tests/unit/test_dags.py -q -rs -p no:cacheprovider passed 19 and skipped one because Airflow is absent.
- Check DAG discovery in Airflow after deployment. No services started.

## 2026-12-19 · Daily and backfill results

- Updated root SYSTEM_DESIGN.md sections 1.2 and 1.4 with live status and separate daily and backfill outcomes.
- Checked local Airflow crawl and verify_run logs and read-only SQLite queries. Latest manual daily runs passed after a Saramin rerun, with 194 requests and 178 extracted jobs. Documentation only, no pytest run.
- Backfill completion is operator-reported. Check its MinIO manifests before adding counts.

## 2026-12-19 · Crawl response flow

- The request path made job sites look like destinations. Updated root SYSTEM_DESIGN.md sections 2.1, 2.2 and 4 to show response validation, raw storage and extraction in order.
- Checked engine.py and ran python3 /tmp/render_root.py locally. All 15 diagrams rendered. No runtime change or pytest run. See section 3.9 for error paths omitted from the overview.

## 2026-12-19 · Consolidate Git ignore rules

- Local exclusions in the pytest cache could not affect root paths. Moved them to the root .gitignore, scoped test/ separately from tests/, and excluded local .agents/ and .codex/ directories.
- Removed redundant .gitignore files in .pytest_cache and .venv-win. The tools can recreate them. Check root rules first.
- find located one remaining file. git check-ignore and git status confirmed local directories are ignored and tests remain visible. git diff --check passed for .gitignore. No runtime changes or pytest run.

## 2026-12-19 · Root system design diagrams

- Reduced crossing arrows in SYSTEM_DESIGN.md with top-down step connectors, separate deployment and engine views, and daily and backfill diagrams.
- Initially edited docs/SYSTEM_DESIGN.md, a separate untracked version. Its layout edits remain because no original snapshot was available.
- Ran python3 /tmp/render_root.py with local Mermaid and headless Chrome. All 14 diagrams rendered. No runtime changes or pytest run.
- Check the root file first. A separate copy appeared under task for agent/ during editing. Viewer settings may override step routing.

## 2026-12-19 · System design handoff

- Reworked docs/SYSTEM_DESIGN.md for handoff. Separated the function map,
  DAG flows, deployment, SQLite states, traceability and incremental cutoff
  into seven diagrams. Removed internal development notes and kept the
  Windows HTTP service contract.
- Checked local Markdown links, diagram structure, DAG IDs, cron schedules
  and profile budgets with Python. No runtime changes or service calls.
  Mermaid rendering was unavailable locally. Preview the diagrams in the
  target Markdown viewer before distribution.

## 2026-12-19 · TASK-13 · Manual backfill and read-only status

- Daily limits can miss older listings. Added three configs/backfill
  profiles (30 pages, 650 requests, 5400 seconds, old-page cutoff off)
  without changing daily profiles. Reused dags/crawl_itviec_daily.py for
  paused manual DAGs with a daily-run guard and two-hour task timeouts.
- Rejected guard alone because a daily crawl could start after the check.
  Both crawl commands use a nonblocking per-source lock beside SQLite.
- Added status in cli.py and a read-only grouped query in state/db.py.
  Updated README, docs/SYSTEM_DESIGN.md and docs/TASK-13-review-for-Claude.md.
- `python -m pytest tests/unit/test_dags.py tests/unit/test_status.py -q -rs`
  passed 22 with one DagBag skip. Unit and default pytest runs with
  `--ignore=tests/unit/test_cli.py --deselect=tests/unit/test_smoke.py::test_env_config`
  each passed 457 plus 23 subtests, skipping DagBag (Airflow unavailable).
  Omitted the real environment smoke check. All 17 CLI tests passed
  separately with the temporary filename changed to settings.fixture.
  `python -m crawler status --help` and README diff checks passed.
- Check the worker's list-runs syntax and flock availability before use.
  No live traffic, service commands or DAG operations. Pending counts are
  source-wide and cannot establish complete coverage after a page cap.

## 2026-12-19 · TASK-12 · Cross-run listing cutoff

- A single page could miss new jobs. Added the disabled-by-default
  stop_after_old_pages budget and CAUGHT_UP in models.py and config.py.
  Live ITviec, Saramin and JobOKO use 5 pages, 100 requests, 3600 seconds
  and 2 consecutive old pages. Updated README, docs/SYSTEM_DESIGN.md
  and docs/TASK-12-review-for-Claude.md.
- core/engine.py checks state/frontier.py detail keys before enqueue.
  Rejected resetting every pagination row up front because previously
  reached pages would still be pending after the cutoff.
- core/verdict.py needed an explicit CAUGHT_UP entry in its allow-list.
  No change to API_PAGE or existing offline profiles.
- Added test_caught_up.py and extended state, config, profile and verdict
  tests. `python -m pytest tests/unit/test_caught_up.py -q` passed 8.
  `python -m pytest -q --ignore=tests/unit/test_cli.py --deselect=tests/unit/test_smoke.py::test_env_config -rs`
  passed 444 plus 23 subtests, one Airflow skip, one real environment
  smoke check omitted. Separately ran 17 CLI tests successfully in a
  temporary copy using settings.fixture to avoid environment files.
- Check newest-first ordering first. Fixture evidence is insufficient
  for all three sources. Pinned jobs and request caps may hide new jobs.
  No live checks, service changes or scheduler changes.

## 2026-12-19 · Git ignore rules

- Extended `.gitignore` for local Python environments, tool caches, logs,
  Airflow runtime files and Windows metadata. Kept examples and fixtures visible.
- `git check-ignore` confirmed 14 ignored and 7 visible paths.
  `git diff --check -- .gitignore` passed. `git ls-files -ci --exclude-standard`
  found no tracked matches. No runtime changes or pytest run.
- Check `git status --short` before staging new files outside ignored paths.

## 2026-12-19 · TASK-11 · Operational follow-ups (done by Claude, Codex out of budget)

- **Problem:** `enabled` was parsed in `config.py` but never used, so a source
  marked disabled could still run. VietnamWorks live had just returned HTTP 403
  and had to be switched off safely. The default agent on 8765 was an old
  single-source build while the DAGs need `sources` in `/health`.
- **Changes:** `cli.py` refuses a disabled profile (exit 2) before state or
  storage; `agent/__main__.py` refuses to load one; `run_agent_windows.ps1` loads
  only live profiles without `enabled: false`; `dags/crawl_itviec_daily.py` builds
  DAGs only when the live profile exists and is enabled (fail closed, no file
  means no DAG); `configs/live/vietnamworks.yaml` is `enabled: false` with a dated
  comment; `check_agent` prints a clear instruction when `/health` has no
  `sources`. README section 3d and `docs/SYSTEM_DESIGN.md` updated.
- **Rejected:** retrying VietnamWorks with other bodies or headers (that would be
  working around a block); deleting the VietnamWorks DAG from Airflow metadata
  (it simply stops being generated).
- **Verified:** `python -m pytest -q` gives 442 passed, 1 skipped (DagBag needs
  Airflow). New tests: disabled profile in CLI and agent, DAG list without
  VietnamWorks, old-agent message from the health gate.
- **Left:** the user must stop agents on 8765/8766, start the multi-source agent,
  trigger ITviec, Saramin and JobOKO once through the scheduler on the main
  state, then unpause. Set `FERNET_KEY`. Backfill and `detail_refresh_days` wait.

## 2026-12-19 · TASK-10 · Live trial and decision for Claude

- Updated `docs/TASK-10-review-for-Claude.md` with the three run IDs,
  verified outputs and pending port decision. Windows sync and worker
  rebuild succeeded. Direct Windows and agent trials each yielded 45 jobs.
- Ran `airflow dags test` separately for Saramin, JobOKO and ITviec on
  the worker with port 8766 and isolated SQLite. All nine tasks passed.
  MinIO readback confirmed 48 raw and 45 extracted objects, zero errors.
  Each one-page sample stopped at MAX_PAGES. VietnamWorks returned 403
  during direct testing and was excluded from the DAG trials.
- Check default worker health first. Port 8765 lacks the sources list.
  The existing ITviec schedule is active. Claude should decide the port
  transition before the next run. No schedules changed. Scheduler and
  Celery with the new agent remain unverified. Review empty Fernet setting.

## 2026-12-19 · TASK-10 · Four-source Windows agent and Airflow DAGs

- A single ITviec policy refused the other hosts. Updated
  `src/crawler/agent/__main__.py` and `server.py` for repeated profiles,
  unique routing, isolated fetchers, serialized upstream access and sorted
  health IDs. Rejected a merged allow-list because it loses per-source limits.
- Added Saramin, JobOKO and VietnamWorks profiles in `configs/live/` with
  one page, three-second delay and 20/15/2 request limits respectively.
  Updated `scripts/run_agent_windows.ps1` and added `scripts/sync_to_windows.ps1`
  for scoped robocopy and editable reinstall. Avoid running from a WSL share.
- Generated four paused-on-creation DAGs in `dags/crawl_itviec_daily.py`
  starting at 01:00 Vietnam time with 30-minute offsets. Rejected HTTP
  status alone for readiness because the requested source may be absent.
  Updated README and `docs/TASK-10-review-for-Claude.md`.
- Extended `tests/unit/test_fetcher_agent.py` and `tests/unit/test_dags.py`.
  `python -m pytest tests/unit -q` and `python -m pytest -q` each passed
  440 tests and 23 subtests with one DagBag skip (Airflow unavailable).
  Loopback used fake upstreams. No external calls or service launches.
- PowerShell unavailable locally. Check the Windows mirror destination
  first because /MIR removes stale src/configs files. Confirm four health
  IDs from the rebuilt worker before each approved manual trial. Real
  Windows sync, Airflow import, scheduler and upstream results remain untested.

## 2026-12-19 · TASK-09 · Coverage and search field review

- Repeated IDs cannot establish full coverage. Removed NO_NEW_JOBS from
  natural completion in `core/engine.py` and added the constructor comment.
  Updated `core/verdict.py` and README so only clean INCOMPLETE samples
  stopped by MAX_PAGES or NO_NEW_JOBS pass verification. A passing sample
  cannot establish removal. Rejected legacy COMPLETE / NO_NEW_JOBS.
- Removed four unnecessary contact and account fields in
  `configs/sources/vietnamworks.yaml`. Ran `python scripts/build_vietnamworks_fixtures.py`
  to refresh POST identities in `tests/fixtures/vietnamworks/index.json`.
  Keeping the old index would break body-based lookup. Builder scrubbing
  remains intact. SHA-256 checks confirmed 15 unchanged response and expected
  files. Checked all four indexed bodies for 111 fields and no excluded names.
- Added engine, verdict and VietnamWorks regression tests. Existing Saramin
  and JobOKO tests assert the stop reason only. The five targeted suites
  passed 120 tests. `python -m pytest tests/unit -q` and `python -m pytest -q`
  each passed 429 tests and 23 subtests, skipping one. Confirmed missing
  Airflow with `python -m pytest tests/unit/test_dags.py -q -rs` (8 passed).
- Check the stored status before interpreting verify success. Old manifests
  were not rewritten. See `docs/TASK-09-review-for-Claude.md`.

## 2026-12-19 · TASK-08 · VietnamWorks offline search

- Search pages contain multiple partial jobs without separate detail requests.
  Added `sources/vietnamworks.py`, registered it in `sources/registry.py`
  and added `configs/sources/vietnamworks.yaml` with offline POST defaults.
  Surveyed pages 0, 1, 2, 10 and 11. The union of 115 hit field names is
  the default retrieveFields and must be checked against a live answer
  when approved. No external requests were made.
- `core/engine.py` calls the optional listing_records hook for API_PAGE,
  restores the configured POST content type, resets API rows on subsequent
  runs and stores deduplicated batches under existing request keys. ID/URL
  conflicts reject the batch. HTML adapters retain the original path.
- `scripts/build_vietnamworks_fixtures.py` produced 11 sanitized hits and
  four pages under `tests/fixtures/vietnamworks/`. Updated README and
  `docs/TASK-08-review-for-Claude.md` with IDs and replay boundaries.
- Rejected the detail API because it requires authorization.
- Rejected stitching pages 1 and 10 together because it falsifies pagination.
- Reused FixtureFetcher because request_key already includes the POST body.
- Ran `python scripts/build_vietnamworks_fixtures.py` and verified all 16
  hashes with `sha256sum -c` after rebuilding. Contact and secret grep
  returned no matches. `python -m pytest tests/unit/test_vietnamworks_adapter.py -q`
  passed 19. `python -m pytest tests/unit -q` and `python -m pytest -q`
  each passed 418 tests and 23 subtests, skipping one Airflow test.
- Check default replay first (7 jobs, no errors, MAX_PAGES). Isolated runs
  seeded at 10 and 11 are COMPLETE via LAST_PAGE and EMPTY_PAGE. No full
  traversal was tested. Use separate state for changed queries to avoid
  replaying old API bodies. Recovery checks extracted files only for DETAIL.

## 2026-12-19 · TASK-07 · Offline JobOKO adapter

- JobOKO lacked offline discovery and extraction. Copied 44 approved inputs
  into ignored `scratch/joboko-src/`. A streaming survey found 10 distinct
  jobs per page, no overlap, no listing JSON-LD and forward links to 2, 3, 4.
- Added `scripts/build_joboko_fixtures.py` and `tests/fixtures/joboko/` with
  three listings and six salary variants including two without bounds.
  Added `src/crawler/sources/joboko.py`, registered it in `registry.py` and
  added `configs/sources/joboko.yaml` with live disabled. Preserve raw postings,
  reject conflicting slugs and stop on repeated IDs within a run.
- Rejected the generic industry canonical because it loses the search filter.
- Rejected `page=` because all three next links use `p=`. No verified last page.
- Updated README and `docs/TASK-07-review-for-Claude.md` with sample evidence.
- Ran `python scripts/build_joboko_fixtures.py` twice. `sha256sum -c` verified
  16 identical files. Grep found no matching contacts, credentials or extra
  scripts. `python -m pytest tests/unit/test_joboko_adapter.py -q` passed 28.
  `python -m pytest tests/unit -q` and `python -m pytest -q` each passed 399
  tests and 23 subtests with one skip. `python -m pytest tests/unit/test_dags.py
  -q -rs` confirmed missing Airflow (8 passed, 1 skipped).
- Check the local manifest first. The page cap gives INCOMPLETE / MAX_PAGES
  with 33 requests, 6 extracted jobs and 24 missing details by design.
  Review repeated-page completion before live use. No external requests.

## 2026-12-19 · TASK-06 review handoff

- Consolidated the adapter and addendum evidence in
  [the Claude handoff](TASK-06-review-for-Claude.md) for repository review.
- Checked the report against the recorded offline results and confirmed the
  link target exists. No runtime change or test rerun for this documentation.
- Direct delivery was unavailable. Check the provisional page parameter first.

## 2026-12-19 · TASK-06 addendum · Saramin listing metadata and pagination

- **Problem** — The Next control has no href. Page numbers and the matching
  job list are embedded in the Next.js payload.
- **Evidence** — Scanned the approved listing in 8 KiB chunks. The two JSON-LD
  declarations describe Organization and WebSite. No ItemList was present.
  The script with current_page 1 and last_page 5 has 15 unique job detail_url
  values matching all 15 metadata URLs. It reports total 63 and per_page 15.
- **Changes** — Updated `src/crawler/sources/saramin.py` to read only meta and
  detail_url from that script. Keep query filters, replace the configured page
  parameter, stop at or beyond last_page or when no IDs are new in this run.
  The engine retains control of the page budget. Set options.page_param to
  page in `configs/sources/saramin.yaml`. Updated README and adapter tests.
  `scripts/build_saramin_fixtures.py` emits only the required inert JSON
  projection, title and navigation in `tests/fixtures/saramin/listing_p1.html`.
  The five selected detail pages are unchanged.
- **Rejected** — Scanning all scripts for job URLs included an unrelated job.
- **Verification** — `python scripts/build_saramin_fixtures.py` succeeded.
  Recursive grep found no secret or contact patterns. The Saramin test file
  passed 27 tests. Both `python -m pytest tests/unit -q` and `python -m pytest -q`
  passed 371 tests and 23 subtests. DagBag skipped because Airflow is absent.
  Only the previously approved test loopback was used.
- **Open question** — Does selecting page 2 in the browser actually use
  `page=2`? The user must confirm this before relying on the parameter.
  The default is provisional. Live remains disabled. The only real listing
  fixture is page 1, so tests use synthetic metadata for subsequent pages.

## 2026-12-19 · TASK-06 · Offline Saramin adapter and sanitized fixtures

- **Problem** — Build a second HTML adapter without using live access or the
  API. The listing exposes 15 numeric job slugs. The JSON-LD identifier
  differs from the slug suffix, so use the suffix as a string.
- **Inputs** — Copied only the approved listing, reference JobPosting JSON and
  15 HTML/metadata pairs into ignored `scratch/saramin-src/`. Inspected title,
  job anchors, navigation attributes, JSON-LD types and field shapes using
  small streaming scripts. All 15 details had one posting. Fourteen salaries
  were negotiable and one was disclosed. None were absent.
- **Changes** — `scripts/build_saramin_fixtures.py` streams HTML in 8 KiB text
  chunks and reconstructs the slim listing, details, index and review facts
  under `tests/fixtures/saramin/`. Selection covers VND negotiable (2142422),
  USD negotiable (2146486), a disclosed VND range (2149146), no experience
  field (2147762) and multiple employment types (2148541).
  `src/crawler/sources/saramin.py` checks links and posting structure,
  rejects ID collisions, extracts the complete fixture JobPosting and keeps
  source values raw. Registered in `sources/registry.py`. Added the offline
  one-page profile in `configs/sources/saramin.yaml`, README commands and
  `tests/unit/test_saramin_adapter.py`. Missing posting and salary cases use
  in-memory test data.
- **Rejected** — Guessing a page parameter from page_size would invent an
  unsupported request. All six pagination anchors lack href, including Next.
- **Verification** — `python scripts/build_saramin_fixtures.py` reproduced
  identical hashes. Recursive case-insensitive grep found no secret markers,
  email or phone patterns. `python -m pytest tests/unit/test_saramin_adapter.py -q`
  passed 20 tests. `python -m pytest tests/unit -q` and `python -m pytest -q`
  each passed 364 tests and 23 subtests, with one DagBag skip (no Airflow).
  Only the approved existing loopback tests used sockets. The fixture CLI
  with temporary SQLite and local storage returned 1, INCOMPLETE / MAX_PAGES,
  16 requests, 5 extracted jobs and 10 missing detail fixtures.
- **Open question** — What exact URL and parameter does the page-2 control
  generate? Check an approved page-2 URL and markup first. The user paused
  pagination until evidence is available. No next request is generated.
  Cross-page detection of no new IDs remains deferred with pagination.
  Keep live access disabled. Expected facts come from the same postings
  and are not independent ground truth.

## 2026-12-19 · TASK-05 · One-shot front-page samples

- **Problem** — Determine which of three approved home pages could supply
  raw samples for adapter review without retrying or following redirects.
- **Changes** — Extended `scripts/probe_sources.py` with `--fetch-front` to
  reuse TASK-03 transport and classification. Read cached root restrictions,
  checked full bodies and challenge headers, and reserved `scratch/samples/`
  for unmarked HTTP 200 responses only. Updated README and added fake-session
  coverage in `tests/unit/test_probe_sources.py`.
- **Verification** — `python -m pytest tests/unit/test_probe_sources.py -q`
  passed 8 tests. Both `python -m pytest tests/unit -q` and `python -m pytest -q`
  returned 344 passed, 1 skipped and 23 subtests passed. Airflow is absent.
- **Result** — Ran `python scripts/probe_sources.py --fetch-front` once in WSL.
  VietnamWorks denied access (403). Saramin returned 200 with a challenge
  marker. JobOKO redirected (302) to https://vn.joboko.com. No sample or new
  JSON report was written.
- **Rejected** — Following the redirect or retrying would exceed the URL scope.
- **Next** — Review site terms and authorized data access first. A marker can
  occur in ordinary HTML, so the Saramin response alone cannot prove a block.
  No raw samples are available for fixture preparation.

## 2026-12-18 · TASK-04 · Verify bounded samples before accepting a DAG run

- **Problem** — The previous clean sample hit MAX_PAGES and exited 1. Airflow
  reported a failure even though all listed outputs existed.
- **Changes** — Added manifest selection, a pure verdict and Storage checks in
  `src/crawler/core/verdict.py`. Added read-only `verify` in `src/crawler/cli.py`.
  Natural COMPLETE and INCOMPLETE / MAX_PAGES require zero errors, no pending
  or in-progress requests and every listed raw and extracted object. The user
  confirmed that pending retries must fail even when errors are still zero.
  The existing run command and persisted status are unchanged.
- **DAG** — `dags/crawl_itviec_daily.py` forwards only codes 0 and 1 to
  verification and passes the crawler run ID via XCom. Creation defaults to
  paused. README covers the CLI, manual test, scheduler and stop procedure.
- **Quality** — `scripts/check_sample_quality.py` counts repeated source IDs
  and missing raw fields without modifying extracted data.
- **Rejected** — Accepting all exit codes of 1 would hide blocked runs.
- **Rejected** — Verifying the latest run in the DAG risks selecting another
  sample during concurrent manual work or across UTC midnight.
- **Verification** — `python -m pytest tests/unit -q` and `python -m pytest -q`
  each returned 341 passed, 1 skipped, 23 subtests passed. Tests cover verdict,
  CLI, shell exit handling and a temporary local sample. DagBag skipped because
  Airflow is absent. Offline fixture run and verify both exited 1 as expected
  for INCOMPLETE / NO_NEXT with 35 errors. Quality exited 0 with six records,
  no duplicate IDs, and six empty raw identifiers.
- **Next** — Check the rebuilt worker's CLI and matching agent configuration
  first. After approval, test the paused DAG manually and inspect its exact
  manifest before enabling scheduling. Worker, scheduler and live storage
  remain unverified for this change. Existing SQLite state can reduce new jobs.

## 2026-12-18 · Lead review of TASK-03 probe and TASK-02 live run (Claude)

- **Problem:** plain requests from WSL to ITviec return HTTP 403 with
  `server: cloudflare`, `cf-mitigated: challenge` and the page title "Just a
  moment...". Windows Python reached ITviec, so a Windows-side transport was
  needed.
- **Probe (TASK-03, one run from WSL):** VietnamWorks 403 on robots.txt (nginx);
  TopCV and NodeFlair robots.txt 200 but front page 403 (Cloudflare challenge);
  JobOKO certificate hostname mismatch (site-side, verification stays on);
  LinkedIn connection cut and its terms forbid automated collection; Saramin
  robots.txt 200 (14 Disallow lines, root allowed), front page not probed.
- **Solution (TASK-02):** Airflow schedules, a fetch agent on Windows
  (`python -m crawler.agent`, loopback only, token required) makes the HTTP
  requests with the existing `RequestsFetcher`, and the Docker worker uses
  `AgentFetcher`. An agent outage releases the claimed request without using
  an attempt and ends the run FAILED.
- **Verified (Codex report, `docs/TASK-02-review-for-Claude.md`):** one live DAG
  run: 21 requests, 1 listing page, 20 jobs, 0 errors, 21/21 raw and 20/20
  extracted objects on MinIO. Manifest INCOMPLETE / MAX_PAGES, so the DAG showed
  `failed` because of exit code 1.
- **Rejected:** trying request variants (headers, TLS, proxies, browsers) to get
  past the challenge. That would bypass the site's bot protection.
- **Left / risks:** success rule and `verify` step (TASK-04); worker image must
  be rebuilt; the schedule stays paused until one approved scheduler run.
