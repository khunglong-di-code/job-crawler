"""Load and validate source profiles and runtime settings.

Nothing is read at import time: callers pass a path or an environment mapping.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

import yaml

# Import shared data contracts from the Data Models component.
from crawler.models import (
    AccessPolicy,
    CrawlBudget,
    HttpConfig,
    SourceProfile,
    UrlNormalizeConfig,
)

# Create a module-level logger.
logger = logging.getLogger(__name__)

# Supported crawler execution modes.
# Fixture mode uses local test data.
# Live mode is intended for real HTTP requests.
CRAWLER_MODES = ("fixture", "live")


# Configuration Schema

# Define the allowed top-level keys in a source YAML file.
# Unknown keys are rejected to detect configuration mistakes early.
_PROFILE_KEYS = {
    "source_id",
    "enabled",
    "base_url",
    "seed_urls",
    "policy",
    "http",
    "budget",
    "url_normalize",
    "detail_refresh_days",
    "options",
}

# Allowed fields for source access policies.
_POLICY_KEYS = {"live_enabled", "allowed_domains"}

# HTTP settings that accept positive numeric values.
_HTTP_FLOAT_KEYS = {
    "connect_timeout_seconds",
    "read_timeout_seconds",
    "request_delay_seconds",
}

# HTTP settings that require positive integers.
_HTTP_INT_KEYS = {"max_attempts"}

# Resource limits for a single crawl run.
_BUDGET_INT_KEYS = {
    "max_pages",
    "max_requests",
    "max_runtime_seconds",
}

# Allowed fields for URL normalization rules.
_URL_NORMALIZE_KEYS = {"drop_params"}


# Configuration Exception

class ConfigError(ValueError):
    """Raised when a source profile or environment value is invalid."""

# Runtime Settings Model

@dataclass
class Settings:
    """Environment-specific runtime settings (never source-specific)."""

    # Execution mode: fixture or live.
    crawler_mode: str

    # Path to the SQLite operational state database.
    sqlite_db_path: Path

    # MinIO server address and target storage bucket.
    minio_endpoint: str
    minio_bucket: str

    # Enable HTTPS when connecting to MinIO.
    minio_secure: bool = False

    # Exclude credentials from the generated object representation
    # to reduce the risk of accidental exposure in logs.
    minio_access_key: str | None = field(default=None, repr=False)
    minio_secret_key: str | None = field(default=None, repr=False)

    # Minimum logging severity.
    log_level: str = "INFO"

    @property
    def live_mode(self) -> bool:
        """Return whether the configured execution mode is live."""

        # Derive the value from crawler_mode instead of storing
        # another potentially inconsistent state.
        return self.crawler_mode == "live"

# Source Profile Loader

def load_source_profile(path: Path) -> SourceProfile:
    """Read one YAML profile and return a validated SourceProfile.

    Raises ConfigError naming the file and the invalid key.
    """

    # Ensure the input is represented as a pathlib Path object.
    path = Path(path)

    try:
        # Read configuration using UTF-8 encoding.
        # safe_load prevents arbitrary Python object construction.
        with path.open(encoding="utf-8") as file:
            data = yaml.safe_load(file)

    except OSError as exc:
        # Convert file system errors into configuration errors.
        raise ConfigError(f"{path}: cannot read file") from exc

    except yaml.YAMLError as exc:
        # Convert YAML parsing errors into configuration errors.
        raise ConfigError(f"{path}: invalid YAML") from exc

    # Preserve the file path for meaningful validation messages.
    where = str(path)

    # Ensure the YAML root is a mapping.
    data = _require_mapping(data, where)

    # Reject unsupported or misspelled configuration keys.
    _check_keys(data, _PROFILE_KEYS, where)

    # Validate the required source identifier.
    source_id = _require_text(
        data.get("source_id"),
        f"{where}: source_id",
    )

    # Ensure a consistent relationship between the source ID
    # and its configuration file name.
    # Example: source_id "itviec" must use itviec.yaml.
    if source_id != path.stem:
        raise ConfigError(
            f"{where}: source_id {source_id!r} "
            f"must match file name {path.stem!r}"
        )

    # Load the access policy before validating URLs.
    policy = _load_policy(
        data.get("policy", {}),
        f"{where}: policy",
    )

    # Validate the base URL against the allowed domains.
    base_url = _require_text(
        data.get("base_url"),
        f"{where}: base_url",
    )

    _require_allowed_url(
        base_url,
        policy.allowed_domains,
        f"{where}: base_url",
    )

    # Load the initial URLs used to start a crawl run.
    seed_urls = _require_text_list(
        data.get("seed_urls", []),
        f"{where}: seed_urls",
    )

    # Validate every seed URL individually.
    # Include its list index in any validation error.
    for index, url in enumerate(seed_urls):
        _require_allowed_url(
            url,
            policy.allowed_domains,
            f"{where}: seed_urls[{index}]",
        )

    # Convert validated YAML data into a typed SourceProfile.
    # Downstream components consume this model instead of raw dictionaries.
    profile = SourceProfile(
        source_id=source_id,
        base_url=base_url,

        # A source is enabled by default unless explicitly disabled.
        enabled=_require_bool(
            data.get("enabled", True),
            f"{where}: enabled",
        ),

        seed_urls=seed_urls,
        policy=policy,

        # Load nested configuration models.
        http=_load_http(
            data.get("http", {}),
            f"{where}: http",
        ),

        budget=_load_budget(
            data.get("budget", {}),
            f"{where}: budget",
        ),

        url_normalize=_load_url_normalize(
            data.get("url_normalize", {}),
            f"{where}: url_normalize",
        ),

        # Default detail refresh interval is seven days.
        detail_refresh_days=_require_positive_int(
            data.get("detail_refresh_days", 7),
            f"{where}: detail_refresh_days",
        ),

        # Preserve adapter-specific configuration options.
        options=dict(
            _require_mapping(
                data.get("options", {}),
                f"{where}: options",
            )
        ),
    )

    # Log successful loading without exposing the full configuration.
    logger.debug("Loaded source profile: %s", profile.source_id)

    return profile

# Nested Configuration Loaders

def _load_policy(value: object, where: str) -> AccessPolicy:
    """Validate and construct a source access policy."""

    # Validate the structure and allowed policy keys.
    data = _require_mapping(value, where)
    _check_keys(data, _POLICY_KEYS, where)

    # Load the list of domains that belong to the source scope.
    domains = _require_text_list(
        data.get("allowed_domains", []),
        f"{where}.allowed_domains",
    )

    # Require an explicit domain scope for every source.
    if not domains:
        raise ConfigError(f"{where}.allowed_domains must not be empty")

    return AccessPolicy(
        # Disable live crawling by default.
        live_enabled=_require_bool(
            data.get("live_enabled", False),
            f"{where}.live_enabled",
        ),

        # Normalize domain names for case-insensitive comparison.
        allowed_domains=[domain.lower() for domain in domains],
    )


def _load_http(value: object, where: str) -> HttpConfig:
    """Validate HTTP transport configuration."""

    data = _require_mapping(value, where)

    # Combine numeric and integer keys into one allowed key set.
    _check_keys(
        data,
        _HTTP_FLOAT_KEYS | _HTTP_INT_KEYS,
        where,
    )

    # Collect only settings explicitly provided in YAML.
    kwargs: dict[str, float | int] = {}

    # Validate timeout and request delay values.
    for key in _HTTP_FLOAT_KEYS & data.keys():
        kwargs[key] = _require_positive_number(
            data[key],
            f"{where}.{key}",
        )

    # Validate the maximum number of request attempts.
    for key in _HTTP_INT_KEYS & data.keys():
        kwargs[key] = _require_positive_int(
            data[key],
            f"{where}.{key}",
        )

    # Unpack validated settings into HttpConfig.
    # Missing fields retain the defaults defined in the data model.
    return HttpConfig(**kwargs)


def _load_budget(value: object, where: str) -> CrawlBudget:
    """Validate resource limits for a crawl run."""

    data = _require_mapping(value, where)
    _check_keys(data, _BUDGET_INT_KEYS | {"stop_after_old_pages"}, where)

    # Validate each explicitly configured budget limit.
    kwargs = {
        key: _require_positive_int(data[key], f"{where}.{key}")
        for key in _BUDGET_INT_KEYS & data.keys()
    }

    # Zero disables incremental stopping without relaxing other limits.
    threshold = data.get("stop_after_old_pages", 0)
    if type(threshold) is not int:
        raise ConfigError(f"{where}.stop_after_old_pages must be an integer")
    if threshold < 0:
        raise ConfigError(f"{where}.stop_after_old_pages must be at least 0")
    kwargs["stop_after_old_pages"] = threshold
    return CrawlBudget(**kwargs)


def _load_url_normalize(
    value: object,
    where: str,
) -> UrlNormalizeConfig:
    """Load source-specific URL normalization rules."""

    data = _require_mapping(value, where)
    _check_keys(data, _URL_NORMALIZE_KEYS, where)

    return UrlNormalizeConfig(
        # Specify query parameters that may be removed
        # by the URL normalization component.
        drop_params=_require_text_list(
            data.get("drop_params", []),
            f"{where}.drop_params",
        )
    )

# Runtime Settings Loader

def load_settings(env: Mapping[str, str | None]) -> Settings:
    """Build Settings from an environment mapping.

    Pass os.environ or dotenv.dotenv_values(...); this function reads no files.
    """

    # Normalize the execution mode and default to fixture mode.
    mode = (env.get("CRAWLER_MODE") or "fixture").strip().lower()

    # Reject unsupported execution modes.
    if mode not in CRAWLER_MODES:
        raise ConfigError(
            f"CRAWLER_MODE must be one of {CRAWLER_MODES}, "
            f"got {mode!r}"
        )

    # Read the SQLite database path.
    db_path = (env.get("SQLITE_DB_PATH") or "").strip()

    # The operational state database path is required.
    if not db_path:
        raise ConfigError("SQLITE_DB_PATH must be set")

    # Read required MinIO connection settings.
    endpoint = (env.get("MINIO_ENDPOINT") or "").strip()
    bucket = (env.get("MINIO_BUCKET") or "").strip()

    if not endpoint:
        raise ConfigError("MINIO_ENDPOINT must be set")

    if not bucket:
        raise ConfigError("MINIO_BUCKET must be set")

    # Construct the runtime settings object.
    # This function does not initialize SQLite or connect to MinIO.
    return Settings(
        crawler_mode=mode,
        sqlite_db_path=Path(db_path),
        minio_endpoint=endpoint,
        minio_bucket=bucket,

        # Convert the environment string into a Python boolean.
        minio_secure=_parse_env_bool(
            env.get("MINIO_SECURE"),
            "MINIO_SECURE",
        ),

        # Credentials are optional during initial offline development.
        minio_access_key=(env.get("MINIO_ACCESS_KEY") or None),
        minio_secret_key=(env.get("MINIO_SECRET_KEY") or None),

        # Normalize the configured logging level.
        log_level=(env.get("LOG_LEVEL") or "INFO").strip().upper(),
    )


def _parse_env_bool(value: str | None, name: str) -> bool:
    """Convert an environment variable into a boolean."""

    # Missing or empty values default to False.
    if value is None or not value.strip():
        return False

    # Normalize the input before comparison.
    text = value.strip().lower()

    # Support common representations of True.
    if text in ("true", "1", "yes"):
        return True

    # Support common representations of False.
    if text in ("false", "0", "no"):
        return False

    # Reject ambiguous or unsupported boolean values.
    raise ConfigError(
        f"{name} must be true or false, got {value!r}"
    )

# Reusable Validation Helpers


def _require_mapping(
    value: object,
    where: str,
) -> Mapping[str, object]:
    """Require a dictionary-like configuration value."""

    if not isinstance(value, Mapping):
        raise ConfigError(f"{where} must be a mapping")

    return value


def _check_keys(
    data: Mapping[str, object],
    allowed: set[str],
    where: str,
) -> None:
    """Reject configuration keys outside the allowed schema."""

    # Set difference identifies keys that are not supported.
    unknown = sorted(set(data) - allowed)

    if unknown:
        raise ConfigError(f"{where}: unknown keys {unknown}")


def _require_text(value: object, where: str) -> str:
    """Require a non-empty string."""

    # Reject missing values, non-string values and whitespace-only strings.
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} must be a non-empty string")

    # Remove leading and trailing whitespace.
    return value.strip()


def _require_text_list(
    value: object,
    where: str,
) -> list[str]:
    """Require a list containing valid non-empty strings."""

    # Validate the container type before checking individual items.
    if not isinstance(value, list):
        raise ConfigError(f"{where} must be a list")

    # Reuse the string validator for every list item.
    return [
        _require_text(item, f"{where}[{index}]")
        for index, item in enumerate(value)
    ]


def _require_bool(value: object, where: str) -> bool:
    """Require an actual Python boolean."""

    # YAML "false" (quoted) is a string.
    # Reject it instead of treating a non-empty string as truthy.
    if not isinstance(value, bool):
        raise ConfigError(
            f"{where} must be true or false (not a string)"
        )

    return value


def _require_positive_number(
    value: object,
    where: str,
) -> float:
    """Require a finite numeric value greater than zero."""

    # Reject booleans explicitly because bool is a subclass of int.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} must be a number")

    # Reject zero, negative numbers, infinity and NaN.
    if not isfinite(value) or value <= 0:
        raise ConfigError(
            f"{where} must be a finite number greater than 0"
        )

    # Return a consistent numeric type.
    return float(value)


def _require_positive_int(value: object, where: str) -> int:
    """Require an integer greater than zero."""

    # Reject booleans and non-integer numeric values.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer")

    if value <= 0:
        raise ConfigError(f"{where} must be greater than 0")

    return value


def _require_allowed_url(
    url: str,
    allowed_domains: list[str],
    where: str,
) -> None:
    """Require an absolute HTTPS URL within the configured domain scope."""

    # Split the URL into scheme, hostname, path and query components.
    parts = urlsplit(url)

    # Normalize the hostname for case-insensitive comparison.
    host = (parts.hostname or "").lower()

    # Reject relative URLs and non-HTTPS URLs.
    if parts.scheme != "https" or not host:
        raise ConfigError(
            f"{where} must be an absolute https URL, got {url!r}"
        )

    # Allow an exact domain match or a valid subdomain.
    # Example: itviec.com and www.itviec.com.
    # The dot boundary prevents matches such as fakeitviec.com.
    if not any(
        host == domain or host.endswith(f".{domain}")
        for domain in allowed_domains
    ):
        raise ConfigError(
            f"{where} host {host!r} is not in allowed_domains"
        )