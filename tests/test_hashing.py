"""Tests for streaming SHA-256 hashing and file inspection."""

from __future__ import annotations

import builtins
import hashlib
import os
import pathlib

import pytest

from inkling_lab.errors import ScanCancelled
from inkling_lab.hashing import CHUNK_SIZE, hash_file, inspect_file
from inkling_lab.models import DuplicateGroup, FileEntry, FileStatus, ScanReport

# Reference digests from ``printf ... | sha256sum``.
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
ABC_SHA256 = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
HELLO_SHA256 = "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"


# ---------------------------------------------------------------------------
# hash_file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", EMPTY_SHA256),
        (b"abc", ABC_SHA256),
        (b"hello world", HELLO_SHA256),
    ],
)
def test_hash_file_known_digests(tmp_path, content, expected):
    path = tmp_path / "sample.bin"
    path.write_bytes(content)

    assert hash_file(path) == expected


def test_default_chunk_size_is_one_mebibyte():
    assert CHUNK_SIZE == 1024 * 1024


@pytest.mark.parametrize("chunk_size", [1, 7, 4096, CHUNK_SIZE])
def test_chunk_size_does_not_change_digest(tmp_path, chunk_size):
    data = bytes(range(256)) * 17 + b"tail"
    path = tmp_path / "pattern.bin"
    path.write_bytes(data)

    assert hash_file(path, chunk_size=chunk_size) == hashlib.sha256(data).hexdigest()


def test_large_file_matches_hashlib(tmp_path):
    data = (b"inkling-lab" * 500_000)[: 5 * 1024 * 1024]
    path = tmp_path / "large.bin"
    path.write_bytes(data)

    assert hash_file(path) == hashlib.sha256(data).hexdigest()


def test_hash_file_reads_in_bounded_chunks(tmp_path, monkeypatch):
    """Files must be streamed: no single read may exceed the chunk size."""
    data = b"z" * (2 * CHUNK_SIZE + 123)
    path = tmp_path / "big.bin"
    path.write_bytes(data)

    read_sizes: list[int] = []
    real_open = builtins.open

    class RecordingHandle:
        def __init__(self, handle):
            self._handle = handle

        def read(self, size=-1):
            read_sizes.append(size)
            return self._handle.read(size)

        def __enter__(self):
            self._handle.__enter__()
            return self

        def __exit__(self, *exc_info):
            return self._handle.__exit__(*exc_info)

        def __getattr__(self, name):
            return getattr(self._handle, name)

    def recording_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if "b" in mode:
            return RecordingHandle(handle)
        return handle

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", recording_open)
        digest = hash_file(path)

    assert digest == hashlib.sha256(data).hexdigest()
    assert set(read_sizes) == {CHUNK_SIZE}
    # Two full chunks, one partial chunk, then the EOF probe.
    assert len(read_sizes) >= 4


def test_hash_file_missing_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        hash_file(tmp_path / "does-not-exist.bin")


def test_hash_file_reports_each_chunk(tmp_path):
    data = b"abcdefghij"
    path = tmp_path / "chunks.bin"
    path.write_bytes(data)

    chunks: list[int] = []
    digest = hash_file(path, chunk_size=3, on_chunk=chunks.append)

    assert digest == hashlib.sha256(data).hexdigest()
    assert chunks == [3, 3, 3, 1]


