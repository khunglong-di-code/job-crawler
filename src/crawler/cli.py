"""Command line entry point: run, inspect or verify a crawl."""

import argparse
import logging
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import dotenv_values
from minio.error import MinioException
from urllib3.exceptions import HTTPError

from crawler.config import ConfigError, Settings, load_settings, load_source_profile
from crawler.core.engine import Engine, RunSummary
from crawler.core.recovery import recover_missing
from crawler.core.verdict import load_manifest, verify_manifest
from crawler.fetchers.agent import AgentFetcher
from crawler.fetchers.base import Fetcher
from crawler.fetchers.fixture import FixtureFetcher
from crawler.fetchers.http import RequestsFetcher
from crawler.models import RequestKind, RunStatus, SourceProfile
from crawler.sources.registry import available_sources, get_adapter
from crawler.state.db import connect, frontier_counts, init_schema
from crawler.state.frontier import Frontier
from crawler.storage.base import Storage
from crawler.storage.local import LocalStorage
from crawler.storage.minio import MinioStorage

# Module logger; configured in main().
logger = logging.getLogger(__name__)

# Process exit codes.
EXIT_COMPLETE = 0
EXIT_INCOMPLETE = 1
EXIT_FAILED = 2


# Describe the command line.
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="crawler")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run a crawl or verify its stored results")
    run.add_argument("source", help="source id, for example itviec")
    run.add_argument("--fetcher", choices=["auto", "agent"], default="auto")
    run.add_argument("--storage", choices=["local", "minio"], default="local")
    run.add_argument("--recover", action="store_true",
                     help="requeue finished requests whose output is missing")
    run.add_argument("--env-file", type=Path, default=Path(".env"))
    run.add_argument("--profile-dir", type=Path, default=Path("configs/sources"))
    run.add_argument("--fixtures-dir", type=Path, default=Path("tests/fixtures"))
    run.add_argument("--landing-dir", type=Path, default=Path("var/landing"))

    verify = commands.add_parser("verify", help="check a stored crawl manifest")
    verify.add_argument("source")
    verify.add_argument("--run-id")
    verify.add_argument("--storage", choices=["local", "minio"], default="local")
    verify.add_argument("--env-file", type=Path, default=Path(".env"))
    verify.add_argument("--landing-dir", type=Path, default=Path("var/landing"))
    status = commands.add_parser("status", help="show read-only SQLite queue counts")
    status.add_argument("source")
    status.add_argument("--env-file", type=Path, default=Path(".env"))
    return parser


# Merge the .env file with real environment variables (the latter win).
def _read_env(env_file: Path) -> dict[str, str | None]:
    values: dict[str, str | None] = {}
    if env_file.is_file():
        values.update(dotenv_values(env_file))
    values.update(os.environ)
    return values


# Choose the fetcher; live access needs both the mode and the source's consent.
def _build_fetcher(
    settings: Settings,
    profile: SourceProfile,
    args: argparse.Namespace,
    drop_params: list[str],
    env: dict[str, str | None],
) -> Fetcher:
    if settings.live_mode:
        if not profile.policy.live_enabled:
            raise ConfigError(
                f"CRAWLER_MODE=live but live_enabled is false for {profile.source_id}"
            )
        if args.fetcher == "agent":
            return AgentFetcher(
                env.get("AGENT_URL") or "", env.get("AGENT_TOKEN") or ""
            )
        return RequestsFetcher(requests.Session(), profile.http, profile.policy)
    if args.fetcher == "agent":
        raise ConfigError("--fetcher agent requires CRAWLER_MODE=live")
    return FixtureFetcher(
        args.fixtures_dir / profile.source_id, drop_params=drop_params
    )


# Choose where raw and extracted data are written.
def _build_storage(settings: Settings, args) -> Storage:
    if args.storage == "minio":
        storage = MinioStorage.from_settings(settings)
        storage.ensure_bucket()
        return storage
    return LocalStorage(args.landing_dir)


# Read-only commands must not initialize a bucket or create a state database.
def open_read_storage(
    source: str, storage: str, landing_dir: Path, env_file: Path
) -> Storage:
    """Validate the requested source and open its existing landing zone."""
    if source not in available_sources():
        raise ConfigError(f"unknown source {source!r}")
    if storage == "local":
        return LocalStorage(landing_dir)
    return MinioStorage.from_settings(load_settings(_read_env(env_file)))


