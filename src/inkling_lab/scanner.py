"""Read-only recursive directory scanning.

The scanner walks a directory tree without ever following symlinks or
junctions, stats regular files, and hashes only those whose size occurs
more than once. A file whose size is unique across the scan cannot be a
duplicate, so it is reported as ``UNIQUE`` without being opened. The
scanner reports filesystem problems as statuses instead of raising. It
never modifies, moves, renames, or deletes anything it scans.
"""

from __future__ import annotations

import os
import stat
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from inkling_lab.errors import ScanCancelled
from inkling_lab.hashing import CHUNK_SIZE, inspect_file
from inkling_lab.models import (
    FileEntry,
    FileStatus,
    ScanPhase,
    ScanProgress,
    ScanReport,
)

DEFAULT_MIN_SIZE = 0

ProgressCallback = Callable[[ScanProgress], None]
CancelCheck = Callable[[], bool]


def _entry_is_junction(entry: os.DirEntry[str]) -> bool:
    """Return True if a directory entry is a junction/mount point.

    Junctions are link-like on Windows even though ``is_symlink()`` is
    False, so they must be excluded from traversal explicitly. When the
    check itself fails, the entry is treated as link-like (never followed).
    """
    is_junction = getattr(entry, "is_junction", None)
    if is_junction is None:
        return False
    try:
        return is_junction()
    except OSError:
        return True


def _path_is_junction(path: Path) -> bool:
    """Return True if ``path`` itself is a junction/mount point."""
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is None:
        return False
    try:
        return isjunction(path)
    except OSError:
        return True


def _symlink_points_to_directory(entry: os.DirEntry[str]) -> bool:
    """Check a symlink's target metadata; the target is never traversed.

    Broken links report False, so they are still surfaced as skipped files.
    """
    try:
        return entry.is_dir()
    except OSError:
        return False


def _remember_directory(
    visited: set[tuple[int, int]], info: os.stat_result
) -> bool:
    """Record a directory identity; return False if it was already visited.

    Cycle protection is belt-and-braces: symlinked directories are never
    followed, and filesystems without usable inode numbers are not deduped.
    """
    if info.st_ino == 0:
        return True
    key = (info.st_dev, info.st_ino)
    if key in visited:
        return False
    visited.add(key)
    return True


