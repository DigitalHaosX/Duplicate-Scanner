"""Data models for Inkling-Lab scans."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class FileStatus(str, Enum):
    """Lifecycle status of a file discovered during a scan.

    SKIPPED marks a file that was deliberately not read, such as a
    symlink, whose target must never be followed or hashed. UNIQUE marks
    a regular file whose size occurs exactly once in the scan; such a
    file cannot be a duplicate, so it is reported without being read.
    """

    OK = "ok"
    MISSING = "missing"
    CHANGED = "changed"
    UNREADABLE = "unreadable"
    SKIPPED = "skipped"
    UNIQUE = "unique"


class ScanPhase(str, Enum):
    """Stage of a scan reported through progress callbacks."""

    WALKING = "walking"
    PLANNING = "planning"
    HASHING = "hashing"
    COMPLETE = "complete"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ScanProgress:
    """A snapshot of scan progress.

    Attributes:
        phase: Current stage of the scan.
        files_seen: Regular files (and file-like entries) discovered so far.
        files_total: Candidate files that will be hashed. Zero while walking.
        files_done: Candidate files processed so far.
        bytes_total: Total size of candidate files in bytes.
        bytes_done: Bytes read from candidate files so far.
        current_path: File currently being discovered or hashed, if any.
    """

    phase: ScanPhase
    files_seen: int = 0
    files_total: int = 0
    files_done: int = 0
    bytes_total: int = 0
    bytes_done: int = 0
    current_path: Path | None = None


@dataclass(frozen=True)
class FileEntry:
    """A single file observed during a scan."""

    path: Path
    status: FileStatus
    size: int | None = None
    mtime_ns: int | None = None
    sha256: str | None = None

    @property
    def is_ok(self) -> bool:
        """Return True when the file was read and hashed successfully."""
        return self.status is FileStatus.OK


@dataclass(frozen=True)
class DuplicateGroup:
    """A set of files that hash identically."""

    sha256: str
    files: tuple[FileEntry, ...] = field(default_factory=tuple)

    @property
    def count(self) -> int:
        """Return the number of files in the group."""
        return len(self.files)

    @property
    def recoverable_space(self) -> int:
        """Return bytes reclaimable by keeping one copy: size * (count - 1)."""
        if not self.files:
            return 0
        size = self.files[0].size or 0
        return size * (len(self.files) - 1)


@dataclass(frozen=True)
class ScanReport:
    """Aggregate result of a scan over a set of files."""

    entries: tuple[FileEntry, ...] = field(default_factory=tuple)
    duplicates: tuple[DuplicateGroup, ...] = field(default_factory=tuple)

    @property
    def ok_entries(self) -> tuple[FileEntry, ...]:
        """Return entries that were successfully read and hashed."""
        return tuple(e for e in self.entries if e.status is FileStatus.OK)

    @property
    def missing_entries(self) -> tuple[FileEntry, ...]:
        """Return entries whose file is missing."""
        return tuple(e for e in self.entries if e.status is FileStatus.MISSING)

    @property
    def changed_entries(self) -> tuple[FileEntry, ...]:
        """Return entries whose file changed during the scan."""
        return tuple(e for e in self.entries if e.status is FileStatus.CHANGED)

    @property
    def unreadable_entries(self) -> tuple[FileEntry, ...]:
        """Return entries that could not be read."""
        return tuple(e for e in self.entries if e.status is FileStatus.UNREADABLE)

    @property
    def skipped_entries(self) -> tuple[FileEntry, ...]:
        """Return entries deliberately left unread (e.g. symlinks)."""
        return tuple(e for e in self.entries if e.status is FileStatus.SKIPPED)

    @property
    def unique_entries(self) -> tuple[FileEntry, ...]:
        """Return entries whose size occurs once and were not hashed."""
        return tuple(e for e in self.entries if e.status is FileStatus.UNIQUE)

    @property
    def recoverable_space(self) -> int:
        """Return total duplicate space recoverable across all groups."""
        return sum(g.recoverable_space for g in self.duplicates)
