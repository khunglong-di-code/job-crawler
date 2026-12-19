"""MinIO (S3-compatible) implementation of the Storage interface."""

import io
import logging
from pathlib import PurePosixPath

from minio import Minio
from minio.error import S3Error

from crawler.config import Settings
from crawler.storage.base import StorageKeyError

# Module logger; configured by the entry point.
logger = logging.getLogger(__name__)

# S3 error codes that mean "this object does not exist".
_MISSING_CODES = {"NoSuchKey", "NoSuchObject", "NotFound"}


# Reject keys that are empty, absolute or contain parent segments.
def _check_key(key: str) -> None:
    pure = PurePosixPath(key)
    if not key or pure.is_absolute() or ".." in pure.parts or "\\" in key:
        raise StorageKeyError(f"unsafe storage key: {key!r}")


# Store each key as an object in one bucket.
class MinioStorage:
    """The client is injected, so tests can pass a fake one."""

    def __init__(self, client: Minio, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    # Build a storage from validated settings (credentials are required).
    @classmethod
    def from_settings(cls, settings: Settings) -> "MinioStorage":
        if not settings.minio_access_key or not settings.minio_secret_key:
            raise ValueError("MinIO access key and secret key are required")
        client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        return cls(client, settings.minio_bucket)

    # Create the bucket when it does not exist yet; call once at startup.
    def ensure_bucket(self) -> None:
        if not self._client.bucket_exists(self._bucket):
            self._client.make_bucket(self._bucket)
            logger.info("Created bucket: %s", self._bucket)

    # Write an object; an existing key is replaced as a whole.
    def put(self, key: str, data: bytes) -> None:
        _check_key(key)
        self._client.put_object(
            self._bucket, key, io.BytesIO(data), length=len(data)
        )

    # Read an object; a missing key raises KeyError like LocalStorage.
    def get(self, key: str) -> bytes:
        _check_key(key)
        try:
            response = self._client.get_object(self._bucket, key)
        except S3Error as exc:
            if exc.code in _MISSING_CODES:
                raise KeyError(key) from exc
            raise
        # Always release the connection back to the pool.
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    # True when the object exists.
    def exists(self, key: str) -> bool:
        _check_key(key)
        try:
            self._client.stat_object(self._bucket, key)
        except S3Error as exc:
            if exc.code in _MISSING_CODES:
                return False
            raise
        return True

    # Keys under the prefix, sorted.
    def list(self, prefix: str = "") -> list[str]:
        objects = self._client.list_objects(
            self._bucket, prefix=prefix, recursive=True
        )
        return sorted(obj.object_name for obj in objects)
