"""Offline checks for the Airflow DAG files (Airflow itself is optional)."""

import ast
import fcntl
import json
import runpy
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from crawler.config import load_source_profile
from crawler.models import CrawlBudget

DAGS = Path(__file__).resolve().parents[2] / "dags"
DAG_FILE = DAGS / "crawl_itviec_daily.py"


# The file is valid Python.
def test_dag_file_compiles() -> None:
    ast.parse(DAG_FILE.read_text(encoding="utf-8"))


SCHEDULES = {
    "itviec": "0 1 * * *",
    "saramin": "30 1 * * *",
    "joboko": "0 2 * * *",
}


# Capture all generated settings without importing Airflow.
@pytest.fixture
def generated(monkeypatch: pytest.MonkeyPatch) -> tuple:
    operators = MagicMock()
    sdk = MagicMock()
    monkeypatch.setitem(
        sys.modules, "airflow.providers.standard.operators.bash", operators
    )
    monkeypatch.setitem(sys.modules, "airflow.sdk", sdk)
    namespace = runpy.run_path(str(DAG_FILE))
    return namespace, sdk.DAG.call_args_list, operators.BashOperator.call_args_list


# Verify the generated commands, run bindings and schedules for every source.
def test_dag_settings_in_source(generated: tuple) -> None:
    namespace, dags, tasks = generated
    assert len(dags) == 2 * len(SCHEDULES)
    assert len(tasks) == 7 * len(SCHEDULES)
    assert "backfill_vietnamworks" not in namespace
    # VietnamWorks live is disabled, so it must not get a DAG.
    assert "crawl_vietnamworks_daily" not in namespace
    assert "check_agent >> crawl >> verify_run" in DAG_FILE.read_text()
    for index, (source, schedule) in enumerate(SCHEDULES.items()):
        settings = dags[index].kwargs
        dag_id = f"crawl_{source}_daily"
        assert settings["dag_id"] == dag_id and dag_id in namespace
        assert settings["schedule"] == schedule
        assert settings["default_args"]["execution_timeout"] == timedelta(hours=1)
        assert settings["start_date"].tzinfo.key == "Asia/Ho_Chi_Minh"
        assert settings["max_active_runs"] == 1
        assert settings["catchup"] is False
        assert settings["default_args"]["retries"] == 0
        assert settings["is_paused_upon_creation"] is True
        check, crawl, verify = tasks[3 * index:3 * index + 3]
        assert check.kwargs["task_id"] == "check_agent"
        command = check.kwargs["bash_command"]
        assert "curl -fsS" in command and "$AGENT_URL/health" in command
        assert "X-Agent-Token: $AGENT_TOKEN" in command
        assert crawl.kwargs["task_id"] == f"crawl_{source}"
        assert "skip_on_exit_code" not in crawl.kwargs
        command = crawl.kwargs["bash_command"]
        assert f"python -m crawler run {source} --storage minio" in command
        assert "--fetcher agent" in command and "/configs/live" in command
        assert verify.kwargs["task_id"] == "verify_run"
        assert f"crawl_{source}" in verify.kwargs["env"]["CRAWL_RUN_ID"]
        command = verify.kwargs["bash_command"]
        assert f"python -m crawler verify {source} --storage minio" in command
        assert "--run-id" in command and verify.kwargs["append_env"]


# Stub curl locally to check source membership and malformed health responses.
def test_health_gate(generated: tuple) -> None:
    checks = generated[2][:3 * len(SCHEDULES):3]
    for source, check in zip(SCHEDULES, checks, strict=True):
        for sources in ([source], ["other"], source, None):
            body = json.dumps({"status": "ok", "sources": sources})
            stub = f"curl() {{ echo '{body}'; }}\n"
            result = subprocess.run(
                ["bash", "-ec", stub + check.kwargs["bash_command"]],
                capture_output=True, check=False,
            )
            assert (result.returncode == 0) == (sources == [source])
            if not isinstance(sources, list):
                # An old single-source agent gets an actionable message.
                assert b"run_agent_windows.ps1" in result.stderr


# With Airflow installed the DAG must import without errors.
def test_dag_imports_with_airflow() -> None:
    pytest.importorskip("airflow")
    from airflow.models import DagBag

    bag = DagBag(dag_folder=str(DAGS), include_examples=False)

    assert bag.import_errors == {}
    for source in SCHEDULES:
        dag = bag.dags[f"crawl_{source}_daily"]
        crawl = f"crawl_{source}"
        assert [task.task_id for task in dag.tasks] == [
            "check_agent", crawl, "verify_run"
        ]
        assert dag.get_task("verify_run").upstream_task_ids == {crawl}
        assert dag.get_task(crawl).upstream_task_ids == {"check_agent"}
        manual = bag.dags[f"backfill_{source}"]
        assert manual.get_task("check_agent").upstream_task_ids == {"guard"}
        assert manual.get_task(crawl).upstream_task_ids == {"check_agent"}
        assert manual.get_task("verify_run").upstream_task_ids == {crawl}


