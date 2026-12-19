"""Offline tests for source profile and settings loading."""

from pathlib import Path

import pytest

from crawler.config import ConfigError, load_settings, load_source_profile

PROJECT_ROOT = Path(__file__).resolve().parents[2]

VALID_PROFILE = """\
source_id: sample
enabled: true
base_url: https://example.com
seed_urls:
  - https://example.com/jobs
policy:
  live_enabled: false
  allowed_domains:
    - example.com
http:
  connect_timeout_seconds: 5
  read_timeout_seconds: 30
  max_attempts: 3
  request_delay_seconds: 3
budget:
  max_pages: 10
  max_requests: 50
  max_runtime_seconds: 600
url_normalize:
  drop_params: [click_source]
"""

VALID_ENV = {
    "CRAWLER_MODE": "fixture",
    "SQLITE_DB_PATH": "var/state/crawler.db",
    "MINIO_ENDPOINT": "localhost:9000",
    "MINIO_BUCKET": "crawler-landing",
    "MINIO_SECURE": "false",
    "MINIO_ACCESS_KEY": "",
    "MINIO_SECRET_KEY": "",
}


def write_profile(tmp_path: Path, text: str, name: str = "sample") -> Path:
    path = tmp_path / f"{name}.yaml"
    path.write_text(text, encoding="utf-8")
    return path


# Source profile: happy paths


def test_loads_real_itviec_profile() -> None:
    profile = load_source_profile(PROJECT_ROOT / "configs/sources/itviec.yaml")

    assert profile.source_id == "itviec"
    assert profile.base_url == "https://itviec.com"
    assert profile.seed_urls == ["https://itviec.com/it-jobs"]
    assert profile.policy.live_enabled is False
    assert profile.policy.allowed_domains == ["itviec.com"]
    assert profile.http.request_delay_seconds == 3
    assert profile.budget.max_pages == 100


def test_loads_all_sections(tmp_path: Path) -> None:
    profile = load_source_profile(write_profile(tmp_path, VALID_PROFILE))

    assert profile.http.connect_timeout_seconds == 5
    assert profile.http.max_attempts == 3
    assert profile.budget.max_runtime_seconds == 600
    assert profile.url_normalize.drop_params == ["click_source"]


def test_missing_sections_use_safe_defaults(tmp_path: Path) -> None:
    text = (
        "source_id: sample\n"
        "base_url: https://example.com\n"
        "policy:\n"
        "  allowed_domains: [example.com]\n"
    )

    profile = load_source_profile(write_profile(tmp_path, text))

    assert profile.enabled is True
    assert profile.seed_urls == []
    assert profile.policy.live_enabled is False
    assert profile.http.read_timeout_seconds == 20
    assert profile.budget.max_pages == 40
    assert profile.budget.stop_after_old_pages == 0


def test_subdomain_seed_is_allowed(tmp_path: Path) -> None:
    text = VALID_PROFILE.replace(
        "https://example.com/jobs", "https://www.example.com/jobs"
    )

    profile = load_source_profile(write_profile(tmp_path, text))

    assert profile.seed_urls == ["https://www.example.com/jobs"]