def scan_directory(
    root: str | Path,
    *,
    min_size: int = DEFAULT_MIN_SIZE,
    chunk_size: int = CHUNK_SIZE,
    on_progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> ScanReport:
    """Recursively scan ``root`` and return a report of regular files.

    The scan runs in two phases. First the tree is walked with
    :func:`os.scandir` without following symlinks or junctions, and every
    regular file is statted and bucketed by size. Then only files whose
    size occurs more than once are hashed. Files with a unique size are
    recorded with status ``UNIQUE`` and never read, because identical
    files necessarily share a size.

    The tree is walked without following symlinks or junctions, so
    directory cycles are not possible. Any filesystem problem in a
    subdirectory or file is recorded as a status (or skipped if it is a
    directory) rather than aborting the scan.

    Args:
        root: Directory to scan. A missing root, a non-directory root, or
            a symlinked/junction root yields an empty report because
            links are never followed.
        min_size: Minimum file size in bytes. Files smaller than this are
            excluded from the report and never read.
        chunk_size: Bytes per read chunk, forwarded to
            :func:`inkling_lab.hashing.inspect_file`.
        on_progress: Optional callback receiving
            :class:`~inkling_lab.models.ScanProgress` snapshots while
            walking and hashing. It may be called once per discovered
            entry and once per hash chunk, so callers that forward events
            over a network should throttle.
        cancelled: Optional predicate checked between files and between
            hash chunks. When it returns True, the scan stops
            cooperatively and a partial report is returned. Entries that
            had not been processed yet are omitted, so a scan cancelled
            during the walk returns an empty report.

    Returns:
        A ScanReport whose ``entries`` are sorted by path. Regular files
        are hashed with :func:`~inkling_lab.hashing.inspect_file` only
        when their size occurs more than once; other regular files get
        status ``UNIQUE``. Symlinked files are reported as ``SKIPPED``
        and never read; symlinked directories and junctions produce no
        entry. ``duplicates`` stays empty: grouping is a later stage.

    Raises:
        ValueError: If ``min_size`` is negative or ``chunk_size`` is not
            positive.
    """
    if min_size < 0:
        raise ValueError("min_size must not be negative")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    root_path = Path(root)
    try:
        root_info = root_path.lstat()
    except OSError:
        return ScanReport()

    if stat.S_ISLNK(root_info.st_mode) or _path_is_junction(root_path):
        return ScanReport()
    if not stat.S_ISDIR(root_info.st_mode):
        return ScanReport()

    def notify(
        phase: ScanPhase,
        *,
        files_seen: int,
        files_total: int = 0,
        files_done: int = 0,
        bytes_total: int = 0,
        bytes_done: int = 0,
        current_path: Path | None = None,
    ) -> None:
        if on_progress is None:
            return
        on_progress(
            ScanProgress(
                phase=phase,
                files_seen=files_seen,
                files_total=files_total,
                files_done=files_done,
                bytes_total=bytes_total,
                bytes_done=bytes_done,
                current_path=current_path,
            )
        )

    def is_cancelled() -> bool:
        return cancelled is not None and cancelled()

    walked: list[FileEntry] = []
    candidates: list[FileEntry] = []
    files_seen = 0

    notify(ScanPhase.WALKING, files_seen=0)

    visited: set[tuple[int, int]] = set()
    _remember_directory(visited, root_info)

    stack: list[Path] = [root_path]
    while stack:
        if is_cancelled():
            notify(ScanPhase.CANCELLED, files_seen=files_seen)
            return ScanReport()

        directory = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                children = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            # Inaccessible or vanished directory: skip it and keep going.
            continue

        for child in children:
            if is_cancelled():
                notify(ScanPhase.CANCELLED, files_seen=files_seen)
                return ScanReport()

            path = Path(child.path)

            if _entry_is_junction(child):
                # Junction/mount point: link-like, never traversed.
                continue

            try:
                is_link = child.is_symlink()
            except OSError:
                is_link = True

            if is_link:
                # Symlinked files are reported but never read; symlinked
                # directories are not traversed and get no entry.
                if not _symlink_points_to_directory(child):
                    walked.append(FileEntry(path=path, status=FileStatus.SKIPPED))
                    files_seen += 1
                    notify(
                        ScanPhase.WALKING,
                        files_seen=files_seen,
                        current_path=path,
                    )
                continue

            try:
                if child.is_dir(follow_symlinks=False):
                    info = child.stat(follow_symlinks=False)
                    if _remember_directory(visited, info):
                        stack.append(path)
                    continue
                if not child.is_file(follow_symlinks=False):
                    # Sockets, FIFOs, devices, ...
                    continue
                info = child.stat(follow_symlinks=False)
            except FileNotFoundError:
                walked.append(FileEntry(path=path, status=FileStatus.MISSING))
                files_seen += 1
                notify(
                    ScanPhase.WALKING,
                    files_seen=files_seen,
                    current_path=path,
                )
                continue
            except OSError:
                walked.append(FileEntry(path=path, status=FileStatus.UNREADABLE))
                files_seen += 1
                notify(
                    ScanPhase.WALKING,
                    files_seen=files_seen,
                    current_path=path,
                )
                continue

            if min_size > 0 and info.st_size < min_size:
                continue

            candidates.append(
                FileEntry(
                    path=path,
                    status=FileStatus.OK,
                    size=info.st_size,
                    mtime_ns=info.st_mtime_ns,
                )
            )
            files_seen += 1
            notify(
                ScanPhase.WALKING,
                files_seen=files_seen,
                current_path=path,
            )

    notify(ScanPhase.PLANNING, files_seen=files_seen)

    by_size: dict[int, list[FileEntry]] = defaultdict(list)
    for entry in candidates:
        if entry.size is not None:
            by_size[entry.size].append(entry)

    unique_entries: list[FileEntry] = []
    hash_queue: list[FileEntry] = []
    for size in sorted(by_size):
        bucket = by_size[size]
        if len(bucket) == 1:
            unique_entries.append(replace(bucket[0], status=FileStatus.UNIQUE))
        else:
            hash_queue.extend(bucket)

    hash_queue.sort(key=lambda entry: str(entry.path))
    files_total = len(hash_queue)
    bytes_total = sum(entry.size or 0 for entry in hash_queue)

    file_entries: list[FileEntry] = []
    files_done = 0
    bytes_done = 0
    was_cancelled = False

    notify(
        ScanPhase.HASHING,
        files_seen=files_seen,
        files_total=files_total,
        bytes_total=bytes_total,
    )

    for entry in hash_queue:
        if is_cancelled():
            was_cancelled = True
            break

        path = entry.path

        def on_chunk(count: int) -> None:
            nonlocal bytes_done
            bytes_done += count
            notify(
                ScanPhase.HASHING,
                files_seen=files_seen,
                files_total=files_total,
                files_done=files_done,
                bytes_total=bytes_total,
                bytes_done=bytes_done,
                current_path=path,
            )

        notify(
            ScanPhase.HASHING,
            files_seen=files_seen,
            files_total=files_total,
            files_done=files_done,
            bytes_total=bytes_total,
            bytes_done=bytes_done,
            current_path=path,
        )

        try:
            result = inspect_file(
                path,
                chunk_size=chunk_size,
                on_chunk=on_chunk if on_progress is not None else None,
                cancelled=cancelled,
            )
        except ScanCancelled:
            was_cancelled = True
            break

        file_entries.append(result)
        files_done += 1
        notify(
            ScanPhase.HASHING,
            files_seen=files_seen,
            files_total=files_total,
            files_done=files_done,
            bytes_total=bytes_total,
            bytes_done=bytes_done,
            current_path=path,
        )

    entries = [*walked, *unique_entries, *file_entries]
    entries.sort(key=lambda entry: str(entry.path))

    if was_cancelled:
        notify(
            ScanPhase.CANCELLED,
            files_seen=files_seen,
            files_total=files_total,
            files_done=files_done,
            bytes_total=bytes_total,
            bytes_done=bytes_done,
        )
    else:
        notify(
            ScanPhase.COMPLETE,
            files_seen=files_seen,
            files_total=files_total,
            files_done=files_done,
            bytes_total=bytes_total,
            bytes_done=bytes_done,
        )

    return ScanReport(entries=tuple(entries))
