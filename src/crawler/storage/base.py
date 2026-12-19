"""Storage interface used by the engine; local disk now, MinIO later."""

from typing import Protocol


# Raised for an invalid or unsafe storage key.
class StorageKeyError(ValueError):
    """The key is empty, absolute or tries to leave the storage root."""


# Minimal object store: bytes in, bytes out, addressed by a string key.
class Storage(Protocol):
    # Write bytes under a key, replacing any existing object.
    def put(self, key: str, data: bytes) -> None: ...

    # Read the bytes stored under a key; raises KeyError when missing.
    def get(self, key: str) -> bytes: ...

    # True when an object exists under the key.
    def exists(self, key: str) -> bool: ...

    # All keys that start with the prefix, sorted.
    def list(self, prefix: str = "") -> list[str]: ...
