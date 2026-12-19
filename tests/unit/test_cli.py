"""Offline tests for the command line entry point."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from crawler.cli import main

ROOT = Path(__file__).resolve().parents[2]
ENV_NAMES = [
    "CRAWLER_MODE", "SQLITE_DB_PATH", "MINIO_ENDPOINT", "MINIO_BUCKET",
    "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "MINIO_SECURE", "LOG_LEVEL",
]


# Isolated project folders: env file, profile directory, landing directory.
@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    # Real environment variables must not leak into these tests.
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)

    profiles = tmp_path / "profiles"
    profiles.mkdir()
    yaml = (ROOT / "configs/sources/itviec.yaml").read_text(encoding="utf-8")
    (profiles / "itviec.yaml").write_text(
        yaml.replace("max_pages: 100", "max_pages: 2"), encoding="utf-8"
    )
    env_file = tmp_path / ".env"
    env_file.write_text(
        "CRAWLER_MODE=fixture\n"
        f"SQLITE_DB_PATH={tmp_path / 'state' / 'crawler.db'}\n"
        "MINIO_ENDPOINT=localhost:19000\nMINIO_BUCKET=landing\n",
        encoding="utf-8",
    )
    return {
        "env": env_file,
        "landing": tmp_path / "landing",
        "args": [
            "run", "itviec",
            "--env-file", str(env_file),
            "--profile-dir", str(profiles),
            "--fixtures-dir", str(ROOT / "tests/fixtures"),
            "--landing-dir", str(tmp_path / "landing"),
        ],
    }


# A fixture run writes data and a manifest; it is incomplete, so exit code 1.
def test_run_fixture_local(workspace: dict, capsys) -> None:
    code = main(workspace["args"])

    out = capsys.readouterr().out
    assert code == 1
    assert "status        : INCOMPLETE" in out
    assert list(workspace["landing"].glob("manifests/itviec/*/*.json"))
    assert list(workspace["landing"].glob("extracted/itviec/*/*/*.json"))


# Live mode is refused when the source profile does not allow it.
def test_live_mode_refused(workspace: dict, capsys) -> None:
    with workspace["env"].open("a", encoding="utf-8") as handle:
        handle.write("CRAWLER_MODE=live\n")

    code = main(workspace["args"])

    assert code == 2
    assert "live_enabled is false" in capsys.readouterr().err
    assert not workspace["landing"].exists()


# A profile with "enabled: false" is refused before any state or storage exists.
def test_disabled_profile_refused(workspace: dict, capsys) -> None:
    profile = Path(workspace["args"][workspace["args"].index("--profile-dir") + 1])
    path = profile / "itviec.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("enabled: true", "enabled: false"),
        encoding="utf-8",
    )

    code = main(workspace["args"])

    assert code == 2
    assert "disabled" in capsys.readouterr().err
    assert not workspace["landing"].exists()


# Unknown sources fail with the list of known ones.
def test_unknown_source(workspace: dict, capsys) -> None:
    args = list(workspace["args"])
    args[1] = "nope"

    assert main(args) == 2
    assert "known: itviec" in capsys.readouterr().err


# Missing required settings are reported, not raised.
def test_missing_setting(workspace: dict, capsys) -> None:
    workspace["env"].write_text("CRAWLER_MODE=fixture\n", encoding="utf-8")

    assert main(workspace["args"]) == 2
    assert "SQLITE_DB_PATH" in capsys.readouterr().err


# MinIO storage needs credentials.
def test_minio_requires_credentials(workspace: dict, capsys) -> None:
    code = main(workspace["args"] + ["--storage", "minio"])

    assert code == 2
    assert "required" in capsys.readouterr().err


# --recover requeues finished requests whose output was deleted.
def test_recover_flag(workspace: dict, capsys) -> None:
    main(workspace["args"])
    victim = next(workspace["landing"].glob("extracted/itviec/*/*/*.json"))
    victim.unlink()
    capsys.readouterr()

    main(workspace["args"] + ["--recover"])

    assert "recovered     : 1 request(s) requeued" in capsys.readouterr().out
    assert victim.parent.exists()


# Both live gates must pass before a worker can select agent transport.
@pytest.mark.parametrize(
    ("mode", "expected"),
    [("fixture", "requires CRAWLER_MODE=live"), ("live", "live_enabled is false")],
)
def test_agent_gates(
    workspace: dict, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], mode: str, expected: str,
) -> None:
    monkeypatch.setenv("CRAWLER_MODE", mode)
    assert main(workspace["args"] + ["--fetcher", "agent"]) == 2
    assert expected in capsys.readouterr().err
    assert not workspace["landing"].exists()


# The live agent requires configuration even with explicit profile consent.
def test_agent_requires_config(
    workspace: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile = workspace["env"].parent / "profiles/itviec.yaml"
    profile.write_text(
        profile.read_text(encoding="utf-8").replace(
            "live_enabled: false", "live_enabled: true"
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CRAWLER_MODE", "live")
    monkeypatch.delenv("AGENT_URL", raising=False)
    monkeypatch.delenv("AGENT_TOKEN", raising=False)
    args = workspace["args"] + ["--fetcher", "agent"]
    assert main(args) == 2
    assert "AGENT_URL" in capsys.readouterr().err
    monkeypatch.setenv("AGENT_URL", "http://127.0.0.1:8765")
    assert main(args) == 2
    assert "AGENT_TOKEN" in capsys.readouterr().err


# Choose by start time, not random IDs, and allow explicit historical lookup.
def test_verify_selects_run(
    workspace: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    today = datetime.now(UTC).date()
    landing = workspace["landing"]
    args = [
        "verify", "itviec", "--env-file", str(workspace["env"]),
        "--landing-dir", str(landing),
    ]
    for run_id, day, hour, reason in (
        ("previous", today - timedelta(days=1), 23, "NO_NEXT"),
        ("z", today, 10, "BLOCKED"),
        ("a", today, 11, "MAX_PAGES"),
    ):
        path = landing / "manifests" / "itviec" / str(day) / f"{run_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        manifest = {
            "run_id": run_id, "source": "itviec",
            "started_at": f"{day}T{hour}:00:00+00:00",
            "status": "COMPLETE" if reason == "NO_NEXT" else "INCOMPLETE",
            "stop_reason": reason, "counts": {"errors": 0},
            "raw_keys": ["page.html"], "extracted_keys": [],
        }
        path.write_text(json.dumps(manifest), encoding="utf-8")
        if run_id == "previous":
            assert main(args) == 2
            capsys.readouterr()

    assert main(args) == 1
    assert "missing raw_keys" in capsys.readouterr().out
    (landing / "page.html").write_bytes(b"listing")
    assert main(args) == 0
    assert capsys.readouterr().out.splitlines() == ["a OK: INCOMPLETE / MAX_PAGES"]
    assert main(args + ["--run-id", "z"]) == 1
    assert "BLOCKED" in capsys.readouterr().out
    assert main(args + ["--run-id", "previous"]) == 0
    assert main(args + ["--run-id", "absent"]) == 2
    assert not (workspace["env"].parent / "state").exists()


# Reject unknown sources before constructing a remote client.
def test_verify_unknown_source(
    workspace: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["verify", "unknown", "--env-file", str(workspace["env"])]) == 2
    assert "unknown source" in capsys.readouterr().err


# The worker's verification path must not create buckets or write to MinIO.
@pytest.mark.parametrize(
    ("status", "reason", "errors", "expected"),
    [
        ("COMPLETE", "NO_NEXT", 0, 0),
        ("INCOMPLETE", "MAX_PAGES", 0, 0),
        ("INCOMPLETE", "MAX_PAGES", 1, 1),
        ("INCOMPLETE", "BLOCKED", 0, 1),
        ("FAILED", "ERROR", 0, 1),
    ],
)
def test_verify_read_only_minio(
    workspace: dict, status: str, reason: str, errors: int, expected: int
) -> None:
    manifest = {
        "source": "itviec", "run_id": "sample", "status": status,
        "stop_reason": reason, "counts": {"errors": errors},
        "frontier": {"done": 2}, "raw_keys": ["raw/a"], "extracted_keys": ["jobs/a"],
    }
    args = [
        "verify", "itviec", "--run-id", "sample", "--storage", "minio",
        "--env-file", str(workspace["env"]),
    ]
    with patch("crawler.cli.MinioStorage.from_settings") as factory:
        storage = factory.return_value
        storage.list.return_value = ["manifests/itviec/2026-12-18/sample.json"]
        storage.get.return_value = json.dumps(manifest).encode()
        storage.exists.return_value = True
        assert main(args) == expected
        storage.ensure_bucket.assert_not_called()
        storage.put.assert_not_called()
        if expected == 0:
            assert storage.exists.call_count == 2
