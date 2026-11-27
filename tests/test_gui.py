"""Tests for the GUI frontend's non-visual helpers."""

from __future__ import annotations

import csv
import hashlib
import io

from inkling_lab.gui import (
    _short_digest,
    export_is_inside_scan_root,
    format_bytes,
    report_to_csv,
)
from inkling_lab.models import FileEntry, FileStatus, ScanReport
from inkling_lab.reporting import build_report


def test_format_bytes_uses_backend_formatting():
    assert format_bytes(1536) == "1.5 KiB"


def test_short_digest_keeps_ends_of_full_hash():
    digest = hashlib.sha256(b"long enough to have a full digest").hexdigest()

    shortened = _short_digest(digest)

    assert shortened == f"{digest[:12]}…{digest[-8:]}"
    assert len(shortened) < len(digest)


def test_csv_export_contains_actual_duplicate_file_data(tmp_path):
    payload = b"duplicate"
    digest = hashlib.sha256(payload).hexdigest()
    report = build_report(
        (
            FileEntry(
                path=tmp_path / "first copy.txt",
                status=FileStatus.OK,
                size=len(payload),
                sha256=digest,
            ),
            FileEntry(
                path=tmp_path / "second.txt",
                status=FileStatus.OK,
                size=len(payload),
                sha256=digest,
            ),
        )
    )

    rows = list(csv.DictReader(io.StringIO(report_to_csv(report))))

    assert len(rows) == 2
    assert rows[0]["file_name"] == "first copy.txt"
    assert rows[0]["path"] == str(tmp_path / "first copy.txt")
    assert rows[0]["file_sha256"] == digest
    assert rows[0]["group_recoverable_bytes"] == str(len(payload))


def test_csv_export_has_header_when_there_are_no_duplicates():
    report = ScanReport()

    rows = list(csv.reader(io.StringIO(report_to_csv(report))))

    assert rows == [
        [
            "group_sha256",
            "group_size_bytes",
            "group_recoverable_bytes",
            "file_name",
            "path",
            "file_size_bytes",
            "file_sha256",
        ]
    ]


def test_export_destination_cannot_be_inside_scan_root(tmp_path):
    scan_root = tmp_path / "scan"
    scan_root.mkdir()

    assert export_is_inside_scan_root(scan_root / "report.json", scan_root)
    assert export_is_inside_scan_root(scan_root, scan_root)
    assert not export_is_inside_scan_root(tmp_path / "report.json", scan_root)


def test_export_containment_handles_nested_paths(tmp_path):
    scan_root = tmp_path / "scan"
    nested_destination = scan_root / "nested" / "report.txt"

    assert export_is_inside_scan_root(nested_destination, scan_root)