def test_hash_file_cancelled_before_start(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")

    with pytest.raises(ScanCancelled):
        hash_file(path, cancelled=lambda: True)


def test_hash_file_cancelled_mid_stream(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"x" * 10)
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return calls > 2

    with pytest.raises(ScanCancelled):
        hash_file(path, chunk_size=2, cancelled=cancelled)


@pytest.mark.parametrize("chunk_size", [0, -1, -1024])
def test_hash_file_rejects_invalid_chunk_size(tmp_path, chunk_size):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")

    with pytest.raises(ValueError):
        hash_file(path, chunk_size=chunk_size)


# ---------------------------------------------------------------------------
# inspect_file: success paths
# ---------------------------------------------------------------------------


def test_inspect_file_ok(tmp_path):
    data = b"duplicate me"
    path = tmp_path / "file.bin"
    path.write_bytes(data)
    stat = path.stat()

    entry = inspect_file(path)

    assert isinstance(entry, FileEntry)
    assert entry.path == path
    assert entry.status is FileStatus.OK
    assert entry.is_ok
    assert entry.size == stat.st_size
    assert entry.mtime_ns == stat.st_mtime_ns
    assert entry.sha256 == hashlib.sha256(data).hexdigest()


def test_inspect_file_accepts_str_path(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"x")

    entry = inspect_file(str(path))

    assert entry.path == path
    assert entry.status is FileStatus.OK


def test_inspect_file_empty_file(tmp_path):
    path = tmp_path / "empty.bin"
    path.write_bytes(b"")

    entry = inspect_file(path)

    assert entry.status is FileStatus.OK
    assert entry.size == 0
    assert entry.sha256 == EMPTY_SHA256


def test_inspect_file_large_file(tmp_path):
    data = (b"0123456789abcdef" * 400_000)[: 6 * 1024 * 1024]
    path = tmp_path / "large.bin"
    path.write_bytes(data)

    entry = inspect_file(path)

    assert entry.status is FileStatus.OK
    assert entry.size == len(data)
    assert entry.sha256 == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("chunk_size", [1, 17])
def test_inspect_file_honours_chunk_size(tmp_path, chunk_size):
    data = b"chunky" * 1000
    path = tmp_path / "chunks.bin"
    path.write_bytes(data)

    entry = inspect_file(path, chunk_size=chunk_size)

    assert entry.status is FileStatus.OK
    assert entry.sha256 == hashlib.sha256(data).hexdigest()


def test_inspect_file_forwards_chunk_callback(tmp_path):
    data = b"chunky"
    path = tmp_path / "chunks.bin"
    path.write_bytes(data)
    chunks: list[int] = []

    entry = inspect_file(path, chunk_size=2, on_chunk=chunks.append)

    assert entry.status is FileStatus.OK
    assert sum(chunks) == len(data)


# ---------------------------------------------------------------------------
# inspect_file: failure paths
# ---------------------------------------------------------------------------


def test_inspect_file_missing(tmp_path):
    entry = inspect_file(tmp_path / "does-not-exist.bin")

    assert entry.status is FileStatus.MISSING
    assert entry.size is None
    assert entry.mtime_ns is None
    assert entry.sha256 is None


def test_inspect_file_directory_is_unreadable(tmp_path):
    entry = inspect_file(tmp_path)

    assert entry.status is FileStatus.UNREADABLE
    assert entry.sha256 is None


def test_inspect_file_read_error_is_unreadable(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")
    before = path.stat()

    def failing_hash(*args, **kwargs):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr("inkling_lab.hashing.hash_file", failing_hash)

    entry = inspect_file(path)

    assert entry.status is FileStatus.UNREADABLE
    assert entry.size == before.st_size
    assert entry.mtime_ns == before.st_mtime_ns
    assert entry.sha256 is None


def test_inspect_file_stat_error_is_unreadable(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")

    def failing_stat(self, *, follow_symlinks=True):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(pathlib.Path, "stat", failing_stat)

    entry = inspect_file(path)

    assert entry.status is FileStatus.UNREADABLE
    assert entry.size is None
    assert entry.mtime_ns is None
    assert entry.sha256 is None


def test_inspect_file_changed_when_modified_during_hashing(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"original")
    before = path.stat()
    replacement = b"replacement content"
    real_hash_file = hash_file

    def mutating_hash(file, *, chunk_size=CHUNK_SIZE):
        path.write_bytes(replacement)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        return real_hash_file(file, chunk_size=chunk_size)

    monkeypatch.setattr("inkling_lab.hashing.hash_file", mutating_hash)

    entry = inspect_file(path)

    assert entry.status is FileStatus.CHANGED
    assert entry.size == len(replacement)
    assert entry.sha256 == hashlib.sha256(replacement).hexdigest()


def test_inspect_file_changed_when_only_mtime_changes(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"unchanged bytes")
    before = path.stat()
    real_hash_file = hash_file

    def touching_hash(file, *, chunk_size=CHUNK_SIZE):
        digest = real_hash_file(file, chunk_size=chunk_size)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        return digest

    monkeypatch.setattr("inkling_lab.hashing.hash_file", touching_hash)

    entry = inspect_file(path)

    assert entry.status is FileStatus.CHANGED
    assert entry.sha256 == hashlib.sha256(b"unchanged bytes").hexdigest()


def test_inspect_file_deleted_during_hashing_is_missing(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")
    before = path.stat()
    real_hash_file = hash_file

    def deleting_hash(file, *, chunk_size=CHUNK_SIZE):
        os.unlink(file)
        return real_hash_file(file, chunk_size=chunk_size)

    monkeypatch.setattr("inkling_lab.hashing.hash_file", deleting_hash)

    entry = inspect_file(path)

    assert entry.status is FileStatus.MISSING
    assert entry.size == before.st_size
    assert entry.mtime_ns == before.st_mtime_ns
    assert entry.sha256 is None


def test_inspect_file_deleted_after_hashing_is_missing(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")
    before = path.stat()
    real_hash_file = hash_file

    def hashing_then_deleting(file, *, chunk_size=CHUNK_SIZE):
        digest = real_hash_file(file, chunk_size=chunk_size)
        os.unlink(file)
        return digest

    monkeypatch.setattr("inkling_lab.hashing.hash_file", hashing_then_deleting)

    entry = inspect_file(path)

    assert entry.status is FileStatus.MISSING
    assert entry.size == before.st_size
    assert entry.sha256 is None


def test_inspect_file_final_stat_oserror_is_unreadable(tmp_path, monkeypatch):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")
    before = path.stat()
    real_stat = pathlib.Path.stat
    calls = 0

    def stat_then_fail(self, *, follow_symlinks=True):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_stat(self, follow_symlinks=follow_symlinks)
        raise OSError(22, "simulated stat failure")

    monkeypatch.setattr(pathlib.Path, "stat", stat_then_fail)

    entry = inspect_file(path)

    assert calls == 2
    assert entry.status is FileStatus.UNREADABLE
    assert entry.size == before.st_size
    assert entry.mtime_ns == before.st_mtime_ns
    assert entry.sha256 is None


@pytest.mark.parametrize("chunk_size", [0, -1])
def test_inspect_file_rejects_invalid_chunk_size(tmp_path, chunk_size):
    with pytest.raises(ValueError):
        inspect_file(tmp_path / "does-not-exist.bin", chunk_size=chunk_size)


def test_inspect_file_propagates_cancellation(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")

    with pytest.raises(ScanCancelled):
        inspect_file(path, cancelled=lambda: True)


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------


def test_duplicate_group_count_and_recoverable_space():
    files = tuple(
        FileEntry(path=pathlib.Path(f"file{i}"), status=FileStatus.OK, size=100)
        for i in range(3)
    )
    group = DuplicateGroup(sha256="0" * 64, files=files)

    assert group.count == 3
    assert group.recoverable_space == 200


def test_empty_duplicate_group_has_no_recoverable_space():
    group = DuplicateGroup(sha256="0" * 64)

    assert group.count == 0
    assert group.recoverable_space == 0


def test_scan_report_filters_by_status():
    entries = (
        FileEntry(path=pathlib.Path("a"), status=FileStatus.OK, size=5),
        FileEntry(path=pathlib.Path("b"), status=FileStatus.MISSING),
        FileEntry(path=pathlib.Path("c"), status=FileStatus.CHANGED, size=6),
        FileEntry(path=pathlib.Path("d"), status=FileStatus.UNREADABLE),
        FileEntry(path=pathlib.Path("e"), status=FileStatus.UNIQUE, size=7),
        FileEntry(path=pathlib.Path("f"), status=FileStatus.SKIPPED),
    )
    report = ScanReport(entries=entries)

    assert report.ok_entries == (entries[0],)
    assert report.missing_entries == (entries[1],)
    assert report.changed_entries == (entries[2],)
    assert report.unreadable_entries == (entries[3],)
    assert report.unique_entries == (entries[4],)
    assert report.skipped_entries == (entries[5],)
    assert report.recoverable_space == 0
