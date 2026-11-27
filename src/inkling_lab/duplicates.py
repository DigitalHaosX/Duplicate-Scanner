"""Duplicate detection over already-hashed scan entries.

This stage is pure comparison. It never touches the filesystem and never
rehashes: it only compares the ``size`` and ``sha256`` values recorded on
successfully inspected entries. Entries are grouped by size first, so
hashes are compared only between files whose sizes already match.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator

from inkling_lab.models import DuplicateGroup, FileEntry, FileStatus, ScanReport


def _iter_entries(entries: Iterable[FileEntry] | ScanReport) -> Iterator[FileEntry]:
    """Yield entries from an iterable or from a ScanReport."""
    if isinstance(entries, ScanReport):
        yield from entries.entries
    else:
        yield from entries


def _path_key(entry: FileEntry) -> str:
    """Stable, platform-independent sort key for an entry's path."""
    return entry.path.as_posix()


def _group_by_size(
    entries: Iterable[FileEntry],
) -> dict[int, list[FileEntry]]:
    """Return OK entries that carry a size and digest, keyed by size."""
    by_size: dict[int, list[FileEntry]] = defaultdict(list)
    for entry in entries:
        if entry.status is not FileStatus.OK:
            continue
        if entry.size is None or entry.sha256 is None:
            continue
        by_size[entry.size].append(entry)
    return by_size


def find_duplicates(
    entries: Iterable[FileEntry] | ScanReport,
) -> tuple[DuplicateGroup, ...]:
    """Group entries by identical size and SHA-256 digest.

    Only entries with :attr:`~inkling_lab.models.FileStatus.OK` are
    considered; missing, changed, unreadable, and skipped entries never
    take part. Recorded digests are used as-is, so no file is read or
    rehashed here.

    The size pass runs first and discard singletons, so digests are only
    compared within candidate buckets. Groups with fewer than two files
    are dropped.

    Args:
        entries: An iterable of :class:`~inkling_lab.models.FileEntry`
            (for example ``ScanReport.entries``) or a
            :class:`~inkling_lab.models.ScanReport`.

    Returns:
        Duplicate groups as a tuple, sorted by the first file's path and
        then by digest. Files inside each group are sorted by path. The
        result is deterministic for a given multiset of entries.
        ``recoverable_space`` on each group is
        ``size x (count - 1)``.
    """
    by_size = _group_by_size(_iter_entries(entries))

    groups: list[DuplicateGroup] = []
    for size in sorted(by_size):
        candidates = by_size[size]
        if len(candidates) < 2:
            # A unique size cannot be a duplicate; no hash comparison needed.
            continue

        by_digest: dict[str, list[FileEntry]] = defaultdict(list)
        for entry in candidates:
            by_digest[entry.sha256].append(entry)

        for digest in sorted(by_digest):
            files = by_digest[digest]
            if len(files) < 2:
                continue
            files.sort(key=_path_key)
            groups.append(DuplicateGroup(sha256=digest, files=tuple(files)))

    groups.sort(key=lambda group: (_path_key(group.files[0]), group.sha256))
    return tuple(groups)
