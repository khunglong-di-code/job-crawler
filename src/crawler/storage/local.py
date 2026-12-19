"""Local-disk implementation of the Storage interface."""

import os
import tempfile
from pathlib import Path, PurePosixPath

from crawler.storage.base import StorageKeyError


# Store each key as a file under a root directory.
class LocalStorage:
    """Keys use forward slashes, like object-store keys."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).resolve()

    # Map a key to a safe path inside the root.
    def _path(self, key: str) -> Path:
        pure = PurePosixPath(key)
        # Reject empty, absolute and parent-directory keys.
        if not key or pure.is_absolute() or ".." in pure.parts or "\\" in key:
            raise StorageKeyError(f"unsafe storage key: {key!r}")
        path = (self._root / pure).resolve()
        if self._root not in path.parents:
            raise StorageKeyError(f"unsafe storage key: {key!r}")
        return path

    # Write atomically: temp file in the same folder, then rename over target.
    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, path)
        except BaseException:
            # Never leave a half-written temp file behind.
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    # Read an object; a missing key raises KeyError.
    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise KeyError(key)
        return path.read_bytes()

    # True when a file exists for the key.
    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    # Keys under the prefix, sorted; temp files are ignored.
    def list(self, prefix: str = "") -> list[str]:
        keys = []
        for path in self._root.rglob("*"):
            if not path.is_file() or path.name.startswith(".tmp-"):
                continue
            key = path.relative_to(self._root).as_posix()
            if key.startswith(prefix):
                keys.append(key)
        return sorted(keys)
