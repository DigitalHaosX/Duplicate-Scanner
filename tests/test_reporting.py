"""Tests for human-readable scan reporting."""

from __future__ import annotations

import hashlib
import pathlib
import random

import pytest

import inkling_lab.hashing as hashing
from inkling_lab.models import FileEntry, FileStatus, ScanReport
from inkling_lab.reporting import build_report, format_size, render_report
from inkling_lab.scanner import scan_directory

DIGEST_ALPHA = hashlib.sha256(b"alpha").hexdigest()
DIGEST_BETA = hashlib.sha256(b"beta").hexdigest()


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
# format_size
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1, "1 B"),
        (1023, "1023 B"),
        (1024, "1.0 KiB"),
        (1536, "1.5 KiB"),
        (1024 * 1024, "1.0 MiB"),
        (5 * 1024 * 1024 + 512 * 1024, "5.5 MiB"),
        (1024**3, "1.0 GiB"),
        (1024**4, "1.0 TiB"),
        (1024**5, "1.0 PiB"),
    ],
)
def test_format_size(size, expected):
    assert format_size(size) == expected


def test_format_size_rejects_negative():
    with pytest.raises(ValueError):
        format_size(-1)


# ---------------------------------------------------------------------------
# build_report
# ---------------------------------------------------------------------------


def test_build_report_attaches_duplicate_groups():
    entries = (
        make_entry("a.bin", size=4, digest=DIGEST_ALPHA),
        make_entry("b.bin", size=4, digest=DIGEST_ALPHA),
        make_entry("c.bin", size=4, digest=DIGEST_BETA),
    )

    report = build_report(entries)

    assert report.entries == entries
    assert len(report.duplicates) == 1
    assert report.duplicates[0].sha256 == DIGEST_ALPHA
    assert report.duplicates[0].count == 2


def test_build_report_recomputes_duplicates_from_scan_report():
    entries = (
        make_entry("a.bin", size=4, digest=DIGEST_ALPHA),
        make_entry("b.bin", size=4, digest=DIGEST_ALPHA),
    )
    scanned = ScanReport(entries=entries)

    report = build_report(scanned)

    assert report.entries == entries
    assert report.duplicates == build_report(entries).duplicates
    assert report == build_report(report)


def test_build_report_with_no_duplicates():
    report = build_report([make_entry("only.bin", size=1, digest=DIGEST_ALPHA)])

    assert report.duplicates == ()
    assert report.recoverable_space == 0


# ---------------------------------------------------------------------------
# render_report
# ---------------------------------------------------------------------------


def test_render_report_includes_summary_counts():
    entries = (
        make_entry("a.bin", size=10, digest=DIGEST_ALPHA),
        make_entry("b.bin", size=10, digest=DIGEST_ALPHA),
        make_entry("gone.bin", size=None, digest=None, status=FileStatus.MISSING),
        make_entry("changed.bin", size=3, digest=DIGEST_BETA, status=FileStatus.CHANGED),
        make_entry(
            "denied.bin", size=None, digest=None, status=FileStatus.UNREADABLE
        ),
        make_entry("link.bin", size=None, digest=None, status=FileStatus.SKIPPED),
        make_entry("solo.bin", size=99, digest=None, status=FileStatus.UNIQUE),
    )

    text = render_report(build_report(entries))
    lines = text.splitlines()

    assert lines[0] == "Inkling-Lab scan report"
    assert "Scanned files: 7" in lines
    assert (
        "Status: ok=2, unique=1, missing=1, changed=1, unreadable=1, skipped=1"
        in lines
    )
    assert "Duplicate groups: 1" in lines
    assert "Recoverable space: 10 B" in lines
    assert "solo.bin" not in text


def test_render_report_lists_duplicate_details():
    entries = (
        make_entry("dir one/a.bin", size=1536, digest=DIGEST_ALPHA),
        make_entry("dir two/b.bin", size=1536, digest=DIGEST_ALPHA),
    )

    text = render_report(build_report(entries))
    lines = text.splitlines()

    assert "Duplicates" in lines
    assert "1. 2 files, 1.5 KiB each, 1.5 KiB recoverable" in lines
    assert f"   sha256: {DIGEST_ALPHA}" in lines
    assert f"   {pathlib.Path('dir one/a.bin')}" in lines
    assert f"   {pathlib.Path('dir two/b.bin')}" in lines


