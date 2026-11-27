"""Tests for duplicate detection over already-hashed entries."""

from __future__ import annotations

import hashlib
import pathlib
import random

import inkling_lab.hashing as hashing
from inkling_lab.duplicates import find_duplicates
from inkling_lab.models import DuplicateGroup, FileEntry, FileStatus, ScanReport
from inkling_lab.scanner import scan_directory

DIGEST_ALPHA = hashlib.sha256(b"alpha").hexdigest()
DIGEST_BETA = hashlib.sha256(b"beta").hexdigest()
DIGEST_EMPTY = hashlib.sha256(b"").hexdigest()


def make_entry(
    path: str,
    *,
    size: int | None,
    digest: str | None,
    status: FileStatus = FileStatus.OK,
) -> FileEntry:
    return FileEntry(
        path=pathlib.Path(path),
        status=status,
        size=size,
        mtime_ns=1_700_000_000_000_000_000,
        sha256=digest,
    )


# ---------------------------------------------------------------------------
# Basic grouping
# ---------------------------------------------------------------------------


def test_identical_files_are_grouped():
    entries = [
        make_entry("root/a.txt", size=5, digest=DIGEST_ALPHA),
        make_entry("root/sub/b.txt", size=5, digest=DIGEST_ALPHA),
    ]

    groups = find_duplicates(entries)

    assert isinstance(groups, tuple)
    assert len(groups) == 1
    group = groups[0]
    assert isinstance(group, DuplicateGroup)
    assert group.sha256 == DIGEST_ALPHA
    assert group.count == 2
    assert [entry.path for entry in group.files] == [
        pathlib.Path("root/a.txt"),
        pathlib.Path("root/sub/b.txt"),
    ]
    assert group.recoverable_space == 5


def test_different_sizes_are_not_grouped():
    entries = [
        make_entry("a.bin", size=5, digest=DIGEST_ALPHA),
        make_entry("b.bin", size=6, digest=DIGEST_ALPHA),
    ]

    assert find_duplicates(entries) == ()


def test_same_size_different_digest_is_not_a_duplicate():
    entries = [
        make_entry("a.bin", size=4, digest=DIGEST_ALPHA),
        make_entry("b.bin", size=4, digest=DIGEST_BETA),
    ]

    assert find_duplicates(entries) == ()


def test_single_file_is_not_a_duplicate():
    entries = [make_entry("only.bin", size=10, digest=DIGEST_ALPHA)]

    assert find_duplicates(entries) == ()


def test_empty_entries_return_no_groups():
    assert find_duplicates([]) == ()


def test_empty_files_are_grouped_with_zero_recoverable_space():
    entries = [
        make_entry("empty-a.bin", size=0, digest=DIGEST_EMPTY),
        make_entry("empty-b.bin", size=0, digest=DIGEST_EMPTY),
    ]

    groups = find_duplicates(entries)

    assert len(groups) == 1
    assert groups[0].sha256 == DIGEST_EMPTY
    assert groups[0].count == 2
    assert groups[0].recoverable_space == 0


def test_many_duplicates_are_grouped_once():
    entries = [
        make_entry(f"dir{i}/copy.bin", size=100, digest=DIGEST_ALPHA)
        for i in range(4)
    ]

    groups = find_duplicates(entries)

    assert len(groups) == 1
    assert groups[0].count == 4
    assert groups[0].recoverable_space == 300
    assert [entry.path.as_posix() for entry in groups[0].files] == [
        "dir0/copy.bin",
        "dir1/copy.bin",
        "dir2/copy.bin",
        "dir3/copy.bin",
    ]


def test_recoverable_space_uses_size_times_extra_copies():
    entries = [
        make_entry("a.bin", size=1234, digest=DIGEST_BETA),
        make_entry("b.bin", size=1234, digest=DIGEST_BETA),
        make_entry("c.bin", size=1234, digest=DIGEST_BETA),
    ]

    group = find_duplicates(entries)[0]

    assert group.recoverable_space == 1234 * 2


# ---------------------------------------------------------------------------
# Status and metadata filtering
# ---------------------------------------------------------------------------


