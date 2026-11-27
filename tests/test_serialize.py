"""Tests for JSON-friendly scan serialization."""

from __future__ import annotations

import hashlib
import json
import pathlib

from inkling_lab.models import FileEntry, FileStatus, ScanReport
from inkling_lab.reporting import build_report
from inkling_lab.serialize import (
    SCHEMA_VERSION,
    entry_to_dict,
    group_to_dict,
    report_to_dict,
    summary_to_dict,
)

DIGEST = hashlib.sha256(b"payload").hexdigest()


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


def sample_report() -> ScanReport:
    entries = (
        make_entry("root/a.bin", size=7, digest=DIGEST),
        make_entry("root/b.bin", size=7, digest=DIGEST),
        make_entry("root/solo.bin", size=3, digest=None, status=FileStatus.UNIQUE),
        make_entry("root/gone.bin", size=None, digest=None, status=FileStatus.MISSING),
        make_entry("root/link.bin", size=None, digest=None, status=FileStatus.SKIPPED),
    )
    return build_report(entries)


def test_entry_to_dict_is_plain_json_data():
    entry = make_entry("root/a.bin", size=7, digest=DIGEST)

    data = entry_to_dict(entry)

    assert data == {
        "path": str(pathlib.Path("root/a.bin")),
        "status": "ok",
        "size": 7,
        "mtime_ns": 1_700_000_000_000_000_000,
        "sha256": DIGEST,
    }
    json.dumps(data)


def test_group_to_dict_includes_size_and_files():
    report = sample_report()

    data = group_to_dict(report.duplicates[0])

    assert data["sha256"] == DIGEST
    assert data["size"] == 7
    assert data["count"] == 2
    assert data["recoverable_space"] == 7
    assert [entry["path"] for entry in data["files"]] == [
        str(pathlib.Path("root/a.bin")),
        str(pathlib.Path("root/b.bin")),
    ]


def test_summary_counts_every_status():
    summary = summary_to_dict(sample_report())

    assert summary == {
        "scanned": 5,
        "ok": 2,
        "unique": 1,
        "missing": 1,
        "changed": 0,
        "unreadable": 0,
        "skipped": 1,
        "duplicate_groups": 1,
        "recoverable_space": 7,
    }


def test_report_to_dict_is_stable_and_json_serializable():
    data = report_to_dict(sample_report())

    assert data["schema_version"] == SCHEMA_VERSION
    assert [entry["path"] for entry in data["entries"]] == [
        str(pathlib.Path("root/a.bin")),
        str(pathlib.Path("root/b.bin")),
        str(pathlib.Path("root/solo.bin")),
        str(pathlib.Path("root/gone.bin")),
        str(pathlib.Path("root/link.bin")),
    ]
    assert [entry["status"] for entry in data["issues"]] == ["missing", "skipped"]
    assert [entry["path"] for entry in data["unique"]] == [
        str(pathlib.Path("root/solo.bin"))
    ]
    assert data["duplicates"][0]["count"] == 2

    encoded = json.dumps(data, sort_keys=True)
    decoded = json.loads(encoded)
    assert decoded["duplicates"][0]["files"][0]["path"] == str(
        pathlib.Path("root/a.bin")
    )


def test_issue_entries_are_grouped_by_status_then_path():
    report = ScanReport(
        entries=(
            make_entry("z-missing.bin", size=None, digest=None, status=FileStatus.MISSING),
            make_entry("a-skipped.bin", size=None, digest=None, status=FileStatus.SKIPPED),
            make_entry("a-missing.bin", size=None, digest=None, status=FileStatus.MISSING),
        )
    )

    data = report_to_dict(report)

    assert [entry["path"] for entry in data["issues"]] == [
        str(pathlib.Path("a-missing.bin")),
        str(pathlib.Path("z-missing.bin")),
        str(pathlib.Path("a-skipped.bin")),
    ]


def test_empty_report_serializes():
    data = report_to_dict(ScanReport())

    assert data["schema_version"] == SCHEMA_VERSION
    assert data["summary"]["scanned"] == 0
    assert data["summary"]["recoverable_space"] == 0
    assert data["entries"] == []
    assert data["duplicates"] == []
    assert data["issues"] == []
    assert data["unique"] == []
