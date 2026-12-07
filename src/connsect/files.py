"""Where the files shared in topics live: one blob per content, named by its SHA-256, on local disk.

Nothing here is served as a static path: every read goes through the hub, which checks who asks.
"""

from __future__ import annotations

import contextlib
import hashlib
import mimetypes
import os
import re
import tempfile
import time
import unicodedata
from pathlib import Path

MB = 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 50 * MB
DEFAULT_QUOTA_BYTES = 1024 * MB

# A file is shown as text when its start decodes as UTF-8 and holds no NUL byte.
SNIFF_BYTES = 64 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


class TooLarge(Exception):
    pass


def clean_name(name: str) -> str:
    """A file name without folders, control characters or surrounding dots and spaces."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = "".join(c for c in unicodedata.normalize("NFC", base) if unicodedata.category(c)[0] != "C")
    base = base.strip().strip(".").strip()
    return base[:200] or "file"


def guess_type(name: str, head: bytes) -> str:
    """The MIME type from the name, falling back to text/plain or octet-stream from the content."""
    guessed, _ = mimetypes.guess_type(name)
    if guessed:
        return guessed
    return "text/plain" if looks_like_text(head) else "application/octet-stream"


def looks_like_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        # A sniffed prefix may end in the middle of a character.
        return exc.start >= len(head) - 3
    return True


class Upload:
    """A file on its way in: written to a temporary file, hashed and measured as it arrives."""

    def __init__(self, store: FileStore, limit: int) -> None:
        self._store = store
        self._limit = limit
        fd, path = tempfile.mkstemp(dir=store.tmp_dir)
        self._file = os.fdopen(fd, "wb")
        self.path = Path(path)
        self.size = 0
        self.head = b""
        self._hash = hashlib.sha256()

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self._limit:
            self.abort()
            limit = f"{self._limit // MB} MB" if self._limit >= MB else f"{self._limit} bytes"
            raise TooLarge(f"the file is larger than {limit}")
        if len(self.head) < SNIFF_BYTES:
            self.head += chunk[: SNIFF_BYTES - len(self.head)]
        self._hash.update(chunk)
        self._file.write(chunk)

    def finish(self) -> str:
        self._file.close()
        return self._hash.hexdigest()

    def abort(self) -> None:
        if not self._file.closed:
            self._file.close()
        self.path.unlink(missing_ok=True)


class FileStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.tmp_dir = self.root / "tmp"
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        # Uploads cut short by a restart leave their temporary files behind. Only old ones go: a CLI
        # command opens the hub too, while the server may be in the middle of an upload.
        stale = time.time() - 3600
        for leftover in self.tmp_dir.iterdir():
            with contextlib.suppress(OSError):
                if leftover.stat().st_mtime < stale:
                    leftover.unlink()

    def path(self, sha256: str) -> Path:
        return self.root / sha256[:2] / sha256

    def begin(self, limit: int) -> Upload:
        return Upload(self, limit)

    def keep(self, upload: Upload, sha256: str) -> None:
        """Moves a finished upload into place; the same content is stored once."""
        target = self.path(sha256)
        if target.exists():
            upload.path.unlink(missing_ok=True)
            return
        target.parent.mkdir(exist_ok=True)
        os.replace(upload.path, target)

    def remove(self, sha256: str) -> None:
        self.path(sha256).unlink(missing_ok=True)