# Exercise the actual shell wrapper without a scheduler, agent or crawler process.
@pytest.mark.parametrize("code", [0, 1, 2, 3, 99, 127])
def test_crawl_exit_codes(
    code: int, generated: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "state.db"))
    _, crawl, verify = generated[2][:3]
    stub = f'python() {{ echo "run_id        : sample-42"; return {code}; }}\n'
    result = subprocess.run(
        ["bash", "-ec", stub + crawl.kwargs["bash_command"]],
        capture_output=True, text=True, check=False,
    )
    if code in (0, 1):
        assert result.returncode == 0
        assert result.stdout.splitlines()[-1] == "sample-42"
    else:
        assert result.returncode not in (0, 99)
    assert crawl.kwargs["do_xcom_push"]
    assert "crawl_itviec" in verify.kwargs["env"]["CRAWL_RUN_ID"]
    assert verify.kwargs["append_env"]
    assert "--run-id" in verify.kwargs["bash_command"]


# Manual runs change only the resource limits and incremental cutoff.
@pytest.mark.parametrize("source", SCHEDULES)
def test_backfill_profile(source: str) -> None:
    profiles = DAGS.parent / "configs"
    daily = load_source_profile(profiles / "live" / f"{source}.yaml")
    manual = load_source_profile(profiles / "backfill" / f"{source}.yaml")
    daily.budget = CrawlBudget(
        max_pages=30, max_requests=650, max_runtime_seconds=5400,
        stop_after_old_pages=0,
    )
    assert manual == daily
    assert manual.http.request_delay_seconds == 3


# Compare the generated task commands with their daily counterparts.
def test_backfill_settings(generated: tuple) -> None:
    namespace, dags, tasks = generated
    for index, source in enumerate(SCHEDULES):
        settings = dags[len(SCHEDULES) + index].kwargs
        name = f"backfill_{source}"
        assert name in namespace and settings["dag_id"] == name
        assert settings["schedule"] is None
        assert settings["catchup"] is False
        assert settings["is_paused_upon_creation"] is True
        assert settings["max_active_runs"] == 1
        assert settings["default_args"]["retries"] == 0
        assert settings["default_args"]["execution_timeout"] == timedelta(hours=2)
        offset = 3 * len(SCHEDULES) + 4 * index
        guard, check, crawl, verify = tasks[offset:offset + 4]
        assert guard.kwargs["task_id"] == "guard"
        assert f"-d crawl_{source}_daily " in guard.kwargs["bash_command"]
        daily = tasks[3 * index:3 * index + 3]
        assert check.kwargs == daily[0].kwargs
        assert verify.kwargs == daily[2].kwargs
        assert crawl.kwargs["task_id"] == f"crawl_{source}"
        assert crawl.kwargs["do_xcom_push"]
        assert crawl.kwargs["bash_command"] == daily[1].kwargs["bash_command"].replace(
            "/opt/crawler/configs/live", "/opt/crawler/configs/backfill"
        )


# Stub the Airflow CLI and refuse both active runs and inconclusive checks.
@pytest.mark.parametrize(("body", "code", "allowed"), [
    ("[]", 0, True),
    ('[{"state":"running"}]', 0, False),
    ("{}", 0, False),
    ("not json", 0, False),
    ("[]", 2, False),
])
def test_backfill_guard(
    body: str, code: int, allowed: bool, generated: tuple
) -> None:
    guard = generated[2][3 * len(SCHEDULES)].kwargs["bash_command"]
    stub = (
        'airflow() { [[ "$*" == "dags list-runs -d crawl_itviec_daily '
        '--state running -o json" ]] || return 3; '
        f"echo '{body}'; return {code}; }}\n"
    )
    result = subprocess.run(
        ["bash", "-ec", stub + guard], capture_output=True, text=True, check=False
    )
    assert (result.returncode == 0) == allowed
    if not allowed:
        assert "crawl_itviec_daily" in result.stderr


# A daily crawl starting after guard must still contend for the same lock.
def test_shared_crawl_lock(
    generated: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "state.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(database))
    tasks = generated[2]
    stub = 'python() { echo "run_id : sample"; }\n'
    with (tmp_path / "state.db.itviec.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for index in (1, 3 * len(SCHEDULES) + 2):
            result = subprocess.run(
                ["bash", "-ec", stub + tasks[index].kwargs["bash_command"]],
                capture_output=True, text=True, check=False,
            )
            assert result.returncode == 2
            assert "Cannot lock itviec frontier" in result.stderr
