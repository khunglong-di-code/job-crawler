Coding Rules & Coding Conventions — Crawler Platform
1. Scope and authority
- Project: crawler-platform; Python 3.12+, package src/crawler/, Ubuntu WSL.
- MVP: ITviec, VietnamWorks, Saramin, JobOKO. Modular monolith + source adapters; SQLite operational state; MinIO landing zone; Airflow orchestration.
- Read this file, README and relevant architecture/normalization documents before working. Use the latest user-approved architecture and decisions; if documents conflict, report the conflict rather than inventing a resolution.
- This file governs coding practices, not approval of pending architecture decisions. Do not rename the repository, restructure packages, change interfaces or add infrastructure without explicit authorization.
2. Working agreement with the developer
The developer is learning by implementing components incrementally. Codex assists, rather than autonomously completing the project.
- For explanation or review requests: read only; explain in Vietnamese, with English technical terms where useful. Do not edit files.
- For implementation requests: change only the explicitly authorized component/files and the directly relevant tests. If additional changes are needed, explain why and request approval first.
- Before editing, summarize responsibility, inputs/outputs, dependencies, planned files and verification. Keep changes small and understandable.
- Do not implement future phases, generate the entire project, silently refactor unrelated code, overwrite existing work or create unnecessary skeleton files.
- Prefer a short explanation or code example when the developer wants to implement manually. Do not apply a sample automatically.
- Preserve existing uncommitted changes. Inspect git status --short and relevant files before edits. Never reset, discard, commit, push or delete user work without permission.
- Do not install dependencies, modify .env, start infrastructure, access live source sites or run destructive commands without explicit approval. Offline tests and read-only repository inspection are allowed for the requested task.
- After implementation, report changed files, key decisions, commands/tests actually run, results, limitations and any remaining work. Never claim a test passed if it was not run.
3. Python conventions
- Follow PEP 8 and PEP 257. Use four spaces, UTF-8, LF, no tabs or trailing whitespace. Target 88 characters per line; break long expressions naturally.
- snake_case: modules, functions, methods, variables. PascalCase: classes, dataclasses, enums. UPPER_SNAKE_CASE: constants. Prefix non-public helpers with _.
- Use clear English identifiers (source_job_id, fetch_result, canonical_url), not abbreviations without context. Avoid shadowing built-ins (id, list, type).
- Prefer double quotes, f-strings and pathlib.Path. Use context managers for files, database connections/transactions and other managed resources as appropriate.
- Group imports: standard library, third party, local package; separate groups with blank lines. Prefer absolute imports from crawler; no wildcard imports or sys.path hacks.
- Add type hints to function parameters and returns; use list[str], dict[str, ...], T | None. Use Any only when justified at external data boundaries.
- Prefer dataclasses for typed data contracts where consistent with approved design. Use field(default_factory=list) for mutable defaults. Avoid mutable default arguments.
- Public modules/classes/functions should have concise English docstrings when behavior is not obvious, documenting contract, important errors and side effects. Comments explain why, not restate code. Do not put Vietnamese prose in identifiers.
- Keep functions focused. Prefer composition, early returns and straightforward control flow; avoid speculative abstractions, unnecessary inheritance and premature optimization.
- No new formatting/linting dependencies or configuration without approval. Match existing tooling when configured.
4. Module boundaries
Location	Responsibility
src/crawler/models.py	Shared typed data contracts
src/crawler/config.py	Load and validate configuration
src/crawler/core/	Orchestration, shared policy and crawler logic
src/crawler/fetchers/	HTTP and offline fixture fetching
src/crawler/sources/	Source-specific adapters and extraction rules
src/crawler/normalize/	Shared normalization helpers
src/crawler/state/	SQLite schema, repository and persistent state
src/crawler/storage/	Storage abstraction and implementations
configs/sources/	Source profiles (YAML)
dags/	Airflow scheduling and orchestration only
tests/	Unit, integration, regression and fixtures


