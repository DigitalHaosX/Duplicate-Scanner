"""JSON-friendly serialization of scan results.

The dictionaries produced here are plain Python data: strings, numbers,
booleans, ``None``, lists, and dicts. They contain no ``Path`` objects and
can be passed straight to :func:`json.dumps`. Human-readable formatting is
left to the caller so the same data can feed a UI, an export, or history.
"""

from __future__ import annotations

from typing import Any

from inkling_lab.models import DuplicateGroup, FileEntry, FileStatus, ScanReport

SCHEMA_VERSION = 1

# Fixed order for entries that could not take part in duplicate detection.
_ISSUE_STATUSES = (
    FileStatus.MISSING,
    FileStatus.CHANGED,
    FileStatus.UNREADABLE,
    FileStatus.SKIPPED,
)


def entry_to_dict(entry: FileEntry) -> dict[str, Any]:
    """Return a JSON-friendly representation of a single file entry."""
    return {
        "path": str(entry.path),
        "status": entry.status.value,
        "size": entry.size,
        "mtime_ns": entry.mtime_ns,
        "sha256": entry.sha256,
    }


def group_to_dict(group: DuplicateGroup) -> dict[str, Any]:
    """Return a JSON-friendly representation of a duplicate group."""
    size = group.files[0].size if group.files else None
    return {
        "sha256": group.sha256,
        "size": size,
        "count": group.count,
        "recoverable_space": group.recoverable_space,
        "files": [entry_to_dict(entry) for entry in group.files],
    }


def summary_to_dict(report: ScanReport) -> dict[str, Any]:
    """Return aggregate counts and space figures for a report."""
    return {
        "scanned": len(report.entries),
        "ok": len(report.ok_entries),
        "unique": len(report.unique_entries),
        "missing": len(report.missing_entries),
        "changed": len(report.changed_entries),
        "unreadable": len(report.unreadable_entries),
        "skipped": len(report.skipped_entries),
        "duplicate_groups": len(report.duplicates),
        "recoverable_space": report.recoverable_space,
    }


def _sorted_entries(entries: tuple[FileEntry, ...]) -> list[dict[str, Any]]:
    return [
        entry_to_dict(entry)
        for entry in sorted(entries, key=lambda entry: entry.path.as_posix())
    ]


def report_to_dict(report: ScanReport) -> dict[str, Any]:
    """Serialize a scan report into a stable, JSON-friendly dictionary.

    The result has these keys:

    ``schema_version``
        Version of this dictionary layout.
    ``summary``
        Counts per status plus duplicate groups and recoverable space.
    ``entries``
        Every entry, in report order.
    ``duplicates``
        Duplicate groups with their files.
    ``issues``
        Missing, changed, unreadable, and skipped entries, grouped by a
        fixed status order and sorted by path within each status.
    ``unique``
        Entries whose size occurred once and were not hashed.

    Args:
        report: Report to serialize. Duplicate groups are included as-is;
            this function never reads or rehashes files.
    """
    issues = [
        entry_to_dict(entry)
        for status in _ISSUE_STATUSES
        for entry in sorted(
            (entry for entry in report.entries if entry.status is status),
            key=lambda entry: entry.path.as_posix(),
        )
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "summary": summary_to_dict(report),
        "entries": [entry_to_dict(entry) for entry in report.entries],
        "duplicates": [group_to_dict(group) for group in report.duplicates],
        "issues": issues,
        "unique": _sorted_entries(report.unique_entries),
    }