def test_render_report_says_when_no_duplicates_found():
    text = render_report(build_report([make_entry("only.bin", size=5, digest=DIGEST_ALPHA)]))

    assert "No duplicates found." in text.splitlines()
    assert "Duplicates" not in text.splitlines()


def test_render_report_lists_entries_not_checked():
    entries = (
        make_entry("ok.bin", size=1, digest=DIGEST_ALPHA),
        make_entry("gone.bin", size=None, digest=None, status=FileStatus.MISSING),
        make_entry("changed.bin", size=1, digest=DIGEST_BETA, status=FileStatus.CHANGED),
        make_entry(
            "denied.bin", size=None, digest=None, status=FileStatus.UNREADABLE
        ),
        make_entry("link.bin", size=None, digest=None, status=FileStatus.SKIPPED),
    )

    text = render_report(build_report(entries))
    lines = text.splitlines()

    assert "Files not checked for duplicates" in lines
    for label, name in [
        ("missing", "gone.bin"),
        ("changed", "changed.bin"),
        ("unreadable", "denied.bin"),
        ("skipped", "link.bin"),
    ]:
        matching = [line for line in lines if line.startswith(label)]
        assert any(name in line for line in matching)
    assert "ok.bin" not in text

    issue_lines = [line for line in lines if line.startswith("missing")]
    assert len(issue_lines) == 1


def test_render_report_lists_unique_only_when_requested():
    report = build_report(
        [make_entry("solo.bin", size=5, digest=None, status=FileStatus.UNIQUE)]
    )

    default = render_report(report)
    assert "unique=1" in default
    assert "solo.bin" not in default
    assert "Files not checked for duplicates" not in default

    listed = render_report(report, include_unique=True)
    assert "Files not checked for duplicates" in listed
    unique_lines = [
        line for line in listed.splitlines() if line.startswith("unique")
    ]
    assert unique_lines == ["unique     solo.bin"]


def test_render_report_is_deterministic_regardless_of_entry_order():
    entries = [
        make_entry("b/dup2.bin", size=6, digest=DIGEST_ALPHA),
        make_entry("a/dup1.bin", size=6, digest=DIGEST_ALPHA),
        make_entry("c/other.bin", size=6, digest=DIGEST_BETA),
        make_entry("z/gone.bin", size=None, digest=None, status=FileStatus.MISSING),
        make_entry("y/gone.bin", size=None, digest=None, status=FileStatus.MISSING),
        make_entry("x/skip.bin", size=None, digest=None, status=FileStatus.SKIPPED),
        make_entry("solo.bin", size=99, digest=DIGEST_BETA),
    ]
    expected = render_report(build_report(entries))

    for seed in range(4):
        shuffled = list(entries)
        random.Random(seed).shuffle(shuffled)
        assert render_report(build_report(shuffled)) == expected


def test_render_empty_report():
    text = render_report(ScanReport())

    assert "Scanned files: 0" in text
    assert "Duplicate groups: 0" in text
    assert "No duplicates found." in text
    assert text.endswith("\n")


def test_reporting_is_pure(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("reporting must not touch the filesystem or hashes")

    monkeypatch.setattr(hashing, "hash_file", explode)
    monkeypatch.setattr(hashing, "inspect_file", explode)
    monkeypatch.setattr(pathlib.Path, "open", explode)
    monkeypatch.setattr(pathlib.Path, "stat", explode)

    entries = (
        make_entry("does/not/exist/a.bin", size=4, digest=DIGEST_ALPHA),
        make_entry("does/not/exist/b.bin", size=4, digest=DIGEST_ALPHA),
    )

    text = render_report(build_report(entries))

    assert "2 files" in text
    assert DIGEST_ALPHA in text


def test_scan_build_render_integration(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    payload = b"same payload"
    (root / "one.bin").write_bytes(payload)
    (root / "two.bin").write_bytes(payload)
    (root / "unique.bin").write_bytes(b"different!!")

    report = build_report(scan_directory(root))
    text = render_report(report)
    lines = text.splitlines()

    assert report.recoverable_space == len(payload)
    assert f"Recoverable space: {format_size(len(payload))}" in lines
    assert "1. 2 files" in text
    assert str(root / "one.bin") in text
    assert str(root / "two.bin") in text
    assert str(root / "unique.bin") not in text