# Verify the exact run when supplied, otherwise use today's UTC partition.
def _verify(args: argparse.Namespace) -> int:
    storage = open_read_storage(
        args.source, args.storage, args.landing_dir, args.env_file
    )
    try:
        manifest = load_manifest(
            storage, args.source, args.run_id, datetime.now(timezone.utc).date()
        )
        result = verify_manifest(manifest, storage)
    except ConfigError:
        raise
    except (KeyError, ValueError, OSError, MinioException, HTTPError) as exc:
        print(f"{args.source} FAIL: {type(exc).__name__}")
        return EXIT_INCOMPLETE

    label = "OK" if result.ok else "FAIL"
    print(f"{manifest['run_id']} {label}: {result.reason}")
    return EXIT_COMPLETE if result.ok else EXIT_INCOMPLETE


# Print the result of a run in a short, readable form.
def _print_summary(summary: RunSummary) -> None:
    print(f"run_id        : {summary.run_id}")
    print(f"status        : {summary.status}")
    print(f"stop_reason   : {summary.stop_reason}")
    print(f"requests      : {summary.requests}")
    print(f"pages_fetched : {summary.pages_fetched}")
    print(f"jobs_extracted: {summary.jobs_extracted}")
    print(f"errors        : {summary.errors}")
    print(f"manifest      : {summary.manifest_key}")


# Run the "run" command and return the exit code.
def _run(args) -> int:
    env = _read_env(args.env_file)
    settings = load_settings(env)
    if args.source not in available_sources():
        raise ConfigError(
            f"unknown source {args.source!r}; known: {', '.join(available_sources())}"
        )
    profile = load_source_profile(args.profile_dir / f"{args.source}.yaml")
    # A disabled source must never reach state, storage or the network.
    if not profile.enabled:
        raise ConfigError(f"source {args.source!r} is disabled (enabled: false)")
    adapter = get_adapter(args.source)
    # Tracking params come from the profile, else from the adapter's defaults.
    drop_params = list(profile.url_normalize.drop_params) or list(
        getattr(adapter, "drop_params", [])
    )

    fetcher = _build_fetcher(settings, profile, args, drop_params, env)
    storage = _build_storage(settings, args)

    # Open the state database, creating its folder and tables when needed.
    settings.sqlite_db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(str(settings.sqlite_db_path))
    init_schema(conn)
    try:
        frontier = Frontier(
            conn, max_attempts=profile.http.max_attempts, drop_params=drop_params
        )
        now = datetime.now(timezone.utc)
        if args.recover:
            count = recover_missing(frontier, storage, profile.source_id, now)
            print(f"recovered     : {count} request(s) requeued")
        engine = Engine(profile, adapter, fetcher, conn, frontier, storage)
        # A short random suffix keeps ids unique even within one second.
        run_id = f"{profile.source_id}-{now:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
        summary = engine.run(run_id)
    finally:
        conn.close()

    _print_summary(summary)
    if summary.status == RunStatus.COMPLETE:
        return EXIT_COMPLETE
    if summary.status == RunStatus.INCOMPLETE:
        return EXIT_INCOMPLETE
    return EXIT_FAILED


# Inspect state independently of storage credentials and live mode.
def _status(args: argparse.Namespace) -> int:
    if args.source not in available_sources():
        raise ConfigError(f"unknown source {args.source!r}")
    path = os.environ.get("SQLITE_DB_PATH") or _read_env(args.env_file).get(
        "SQLITE_DB_PATH"
    )
    if not path or not path.strip():
        raise ConfigError("SQLITE_DB_PATH must be set")
    try:
        counts = frontier_counts(Path(path.strip()), args.source)
    except sqlite3.Error as exc:
        raise ConfigError(f"Cannot read SQLite frontier: {exc}") from exc
    states = ("pending", "in_progress", "done", "dead")
    print("kind", *states, sep="\t")
    for kind in RequestKind:
        print(kind, *(counts.get((kind, state), 0) for state in states), sep="\t")
    return EXIT_COMPLETE


# Program entry: parse arguments, run, turn expected errors into a message.
def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "status":
            return _status(args)
        if args.command == "verify":
            return _verify(args)
        settings_level = _read_env(args.env_file).get("LOG_LEVEL") or "INFO"
        logging.basicConfig(level=str(settings_level).upper())
        return _run(args)
    except (ConfigError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILED
