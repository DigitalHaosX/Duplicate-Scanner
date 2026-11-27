"""Human-readable rendering of scan results.

Pure formatting: nothing here reads the filesystem, rehashes files, or
mutates the report it is given.
"""

from __future__ import annotations

from collections.abc import Iterable

from inkling_lab.duplicates import find_duplicates
from inkling_lab.models import FileEntry, FileStatus, ScanReport

_SIZE_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")

# Order used when listing files that took no part in duplicate detection.
# UNIQUE entries are omitted unless explicitly requested, because a large
# scan can contain many thousands of them.
_ISSUE_STATUSES = (
    FileStatus.MISSING,
    FileStatus.CHANGED,
    FileStatus.UNREADABLE,
    FileStatus.SKIPPED,
)


def format_size(size: int) -> str:
    """Format a byte count with binary units, e.g. ``1536`` -> ``1.5 KiB``.

    Args:
        size: Non-negative number of bytes.

    Raises:
        ValueError: If ``size`` is negative.
    """
    if size < 0:
        raise ValueError("size must not be negative")
    if size < 1024:
        return f"{size} B"

    value = float(size)
    for unit in _SIZE_UNITS[1:]:
        value /= 1024.0
        if value < 1024.0 or unit == _SIZE_UNITS[-1]:
            return f"{value:.1f} {unit}"
    raise AssertionError("unreachable")  # pragma: no cover


def build_report(entries: Iterable[FileEntry] | ScanReport) -> ScanReport:
    """Return a ScanReport with duplicate groups attached.

    The entries are preserved exactly as supplied; any duplicate groups
    already present on a ScanReport argument are recomputed from those
    entries, which is cheap because grouping never reads files.

    Args:
        entries: An iterable of FileEntry or a ScanReport.
    """
    if isinstance(entries, ScanReport):
        entries_tuple = entries.entries
    else:
        entries_tuple = tuple(entries)
    return ScanReport(
        entries=entries_tuple,
        duplicates=find_duplicates(entries_tuple),
    )


def _section(lines: list[str], title: str) -> None:
    lines.append(title)
    lines.append("-" * len(title))


def render_report(report: ScanReport, *, include_unique: bool = False) -> str:
    """Render a scan report as deterministic, human-readable text.

    Duplicate groups are listed in the order they appear on the report
    (``find_duplicates`` returns them sorted). Files that were not checked
    for duplicates are listed by status in a fixed order, path-sorted
    within each status. Unique-size files are not listed by default
    because a scan can contain many of them; pass ``include_unique=True``
    to add them to the list.

    Args:
        report: Report produced by :func:`build_report` (or any
            ScanReport with ``duplicates`` populated).
        include_unique: Whether to list ``unique`` entries alongside the
            other files that were not checked for duplicates.

    Returns:
        The rendered text, ending with a newline.
    """
    title = "Inkling-Lab scan report"
    lines = [title, "=" * len(title), ""]

    lines.append(f"Scanned files: {len(report.entries)}")
    lines.append(
        "Status: "
        f"ok={len(report.ok_entries)}, "
        f"unique={len(report.unique_entries)}, "
        f"missing={len(report.missing_entries)}, "
        f"changed={len(report.changed_entries)}, "
        f"unreadable={len(report.unreadable_entries)}, "
        f"skipped={len(report.skipped_entries)}"
    )
    lines.append(f"Duplicate groups: {len(report.duplicates)}")
    lines.append(f"Recoverable space: {format_size(report.recoverable_space)}")
    lines.append("")

    if report.duplicates:
        _section(lines, "Duplicates")
        for index, group in enumerate(report.duplicates, start=1):
            size = 0
            if group.files and group.files[0].size is not None:
                size = group.files[0].size
            lines.append(
                f"{index}. {group.count} files, {format_size(size)} each, "
                f"{format_size(group.recoverable_space)} recoverable"
            )
            lines.append(f"   sha256: {group.sha256}")
            lines.extend(f"   {entry.path}" for entry in group.files)
    else:
        lines.append("No duplicates found.")

    statuses = _ISSUE_STATUSES
    if include_unique:
        statuses = (*statuses, FileStatus.UNIQUE)
    issues = [
        entry
        for status in statuses
        for entry in sorted(
            (entry for entry in report.entries if entry.status is status),
            key=lambda entry: entry.path.as_posix(),
        )
    ]
    if issues:
        lines.append("")
        _section(lines, "Files not checked for duplicates")
        lines.extend(
            f"{entry.status.value:<10} {entry.path}" for entry in issues
        )

    lines.append("")
    return "\n".join(lines)
