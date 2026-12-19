"""Offline tests for MinioStorage using an in-memory fake client."""

import pytest
from minio.error import S3Error

from crawler.config import Settings
from crawler.storage.base import StorageKeyError
from crawler.storage.minio import MinioStorage


# Fake object returned by get_object.
class FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.closed = False
        self.released = False

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        self.closed = True

    def release_conn(self) -> None:
        self.released = True


# Fake listed object.
class FakeObject:
    def __init__(self, name: str) -> None:
        self.object_name = name


# Build the error MinIO raises for a missing object.
def _missing(name: str) -> S3Error:
    return S3Error(None, "NoSuchKey", "missing", name, "req", "host")


# In-memory stand-in for the parts of minio.Minio that the storage uses.
class FakeClient:
    def __init__(self) -> None:
        self.buckets: set[str] = set()
        self.objects: dict[tuple[str, str], bytes] = {}
        self.last_response: FakeResponse | None = None

    def bucket_exists(self, bucket: str) -> bool:
        return bucket in self.buckets

    def make_bucket(self, bucket: str) -> None:
        self.buckets.add(bucket)

    def put_object(self, bucket, name, stream, length) -> None:
        data = stream.read()
        assert len(data) == length
        self.objects[(bucket, name)] = data

    def get_object(self, bucket: str, name: str) -> FakeResponse:
        if (bucket, name) not in self.objects:
            raise _missing(name)
        self.last_response = FakeResponse(self.objects[(bucket, name)])
        return self.last_response

    def stat_object(self, bucket: str, name: str) -> None:
        if (bucket, name) not in self.objects:
            raise _missing(name)

    def list_objects(self, bucket, prefix="", recursive=True):
        return [
            FakeObject(name)
            for (b, name) in self.objects
            if b == bucket and name.startswith(prefix)
        ]


# Storage over the fake client.
@pytest.fixture
def parts() -> tuple[MinioStorage, FakeClient]:
    client = FakeClient()
    return MinioStorage(client, "landing"), client  # type: ignore[arg-type]


# The bucket is created once when missing.
def test_ensure_bucket(parts) -> None:
    storage, client = parts

    storage.ensure_bucket()
    storage.ensure_bucket()

    assert client.buckets == {"landing"}


# Bytes written can be read back and the connection is released.
def test_put_get_roundtrip(parts) -> None:
    storage, client = parts

    storage.put("raw/a.html", b"<html>\xc3\xa9</html>")

    assert storage.get("raw/a.html") == b"<html>\xc3\xa9</html>"
    assert client.last_response.closed and client.last_response.released


# Writing the same key replaces the object.
def test_put_overwrites(parts) -> None:
    storage, _ = parts
    storage.put("k", b"one")

    storage.put("k", b"two")

    assert storage.get("k") == b"two"


# A missing key behaves like LocalStorage: KeyError, and exists is False.
def test_missing_key(parts) -> None:
    storage, _ = parts

    with pytest.raises(KeyError):
        storage.get("nope")
    assert storage.exists("nope") is False


# exists is True after a write.
def test_exists(parts) -> None:
    storage, _ = parts
    storage.put("a/b", b"x")

    assert storage.exists("a/b") is True


# list returns sorted keys filtered by prefix.
def test_list_prefix(parts) -> None:
    storage, _ = parts
    for key in ("raw/b", "raw/a", "extracted/c"):
        storage.put(key, b"x")

    assert storage.list("raw/") == ["raw/a", "raw/b"]
    assert storage.list() == ["extracted/c", "raw/a", "raw/b"]


# Unsafe keys are rejected before any request is made.
@pytest.mark.parametrize("key", ["", "../evil", "/abs", "a\\b", "a/../b"])
def test_unsafe_keys(parts, key: str) -> None:
    storage, client = parts

    with pytest.raises(StorageKeyError):
        storage.put(key, b"x")
    assert client.objects == {}


# Other S3 errors are not hidden as "missing".
def test_other_errors_propagate(parts) -> None:
    storage, client = parts

    def boom(bucket, name):
        raise S3Error(None, "AccessDenied", "denied", name, "r", "h")

    client.get_object = boom  # type: ignore[method-assign]
    with pytest.raises(S3Error):
        storage.get("k")


# Credentials are required to build a storage from settings.
def test_from_settings_requires_credentials(tmp_path) -> None:
    settings = Settings(
        crawler_mode="fixture",
        sqlite_db_path=tmp_path / "x.db",
        minio_endpoint="localhost:19000",
        minio_bucket="landing",
    )

    with pytest.raises(ValueError, match="required"):
        MinioStorage.from_settings(settings)


# With credentials a storage is built (no connection is made yet).
def test_from_settings_builds_storage(tmp_path) -> None:
    settings = Settings(
        crawler_mode="fixture",
        sqlite_db_path=tmp_path / "x.db",
        minio_endpoint="localhost:19000",
        minio_bucket="landing",
        minio_access_key="user",
        minio_secret_key="password123",
    )

    assert isinstance(MinioStorage.from_settings(settings), MinioStorage)
