"""Daily and manual bounded crawls through the Windows agent.

This file only schedules the work. The crawling itself is done by the
crawler package (python -m crawler run ...), so scheduling and crawler
logic stay separate.
"""

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Folders inside the Airflow image (see airflow/Dockerfile).
CRAWLER_HOME = "/opt/crawler"

# Business time zone of the schedule.
VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")

SCHEDULES = (
    ("itviec", "0 1 * * *"),
    ("saramin", "30 1 * * *"),
    ("joboko", "0 2 * * *"),
    ("vietnamworks", "30 2 * * *"),
)


# Fail closed: a source gets a DAG only when its live profile exists and is enabled.
def _live_enabled(source: str) -> bool:
    folders = (
        Path(CRAWLER_HOME) / "configs" / "live",
        Path(__file__).resolve().parent.parent / "configs" / "live",
    )
    for folder in folders:
        path = folder / f"{source}.yaml"
        if path.is_file():
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return data.get("enabled", True) is True
    return False


# Fail closed if the daily run list cannot be checked or is nonempty.
def _guard_command(source: str) -> str:
    daily = f"crawl_{source}_daily"
    return (
        f"runs=$(airflow dags list-runs -d {daily} --state running -o json) || {{ "
        f'echo "Cannot check {daily}. Backfill stopped." >&2; exit 1; }}\n'
        "python -c 'import json, sys; "
        "sys.exit(0 if json.load(sys.stdin) == [] else 1)' "
        '<<< "$runs" || { '
        f'echo "{daily} is running or its status is invalid. '
        'Wait before starting backfill." >&2; exit 1; }'
    )


# Bind each source to its own commands and XCom lookup at DAG parse time.
def _build_dag(source: str, schedule: str | None) -> DAG:
    backfill = schedule is None
    folder = "backfill" if backfill else "live"
    crawl_id = f"crawl_{source}"
    with DAG(
        dag_id=f"backfill_{source}" if backfill else f"crawl_{source}_daily",
        description=f"Crawl {source} into the MinIO landing zone",
        schedule=schedule,
        start_date=datetime(2026, 12, 1, tzinfo=VIETNAM),
        catchup=False,
        is_paused_upon_creation=True,
        max_active_runs=1,
        default_args={
            # Network retries live in the fetcher; the frontier requeues failed
            # requests. Retrying the whole run here would multiply retries.
            "retries": 0,
            "execution_timeout": timedelta(hours=2 if backfill else 1),
        },
        tags=["crawler", source],
    ) as dag:
        if backfill:
            guard = BashOperator(task_id="guard", bash_command=_guard_command(source))

        # Stop before opening state or storage when the Windows agent is down.
        check_agent = BashOperator(
            task_id="check_agent",
            bash_command=(
                "set -o pipefail\n"
                'curl -fsS --connect-timeout 3 --max-time 10 '
                '-H "X-Agent-Token: $AGENT_TOKEN" "$AGENT_URL/health" | '
                "python -c 'import json, sys; "
                'data = json.load(sys.stdin); sources = data.get("sources")\n'
                "if not isinstance(sources, list): "
                'sys.stderr.write("Old single-source agent: stop it and run '
                'scripts/run_agent_windows.ps1.\\n"); sys.exit(1)\n'
                'sys.exit(0 if data.get("status") == "ok" and '
                'sys.argv[1] in sources else 1)'
                f"' {source} || {{ "
                f'echo "Check agent, credentials and {source} profile." >&2; '
                "exit 1; }"
            ),
        )

        # Preserve the CLI summary and return its run ID as the final XCom line.
        crawl = BashOperator(
            task_id=crawl_id,
            do_xcom_push=True,
            bash_command=(
                # Hold a per-source lock if a daily run starts after the guard.
                f'exec 9>>"${{SQLITE_DB_PATH:?Missing state path}}.{source}.lock" '
                '|| exit 2\n'
                f'flock -n 9 || {{ echo "Cannot lock {source} frontier." >&2; '
                'exit 2; }\n'
                "code=0\n"
                f"summary=$(python -m crawler run {source} --storage minio "
                f"--fetcher agent --profile-dir {CRAWLER_HOME}/configs/{folder} "
                "--env-file /dev/null) || code=$?\n"
                r"""
                printf '%s\n' "$summary"
                case "$code" in
                    0|1) ;;
                    *) echo "Crawler exited with $code" >&2; exit 2 ;;
                esac
                run_id=$(awk '$1 == "run_id" && $2 == ":" {print $3}' <<< "$summary")
                [[ -n "$run_id" ]] || exit 2
                printf '%s\n' "$run_id"
                """
            ),
        )

        # Verify this crawl even if another manifest appears or UTC midnight passes.
        verify_run = BashOperator(
            task_id="verify_run",
            env={
                "CRAWL_RUN_ID": "{{ ti.xcom_pull(task_ids='" + crawl_id + "') }}"
            },
            append_env=True,
            bash_command=(
                f"python -m crawler verify {source} --storage minio "
                '--env-file /dev/null --run-id "${CRAWL_RUN_ID:?Missing run ID}"'
            ),
        )

        if backfill:
            guard >> check_agent
        check_agent >> crawl >> verify_run
    return dag


for source_id, cron in SCHEDULES:
    if not _live_enabled(source_id):
        continue
    globals()[f"crawl_{source_id}_daily"] = _build_dag(source_id, cron)


for source_id in ("itviec", "saramin", "joboko"):
    if _live_enabled(source_id):
        globals()[f"backfill_{source_id}"] = _build_dag(source_id, None)
