"""Streaming SHA-256 hashing utilities."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

from inkling_lab.errors import ScanCancelled
from inkling_lab.models import FileEntry, FileStatus

CHUNK_SIZE = 1024 * 1024  # 1 MiB


def hash_file(
    path: str | Path,
    *,
    chunk_size: int = CHUNK_SIZE,
    on_chunk: Callable[[int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> str:
    """Return the hex SHA-256 digest of ``path``, streamed in chunks.

    The file is never loaded into memory whole; it is read in
    ``chunk_size``-byte pieces.

    Args:
        path: File to hash.
        chunk_size: Number of bytes to read per chunk. Must be positive.
        on_chunk: Optional callback invoked with the number of bytes in
            each chunk that was read and hashed.
        cancelled: Optional predicate checked before each chunk. When it
            returns True, :class:`~inkling_lab.errors.ScanCancelled` is
            raised.

    Raises:
        ValueError: If ``chunk_size`` is not positive.
        FileNotFoundError: If ``path`` does not exist.
        OSError: For other read failures (e.g. permissions, directories).
        ScanCancelled: If ``cancelled`` returns True during hashing.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    if cancelled is not None and cancelled():
        raise ScanCancelled("hashing cancelled")

    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            if cancelled is not None and cancelled():
                raise ScanCancelled("hashing cancelled")
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
            if on_chunk is not None:
                on_chunk(len(chunk))
    return hasher.hexdigest()


def _entry(
    path: Path,
    status: FileStatus,
    snapshot: os.stat_result | None = None,
    digest: str | None = None,
) -> FileEntry:
    """Build a FileEntry, taking size/mtime from ``snapshot`` when known."""
    return FileEntry(
        path=path,
        status=status,
        size=None if snapshot is None else snapshot.st_size,
        mtime_ns=None if snapshot is None else snapshot.st_mtime_ns,
        sha256=digest,
    )


def inspect_file(
    path: str | Path,
    *,
    chunk_size: int = CHUNK_SIZE,
    on_chunk: Callable[[int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> FileEntry:
    """Inspect a file and return a FileEntry describing its status.

    Never raises for expected filesystem conditions; only programming
    errors (invalid ``chunk_size``) and cooperative cancellation
    propagate.

    Args:
        path: File to inspect.
        chunk_size: Bytes per read chunk (see :func:`hash_file`).
        on_chunk: Optional byte-count callback forwarded to
            :func:`hash_file`.
        cancelled: Optional cancellation predicate forwarded to
            :func:`hash_file`.

    Returns:
        A FileEntry whose status is one of:
        OK (hashed, unchanged), CHANGED (modified during hashing),
        MISSING (absent before hashing, deleted while hashing, or gone
        by the time hashing finished), or UNREADABLE (stat or read
        failed).

        For CHANGED entries the digest covers whatever bytes were read
        before the modification was noticed, so it is informational
        only and must not be used for duplicate grouping.

    Raises:
        ValueError: If ``chunk_size`` is not positive.
        ScanCancelled: If ``cancelled`` returns True during hashing.
    """
    path = Path(path)
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    try:
        before = path.stat()
    except FileNotFoundError:
        return _entry(path, FileStatus.MISSING)
    except OSError:
        # e.g. permission denied on a parent directory.
        return _entry(path, FileStatus.UNREADABLE)

    try:
        if on_chunk is None and cancelled is None:
            digest = hash_file(path, chunk_size=chunk_size)
        elif on_chunk is None:
            digest = hash_file(path, chunk_size=chunk_size, cancelled=cancelled)
        elif cancelled is None:
            digest = hash_file(path, chunk_size=chunk_size, on_chunk=on_chunk)
        else:
            digest = hash_file(
                path,
                chunk_size=chunk_size,
                on_chunk=on_chunk,
                cancelled=cancelled,
            )
    except FileNotFoundError:
        # Deleted between the pre-stat and the hash.
        return _entry(path, FileStatus.MISSING, before)
    except OSError:
        return _entry(path, FileStatus.UNREADABLE, before)

    try:
        after = path.stat()
    except FileNotFoundError:
        # Deleted during hashing; the digest was computed over a file that
        # no longer exists and must not be trusted.
        return _entry(path, FileStatus.MISSING, before)
    except OSError:
        # Final stat failed for another reason (e.g. a sharing violation);
        # the digest cannot be confirmed against a stable file.
        return _entry(path, FileStatus.UNREADABLE, before)

    if after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
        return _entry(path, FileStatus.CHANGED, after, digest)
    return _entry(path, FileStatus.OK, after, digest)