# Source profile: rejected input


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("source_id: sample", "source_id: other", "must match file name"),
        ("enabled: true", "enabled: true\nunknown_key: 1", "unknown keys"),
        ("max_attempts: 3", "max_attempts: 3\n  retries: 2", "unknown keys"),
        ("live_enabled: false", 'live_enabled: "false"', "live_enabled"),
        ("max_pages: 10", "max_pages: -1", "max_pages"),
        ("max_pages: 10", "max_pages: 2.5", "max_pages"),
        ("read_timeout_seconds: 30", "read_timeout_seconds: 0", "read_timeout"),
        ("request_delay_seconds: 3", "request_delay_seconds: .inf", "request_delay"),
        ("max_attempts: 3", "max_attempts: true", "max_attempts"),
        ("https://example.com/jobs", "https://evil-example.com/jobs", "not in allowed"),
        ("https://example.com/jobs", "http://example.com/jobs", "https URL"),
        ("base_url: https://example.com", "base_url: https://other.org", "base_url"),
        ("    - example.com", "    []", "allowed_domains"),
    ],
)
def test_rejects_invalid_profile(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    assert old in VALID_PROFILE
    path = write_profile(tmp_path, VALID_PROFILE.replace(old, new))

    with pytest.raises(ConfigError, match=message):
        load_source_profile(path)


def test_error_names_the_file(tmp_path: Path) -> None:
    text = VALID_PROFILE.replace("max_pages: 10", "max_pages: 0")
    path = write_profile(tmp_path, text)

    with pytest.raises(ConfigError, match="sample.yaml"):
        load_source_profile(path)


def test_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_source_profile(tmp_path / "missing.yaml")


def test_rejects_malformed_yaml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_source_profile(write_profile(tmp_path, "source_id: [unclosed"))


def test_rejects_non_mapping_document(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="mapping"):
        load_source_profile(write_profile(tmp_path, "- just\n- a list\n"))


# Runtime settings


def test_loads_settings_from_env() -> None:
    settings = load_settings(VALID_ENV)

    assert settings.crawler_mode == "fixture"
    assert settings.live_mode is False
    assert settings.sqlite_db_path == Path("var/state/crawler.db")
    assert settings.minio_bucket == "crawler-landing"
    assert settings.minio_secure is False
    # Empty secrets become None, not "".
    assert settings.minio_access_key is None


def test_settings_repr_hides_secrets() -> None:
    env = {**VALID_ENV, "MINIO_ACCESS_KEY": "AKIA-SAMPLE", "MINIO_SECRET_KEY": "s3cr3t"}

    text = repr(load_settings(env))

    assert "AKIA-SAMPLE" not in text
    assert "s3cr3t" not in text


def test_mode_defaults_to_fixture() -> None:
    env = {key: value for key, value in VALID_ENV.items() if key != "CRAWLER_MODE"}

    assert load_settings(env).crawler_mode == "fixture"


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("CRAWLER_MODE", "production", "CRAWLER_MODE"),
        ("SQLITE_DB_PATH", "", "SQLITE_DB_PATH"),
        ("MINIO_ENDPOINT", " ", "MINIO_ENDPOINT"),
        ("MINIO_BUCKET", "", "MINIO_BUCKET"),
        ("MINIO_SECURE", "maybe", "MINIO_SECURE"),
    ],
)
def test_rejects_invalid_settings(key: str, value: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_settings({**VALID_ENV, key: value})


# Keep live access opt-in and the first Windows crawl tightly bounded.
def test_itviec_live_profile_limits() -> None:
    default = load_source_profile(PROJECT_ROOT / "configs/sources/itviec.yaml")
    live = load_source_profile(PROJECT_ROOT / "configs/live/itviec.yaml")

    assert default.policy.live_enabled is False
    assert live.policy.live_enabled is True
    assert live.policy.allowed_domains == default.policy.allowed_domains
    assert live.seed_urls == default.seed_urls
    assert live.budget.max_pages == 5
    assert live.budget.max_requests == 100
    assert live.budget.stop_after_old_pages == 2
    assert live.budget.max_runtime_seconds == 3600
    assert live.http.request_delay_seconds == 3
    assert live.http.max_attempts == 3


# Zero explicitly disables stopping and positive thresholds enable it.
@pytest.mark.parametrize("threshold", [0, 2])
def test_old_page_threshold(tmp_path: Path, threshold: int) -> None:
    text = VALID_PROFILE.replace(
        "budget:", f"budget:\n  stop_after_old_pages: {threshold}"
    )
    profile = load_source_profile(write_profile(tmp_path, text))
    assert profile.budget.stop_after_old_pages == threshold


# Reject implicit booleans, negative values and misspelled budget keys.
@pytest.mark.parametrize("setting", [
    "stop_after_old_pages: -1",
    "stop_after_old_pages: true",
    "stop_after_old_pages: false",
    'stop_after_old_pages: "2"',
    "stop_after_old_pages: 1.5",
    "stop_after_old_page: 2",
])
def test_invalid_old_page_threshold(tmp_path: Path, setting: str) -> None:
    text = VALID_PROFILE.replace("budget:", f"budget:\n  {setting}")
    with pytest.raises(ConfigError, match="stop_after_old_page"):
        load_source_profile(write_profile(tmp_path, text))