Paths describe intended responsibilities; do not create all modules in advance. Keep the existing src layout.
- Core must not depend on source-specific selectors, URLs, pagination or salary rules. Source-specific logic belongs to adapters/profiles.
- Adapters consume fetched content and return typed results; no HTTP, database or object-storage side effects inside adapters. Normalizers and parsers should be deterministic and testable in isolation.
- Fetchers handle transport; storage handles persistence; state repositories own SQL and transaction boundaries. Avoid circular imports and hidden global state.
- Inject dependencies at composition boundaries (CLI/runner). No network calls, filesystem writes or database initialization during module import.
- Support GET and POST request contracts, including body identity for API pagination. Do not assume all sources have a separate detail page.
5. Configuration, crawling and data integrity
- Load source-specific values from YAML, environment-specific values/secrets from environment or approved secret store. Validate required configuration early; fail closed for live access. Never hard-code credentials.
- Default to fixture/offline mode. Respect approved access policy, allowed domains, request budgets, timeouts and per-source rate limits. No bypass of access restrictions, login, proxy or challenge systems. Do not enable live crawling without permission.
- Preserve original raw values and traceability (source, run_id, raw_key where applicable). Source IDs are strings, preserving leading zeros. Detect ID/URL collisions; do not silently merge them.
- Keep absent values as None, not invented zero/empty defaults. Use Decimal for normalized salary values; validate finite positive amounts and bounds. Preserve currency, period and provenance; never silently convert currency or annual salary. Follow approved normalization rules and preserve warnings for ambiguity.
- Preserve date-only precision and timezone information; use timezone-aware timestamps for instants. Do not infer full JD from schema presence or map unknown employment codes without evidence.
- Deduplicate by approved stable request/job identities, not titles. Pagination completion requires verified terminal evidence; unexpected repetitions, limits, access failures or invalid schema must not be silently reported as successful full coverage. Never infer deletion from an incomplete run.
- Maintain durable progress and deterministic output keys. A task must not become DONE while its required data exists only in memory. Publish completion manifest only after required outputs are durable. Follow the approved transaction and recovery contract; document unresolved details before implementing them.
6. Error handling and logging
- Catch specific expected exceptions at appropriate boundaries. Never use bare except, silently swallow errors or turn unknown failures into successful empty results.
- Distinguish transport, access, validation, parsing, configuration and storage failures. Retry only approved transient failures, at one designated retry layer; avoid nested retry multiplication. Preserve cause with raise ... from exc when wrapping.
- Use module loggers (logging.getLogger(__name__)) and parameterized logging, e.g. logger.info("Run started: %s", run_id). Configure logging at entry points, not in libraries.
- Include source/run/task context when available. Use DEBUG for diagnosis, INFO for lifecycle, WARNING for recoverable anomalies, ERROR for failures. No secrets, cookies, auth headers, full raw bodies or sensitive data in logs.
- Use SQL placeholders for values, explicit transaction boundaries and context-appropriate connection cleanup. Keep transaction duration short; no HTTP requests inside a database transaction.
7. Testing conventions
- Use pytest with files test_*.py, functions test_<behavior>. Follow Arrange–Act–Assert; use descriptive parameterization and fixtures.
- tests/unit/: pure logic and small components; tests/integration/: component interactions and persistence; tests/regression/: observed source edge cases and previous bugs; tests/fixtures/<source>/: sanitized offline HTML/JSON samples.
- Default tests must not require live internet, credentials, Airflow or MinIO. Use fake fetchers, tmp_path, temporary SQLite databases and injected clocks when needed. Real infrastructure tests require explicit opt-in.
- Test happy paths, empty/malformed input, missing fields, duplicates, boundary conditions and failure/recovery behavior relevant to the component. Assert behavior, not private implementation details.
- Preserve existing smoke tests. Do not weaken assertions, skip failing tests or modify fixtures solely to make tests pass.
- From repository root with .venv activated: python -m pytest tests/unit -q for unit tests, python -m pytest -q for the default offline suite. Report any test not executed and why.
8. Security, Git and definition of done
- Do not commit .env, credentials, local DB files, virtual environments, caches, logs or unsanitized captured responses. Inspect fixtures for tokens and personal data before adding to Git.
- Keep changes scoped and diffs reviewable. Suggest Conventional Commits (feat:, fix:, test:, docs:, refactor:, chore:); commit only with permission.
- A component is done when its authorized scope is implemented, contracts and boundaries are respected, relevant offline tests pass, existing behavior is preserved, and any changed behavior or limitations are documented.
- If a requirement is ambiguous, stop before changing the affected contract and present the smallest decision needed. Do not silently invent data fields, source semantics or acceptance criteria.
9. Work log and README (required for every task)
- Keep `docs/WORKLOG.md` up to date. Before you report a task as done, append one entry at the top (newest first) in this shape: date (UTC), task name, what the problem was, what you changed and why (files and key decisions), how you verified it (commands and results), what is left undone or risky, and what a future reader should check first.
- Describe the actual solution, not only the intention. Record dead ends and rejected approaches in one line each, so nobody repeats them.
- Update `README.md` whenever behaviour, commands, configuration or architecture change. Do not leave the README describing an older state.
- Never write secrets, tokens, cookies or personal data into the work log or README.
