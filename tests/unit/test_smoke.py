import sqlite3
from pathlib import Path

import requests
import bs4
import lxml.etree
import minio
import yaml
import dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_dependencies():
    assert requests is not None
    assert bs4 is not None
    assert lxml.etree is not None
    assert minio is not None
    assert yaml is not None
    assert dotenv is not None


def test_package_import():
    import crawler
    assert crawler is not None


def test_sqlite_connection():
    with sqlite3.connect(":memory:") as conn:
        result = conn.execute("SELECT 1").fetchone()
        assert result == (1,)


def test_source_config():
    path = PROJECT_ROOT / "configs/sources/itviec.yaml"

    with path.open(encoding="utf-8") as f:
        config = yaml.safe_load(f)

    assert config["source_id"] == "itviec"
    assert config["seed_urls"]
    assert config["policy"]["live_enabled"] is False


def test_env_config():
    config = dotenv.dotenv_values(PROJECT_ROOT / ".env")

    assert config["CRAWLER_MODE"] == "fixture"
    assert config["MINIO_BUCKET"] == "crawler-landing"