def test_only_ok_entries_are_grouped():
    entries = [
        make_entry("ok-a.bin", size=7, digest=DIGEST_ALPHA),
        make_entry("ok-b.bin", size=7, digest=DIGEST_ALPHA),
        make_entry("changed.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.CHANGED),
        make_entry("missing.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.MISSING),
        make_entry(
            "unreadable.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.UNREADABLE
        ),
        make_entry("skipped.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.SKIPPED),
        make_entry("unique.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.UNIQUE),
    ]

    groups = find_duplicates(entries)

    assert len(groups) == 1
    assert groups[0].count == 2
    assert [entry.path.as_posix() for entry in groups[0].files] == [
        "ok-a.bin",
        "ok-b.bin",
    ]


def test_non_ok_entries_alone_are_not_grouped():
    entries = [
        make_entry("changed.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.CHANGED),
        make_entry(
            "unreadable.bin", size=7, digest=DIGEST_ALPHA, status=FileStatus.UNREADABLE
        ),
    ]

    assert find_duplicates(entries) == ()


def test_ok_entries_without_size_or_digest_are_ignored():
    entries = [
        make_entry("no-size.bin", size=None, digest=DIGEST_ALPHA),
        make_entry("no-digest.bin", size=5, digest=None),
        make_entry("valid.bin", size=5, digest=DIGEST_ALPHA),
    ]

    assert find_duplicates(entries) == ()


# ---------------------------------------------------------------------------
# Determinism and ordering
# ---------------------------------------------------------------------------


def test_multiple_groups_are_sorted_by_first_path():
    entries = [
        make_entry("z/one.bin", size=3, digest=DIGEST_ALPHA),
        make_entry("z/two.bin", size=3, digest=DIGEST_ALPHA),
        make_entry("a/one.bin", size=4, digest=DIGEST_BETA),
        make_entry("a/two.bin", size=4, digest=DIGEST_BETA),
    ]

    groups = find_duplicates(entries)

    assert [group.sha256 for group in groups] == [DIGEST_BETA, DIGEST_ALPHA]
    assert [group.files[0].path.as_posix() for group in groups] == [
        "a/one.bin",
        "z/one.bin",
    ]


def test_results_are_deterministic_regardless_of_input_order():
    entries = [
        make_entry("x/a.bin", size=10, digest=DIGEST_ALPHA),
        make_entry("x/b.bin", size=10, digest=DIGEST_ALPHA),
        make_entry("x/c.bin", size=10, digest=DIGEST_BETA),
        make_entry("x/d.bin", size=10, digest=DIGEST_BETA),
        make_entry("x/single.bin", size=99, digest=DIGEST_ALPHA),
        make_entry("x/other.bin", size=10, digest=DIGEST_EMPTY),
    ]
    expected = find_duplicates(entries)

    for seed in range(5):
        shuffled = list(entries)
        random.Random(seed).shuffle(shuffled)
        assert find_duplicates(shuffled) == expected


def test_accepts_scan_report():
    entries = (
        make_entry("a.bin", size=5, digest=DIGEST_ALPHA),
        make_entry("b.bin", size=5, digest=DIGEST_ALPHA),
    )
    report = ScanReport(entries=entries)

    assert find_duplicates(report) == find_duplicates(entries)


# ---------------------------------------------------------------------------
# Purity and integration
# ---------------------------------------------------------------------------


def test_grouping_never_reads_or_rehashes(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("grouping must not touch the filesystem or hashes")

    monkeypatch.setattr(hashing, "hash_file", explode)
    monkeypatch.setattr(hashing, "inspect_file", explode)
    monkeypatch.setattr(pathlib.Path, "open", explode)

    entries = [
        make_entry("does/not/exist/a.bin", size=5, digest=DIGEST_ALPHA),
        make_entry("does/not/exist/b.bin", size=5, digest=DIGEST_ALPHA),
    ]

    groups = find_duplicates(entries)

    assert len(groups) == 1
    assert groups[0].count == 2


def test_scan_then_group_integration(tmp_path):
    root = tmp_path / "root"
    payload = b"duplicate payload"
    other = b"different payload"
    assert len(payload) == len(other)
    (root / "nested").mkdir(parents=True)
    (root / "copy1.bin").write_bytes(payload)
    (root / "nested" / "copy2.bin").write_bytes(payload)
    (root / "unique_same_size.bin").write_bytes(other)
    (root / "unique_other.bin").write_bytes(b"x")
    (root / "empty1.bin").write_bytes(b"")
    (root / "empty2.bin").write_bytes(b"")

    report = scan_directory(root)

    # The scanner still does no grouping of its own.
    assert report.duplicates == ()
    assert report.recoverable_space == 0

    groups = find_duplicates(report)

    assert len(groups) == 2
    by_digest = {group.sha256: group for group in groups}
    payload_group = by_digest[hashlib.sha256(payload).hexdigest()]
    empty_group = by_digest[DIGEST_EMPTY]

    assert payload_group.count == 2
    assert payload_group.recoverable_space == len(payload)
    assert {entry.path.name for entry in payload_group.files} == {
        "copy1.bin",
        "copy2.bin",
    }
    assert empty_group.count == 2
    assert empty_group.recoverable_space == 0
    assert sum(group.recoverable_space for group in groups) == len(payload)
    assert groups == find_duplicates(report.entries)
