"""Start the Windows fetch agent for one or more source profiles."""

import argparse
import os
from contextlib import ExitStack
from pathlib import Path

from urllib3.util import SKIP_HEADER

from crawler.agent.server import AgentServer, Route, SiteSession
from crawler.config import load_source_profile
from crawler.fetchers.http import RequestsFetcher


# Keep sessions and rate limiters separate and close them on startup failure.
def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m crawler.agent")
    parser.add_argument("--profile", type=Path, action="append", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    token = os.environ.get("AGENT_TOKEN", "")
    try:
        with ExitStack() as stack:
            routes = []
            for path in args.profile:
                profile = load_source_profile(path)
                # A disabled source must never be fetchable through the agent.
                if not profile.enabled:
                    raise ValueError(f"profile {path} is disabled (enabled: false)")
                session = stack.enter_context(SiteSession())
                session.trust_env = False
                # Suppress the implicit Requests and urllib3 user agents.
                session.headers.clear()
                session.headers["User-Agent"] = SKIP_HEADER
                fetcher = RequestsFetcher(session, profile.http, profile.policy)
                routes.append(Route(
                    profile.source_id, tuple(profile.policy.allowed_domains), fetcher
                ))
            with AgentServer((args.host, args.port), token, routes) as server:
                server.serve_forever()
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
