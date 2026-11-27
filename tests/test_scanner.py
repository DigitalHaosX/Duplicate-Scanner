"""Tests for read-only recursive directory scanning."""

from __future__ import annotations

import hashlib
import os
import pathlib
import threading

import pytest

from inkling_lab import scanner
from inkling_lab.hashing import CHUNK_SIZE
from inkling_lab.models import FileEntry, FileStatus, ScanPhase, ScanReport
from inkling_lab.scanner import scan_directory


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def write_file(path: pathlib.Path, data: bytes = b"data") -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def relative_entries(
    report: ScanReport, root: pathlib.Path
) -> dict[str, FileEntry]:
    return {
        entry.path.relative_to(root).as_posix(): entry for entry in report.entries
    }


def make_symlink(
    link: pathlib.Path, target: pathlib.Path, *, directory: bool = False
) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform
        pytest.skip(f"symlinks unavailable: {exc}")


def make_junction(link: pathlib.Path, target: pathlib.Path) -> None:
    if os.name != "nt":  # pragma: no cover - platform
        pytest.skip("junctions are only available on Windows")
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(link))
    except (AttributeError, OSError) as exc:  # pragma: no cover - platform
        pytest.skip(f"junctions unavailable: {exc}")


class FakeScandir:
    """Minimal stand-in for the object returned by :func:`os.scandir`."""

    def __init__(self, entries):
        self._entries = list(entries)

    def __enter__(self):
        return iter(self._entries)

    def __exit__(self, *exc_info):
        return False


class FakeDirEntry:
    """Link-like DirEntry used when the OS denies real symlink creation."""

    def __init__(
        self,
        path: pathlib.Path,
        *,
        symlink: bool = False,
        junction: bool = False,
        dir_target: bool = False,
    ):
        self.path = str(path)
        self.name = path.name
        self._symlink = symlink
        self._junction = junction
        self._dir_target = dir_target

    def is_symlink(self) -> bool:
        return self._symlink

    def is_junction(self) -> bool:
        return self._junction

    def is_dir(self, follow_symlinks: bool = True) -> bool:
        if self._junction:
            return True
        if self._symlink:
            return self._dir_target if follow_symlinks else False
        return False

    def is_file(self, follow_symlinks: bool = True) -> bool:
        return not self._symlink and not self._junction


# ---------------------------------------------------------------------------
# Basic traversal
# ---------------------------------------------------------------------------


def test_scans_nested_directories(tmp_path):
    root = tmp_path / "root"
    files = {
        "top.txt": b"top!",
        "a/one.bin": b"one!",
        "a/b/two.bin": b"two!",
        "a/b/c/three.bin": b"thre",
        "other/four.bin": b"four",
    }
    for rel, data in files.items():
        write_file(root / rel, data)

    report = scan_directory(root)

    assert isinstance(report, ScanReport)
    assert report.duplicates == ()
    found = relative_entries(report, root)
    assert set(found) == set(files)
    for rel, data in files.items():
        entry = found[rel]
        assert entry.status is FileStatus.OK
        assert entry.size == len(data)
        assert entry.sha256 == hashlib.sha256(data).hexdigest()


def test_entries_are_sorted_by_path(tmp_path):
    root = tmp_path / "root"
    for name in ["z.bin", "a.bin", "m/n.bin", "b/c/d.bin"]:
        write_file(root / name, name.encode())

    report = scan_directory(root)
    paths = [str(entry.path) for entry in report.entries]

    assert paths == sorted(paths)


def test_accepts_str_root(tmp_path):
    root = tmp_path / "root"
    write_file(root / "file.bin", b"x")

    report = scan_directory(str(root))

    assert [entry.path for entry in report.entries] == [root / "file.bin"]


def test_empty_directory_returns_empty_report(tmp_path):
    root = tmp_path / "root"
    root.mkdir()

    report = scan_directory(root)

    assert report.entries == ()
    assert report.duplicates == ()
    assert report.recoverable_space == 0


def test_nested_empty_directories_return_empty_report(tmp_path):
    root = tmp_path / "root"
    (root / "a" / "b" / "c").mkdir(parents=True)

    assert scan_directory(root).entries == ()


def test_missing_root_returns_empty_report(tmp_path):
    assert scan_directory(tmp_path / "does-not-exist").entries == ()


def test_file_as_root_returns_empty_report(tmp_path):
    path = write_file(tmp_path / "plain.bin", b"x")

    assert scan_directory(path).entries == ()


def test_scan_does_not_modify_files(tmp_path):
    root = tmp_path / "root"
    files = {
        root / "a.bin": b"a" * 100,
        root / "sub" / "b.bin": b"b" * 50,
    }
    for path, data in files.items():
        write_file(path, data)

    before = {
        path: (path.stat().st_size, path.stat().st_mtime_ns, path.read_bytes())
        for path in files
    }
    listing_before = sorted(p.name for p in root.iterdir())

    scan_directory(root)

    after = {
        path: (path.stat().st_size, path.stat().st_mtime_ns, path.read_bytes())
        for path in files
    }
    assert after == before
    assert sorted(p.name for p in root.iterdir()) == listing_before


def test_duplicates_are_not_grouped(tmp_path):
    root = tmp_path / "root"
    write_file(root / "one.bin", b"identical")
    write_file(root / "two.bin", b"identical")

    report = scan_directory(root)

    assert len(report.ok_entries) == 2
    assert report.duplicates == ()
    assert report.recoverable_space == 0


# ---------------------------------------------------------------------------
# Size-first hashing optimization
# ---------------------------------------------------------------------------


def test_unique_size_files_are_not_hashed(tmp_path, monkeypatch):
    root = tmp_path / "root"
    write_file(root / "solo.bin", b"solo!")
    write_file(root / "dup-a.bin", b"aaaa")
    write_file(root / "dup-b.bin", b"aaaa")

    inspected: list[pathlib.Path] = []
    real_inspect = scanner.inspect_file

    def spy(path, **kwargs):
        inspected.append(pathlib.Path(path))
        return real_inspect(path, **kwargs)

    monkeypatch.setattr(scanner, "inspect_file", spy)

    found = relative_entries(scan_directory(root), root)

    assert {path.name for path in inspected} == {"dup-a.bin", "dup-b.bin"}
    assert found["solo.bin"].status is FileStatus.UNIQUE
    assert found["solo.bin"].size == len(b"solo!")
    assert found["solo.bin"].mtime_ns is not None
    assert found["solo.bin"].sha256 is None
    for name in ("dup-a.bin", "dup-b.bin"):
        assert found[name].status is FileStatus.OK
        assert found[name].sha256 == hashlib.sha256(b"aaaa").hexdigest()


def test_same_size_files_are_hashed_even_when_contents_differ(tmp_path):
    root = tmp_path / "root"
    write_file(root / "a.bin", b"aaaa")
    write_file(root / "b.bin", b"bbbb")

    found = relative_entries(scan_directory(root), root)

    assert found["a.bin"].status is FileStatus.OK
    assert found["b.bin"].status is FileStatus.OK
    assert found["a.bin"].sha256 != found["b.bin"].sha256


# ---------------------------------------------------------------------------
# Progress and cancellation
# ---------------------------------------------------------------------------


def test_progress_reports_walk_hash_and_completion(tmp_path):
    root = tmp_path / "root"
    write_file(root / "solo.bin", b"solo!")
    write_file(root / "a.bin", b"aaaa")
    write_file(root / "b.bin", b"aaaa")

    events = []
    scan_directory(root, on_progress=events.append)

    assert events[0].phase is ScanPhase.WALKING
    assert events[0].files_seen == 0
    assert any(event.phase is ScanPhase.PLANNING for event in events)
    assert any(
        event.phase is ScanPhase.HASHING and event.files_total == 2
        for event in events
    )

    final = events[-1]
    assert final.phase is ScanPhase.COMPLETE
    assert final.files_seen == 3
    assert final.files_total == 2
    assert final.files_done == 2
    assert final.bytes_total == 8
    assert final.bytes_done == 8
    assert final.current_path is None


def test_progress_reports_bytes_for_each_chunk(tmp_path):
    root = tmp_path / "root"
    write_file(root / "a.bin", b"abcd")
    write_file(root / "b.bin", b"efgh")

    events = []
    scan_directory(root, chunk_size=2, on_progress=events.append)

    hash_events = [
        event for event in events if event.phase is ScanPhase.HASHING
    ]
    assert hash_events[-1].bytes_done == 8
    assert any(event.bytes_done == 2 for event in hash_events)
    assert any(event.bytes_done == 4 for event in hash_events)


def test_cancel_during_hashing_returns_partial_report(tmp_path, monkeypatch):
    root = tmp_path / "root"
    for name in ("a.bin", "b.bin", "c.bin"):
        write_file(root / name, b"aaaa")

    stop = threading.Event()
    processed: list[str] = []
    real_inspect = scanner.inspect_file

    def inspect_then_cancel(path, **kwargs):
        entry = real_inspect(path, **kwargs)
        processed.append(pathlib.Path(path).name)
        stop.set()
        return entry

    monkeypatch.setattr(scanner, "inspect_file", inspect_then_cancel)

    events = []
    report = scan_directory(
        root,
        on_progress=events.append,
        cancelled=stop.is_set,
    )

    assert processed == ["a.bin"]
    assert [entry.path.name for entry in report.entries] == ["a.bin"]
    final = events[-1]
    assert final.phase is ScanPhase.CANCELLED
    assert final.files_total == 3
    assert final.files_done == 1


def test_cancel_mid_file_returns_partial_report(tmp_path):
    root = tmp_path / "root"
    write_file(root / "a.bin", b"abcd")
    write_file(root / "b.bin", b"efgh")

    stop = threading.Event()
    events = []

    def record(event):
        events.append(event)
        if event.phase is ScanPhase.HASHING and event.bytes_done >= 2:
            stop.set()

    report = scan_directory(
        root,
        chunk_size=2,
        on_progress=record,
        cancelled=stop.is_set,
    )

    # The first file was interrupted mid-hash, so no hash is trustworthy.
    assert report.entries == ()
    assert events[-1].phase is ScanPhase.CANCELLED
    assert events[-1].files_done == 0


def test_cancel_during_walk_returns_empty_report(tmp_path):
    root = tmp_path / "root"
    write_file(root / "a.bin", b"aaaa")

    stop = threading.Event()
    stop.set()
    events = []

    report = scan_directory(
        root,
        on_progress=events.append,
        cancelled=stop.is_set,
    )

    assert report.entries == ()
    assert events[-1].phase is ScanPhase.CANCELLED


# ---------------------------------------------------------------------------
# Minimum size filter
# ---------------------------------------------------------------------------


def test_min_size_filter_excludes_smaller_files(tmp_path, monkeypatch):
    root = tmp_path / "root"
    write_file(root / "empty.bin", b"")
    write_file(root / "small.bin", b"12345")
    write_file(root / "exact.bin", b"0123456789")
    write_file(root / "nested" / "large.bin", b"abcdefghij")

    inspected: list[pathlib.Path] = []
    real_inspect = scanner.inspect_file

    def spy(path, *, chunk_size=CHUNK_SIZE, **kwargs):
        inspected.append(pathlib.Path(path))
        return real_inspect(path, chunk_size=chunk_size, **kwargs)

    monkeypatch.setattr(scanner, "inspect_file", spy)

    report = scan_directory(root, min_size=10)

    found = relative_entries(report, root)
    assert set(found) == {"exact.bin", "nested/large.bin"}
    assert all(entry.status is FileStatus.OK for entry in found.values())
    assert {path.name for path in inspected} == {"exact.bin", "large.bin"}


def test_min_size_zero_includes_empty_files(tmp_path):
    root = tmp_path / "root"
    write_file(root / "empty.bin", b"")

    report = scan_directory(root, min_size=0)

    found = relative_entries(report, root)
    assert found["empty.bin"].status is FileStatus.UNIQUE
    assert found["empty.bin"].size == 0
    assert found["empty.bin"].sha256 is None


def test_min_size_filter_applies_to_nested_files(tmp_path):
    root = tmp_path / "root"
    write_file(root / "a" / "b" / "tiny.bin", b"x")
    write_file(root / "a" / "b" / "big.bin", b"x" * 32)

    found = relative_entries(scan_directory(root, min_size=16), root)

    assert set(found) == {"a/b/big.bin"}


# ---------------------------------------------------------------------------
# Symlinks and junctions
# ---------------------------------------------------------------------------


def test_symlinked_file_is_reported_but_not_hashed(tmp_path):
    root = tmp_path / "root"
    target = write_file(root / "target.bin", b"real content")
    other = write_file(root / "other.bin", b"other conten")
    link = root / "link.bin"
    make_symlink(link, target)

    report = scan_directory(root)
    found = relative_entries(report, root)

    assert found["target.bin"].status is FileStatus.OK
    assert found["target.bin"].sha256 == hashlib.sha256(b"real content").hexdigest()
    assert found["other.bin"].status is FileStatus.OK
    assert found["link.bin"].status is FileStatus.SKIPPED
    assert found["link.bin"].sha256 is None
    assert found["link.bin"].size is None
    assert set(report.ok_entries) == {found["target.bin"], found["other.bin"]}
    assert report.skipped_entries == (found["link.bin"],)


def test_symlink_to_outside_file_is_not_hashed(tmp_path):
    outside = write_file(tmp_path / "outside.bin", b"secret")
    root = tmp_path / "root"
    root.mkdir()
    make_symlink(root / "link.bin", outside)

    report = scan_directory(root)

    assert [entry.status for entry in report.entries] == [FileStatus.SKIPPED]
    assert report.entries[0].sha256 is None


def test_broken_symlink_is_reported_as_skipped(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    make_symlink(root / "broken.bin", tmp_path / "nowhere.bin")

    report = scan_directory(root)

    assert [entry.status for entry in report.entries] == [FileStatus.SKIPPED]


def test_symlinked_directory_is_not_traversed(tmp_path):
    root = tmp_path / "root"
    write_file(root / "real" / "inner.bin", b"inner")
    make_symlink(root / "link", root / "real", directory=True)

    report = scan_directory(root)
    found = relative_entries(report, root)

    assert set(found) == {"real/inner.bin"}
    assert sum(1 for entry in report.entries if entry.path.name == "inner.bin") == 1


def test_symlink_loop_terminates(tmp_path):
    root = tmp_path / "root"
    write_file(root / "sub" / "file.txt", b"x")
    make_symlink(root / "sub" / "loop", root, directory=True)
    make_symlink(root / "loop", root, directory=True)

    report = scan_directory(root)

    assert [entry.path.relative_to(root).as_posix() for entry in report.entries] == [
        "sub/file.txt"
    ]


def test_symlinked_root_is_not_scanned(tmp_path):
    real = tmp_path / "real"
    write_file(real / "file.bin", b"x")
    link = tmp_path / "link"
    make_symlink(link, real, directory=True)

    assert scan_directory(link).entries == ()


def test_junction_is_not_traversed(tmp_path):
    root = tmp_path / "root"
    write_file(root / "target" / "inner.bin", b"inner")
    make_junction(root / "junction", root / "target")

    report = scan_directory(root)
    found = relative_entries(report, root)

    assert set(found) == {"target/inner.bin"}
    assert sum(1 for entry in report.entries if entry.path.name == "inner.bin") == 1


def test_junction_root_is_not_scanned(tmp_path):
    real = tmp_path / "real"
    write_file(real / "file.bin", b"x")
    link = tmp_path / "junction"
    make_junction(link, real)

    assert scan_directory(link).entries == ()


def test_link_entries_are_classified_without_following(tmp_path, monkeypatch):
    """File/dir links and junctions are never read or traversed.

    Uses fake DirEntry objects because creating real symlinks requires a
    privilege that is not always available.
    """
    root = tmp_path / "root"
    root.mkdir()
    write_file(root / "real.bin", b"payload")
    write_file(root / "peer.bin", b"payload")

    with os.scandir(root) as iterator:
        real_entries = {entry.name: entry for entry in iterator}

    fake_entries = [
        real_entries["real.bin"],
        real_entries["peer.bin"],
        FakeDirEntry(root / "file-link.bin", symlink=True),
        FakeDirEntry(root / "dir-link", symlink=True, dir_target=True),
        FakeDirEntry(root / "junction", junction=True),
    ]

    real_scandir = os.scandir

    def fake_scandir(path):
        if pathlib.Path(path) == root:
            return FakeScandir(fake_entries)
        return real_scandir(path)

    monkeypatch.setattr(scanner.os, "scandir", fake_scandir)

    report = scan_directory(root)
    found = relative_entries(report, root)

    assert set(found) == {"real.bin", "peer.bin", "file-link.bin"}
    assert found["real.bin"].status is FileStatus.OK
    assert found["real.bin"].sha256 == hashlib.sha256(b"payload").hexdigest()
    assert found["peer.bin"].status is FileStatus.OK
    assert found["file-link.bin"].status is FileStatus.SKIPPED
    assert found["file-link.bin"].sha256 is None


# ---------------------------------------------------------------------------
# Inaccessible entries and changing files
# ---------------------------------------------------------------------------


def test_inaccessible_directory_does_not_abort_scan(tmp_path, monkeypatch):
    root = tmp_path / "root"
    write_file(root / "visible.bin", b"visible")
    write_file(root / "blocked" / "secret.bin", b"secret")
    blocked = root / "blocked"

    real_scandir = os.scandir

    def failing_scandir(path):
        if pathlib.Path(path) == blocked:
            raise PermissionError(13, "Permission denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(scanner.os, "scandir", failing_scandir)

    report = scan_directory(root)
    found = relative_entries(report, root)

    assert set(found) == {"visible.bin"}
    assert found["visible.bin"].status is FileStatus.UNIQUE
    assert found["visible.bin"].size == len(b"visible")


def test_unreadable_file_is_recorded_and_scan_continues(tmp_path, monkeypatch):
    import inkling_lab.hashing as hashing

    root = tmp_path / "root"
    secret = write_file(root / "secret.bin", b"secret")
    write_file(root / "good.bin", b"good!!")

    real_hash_file = hashing.hash_file

    def guarded_hash_file(path, *, chunk_size=CHUNK_SIZE):
        if pathlib.Path(path) == secret:
            raise PermissionError(13, "Permission denied", str(path))
        return real_hash_file(path, chunk_size=chunk_size)

    monkeypatch.setattr(hashing, "hash_file", guarded_hash_file)

    found = relative_entries(scan_directory(root), root)

    assert found["secret.bin"].status is FileStatus.UNREADABLE
    assert found["secret.bin"].sha256 is None
    assert found["good.bin"].status is FileStatus.OK
    assert found["good.bin"].size == 6


def test_file_vanishing_during_scan_is_missing(tmp_path, monkeypatch):
    root = tmp_path / "root"
    vanish = write_file(root / "vanish.bin", b"x")
    write_file(root / "stay.bin", b"y")

    real_inspect = scanner.inspect_file

    def vanishing_inspect(path, *, chunk_size=CHUNK_SIZE, **kwargs):
        target = pathlib.Path(path)
        if target == vanish:
            target.unlink()
        return real_inspect(target, chunk_size=chunk_size, **kwargs)

    monkeypatch.setattr(scanner, "inspect_file", vanishing_inspect)

    found = relative_entries(scan_directory(root), root)

    assert found["vanish.bin"].status is FileStatus.MISSING
    assert found["vanish.bin"].sha256 is None
    assert found["stay.bin"].status is FileStatus.OK


def test_file_changing_during_scan_is_changed(tmp_path, monkeypatch):
    import inkling_lab.hashing as hashing

    root = tmp_path / "root"
    changing = write_file(root / "changing.bin", b"original")
    write_file(root / "stable.bin", b"stable!!")
    before = changing.stat()
    real_hash_file = hashing.hash_file

    def mutating_hash_file(path, *, chunk_size=CHUNK_SIZE):
        target = pathlib.Path(path)
        if target == changing:
            target.write_bytes(b"replaced content")
            os.utime(
                target, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000)
            )
        return real_hash_file(target, chunk_size=chunk_size)

    monkeypatch.setattr(hashing, "hash_file", mutating_hash_file)

    found = relative_entries(scan_directory(root), root)

    assert found["changing.bin"].status is FileStatus.CHANGED
    assert found["stable.bin"].status is FileStatus.OK


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"min_size": -1},
        {"min_size": -1024},
        {"chunk_size": 0},
        {"chunk_size": -1},
    ],
)
def test_invalid_arguments_are_rejected(tmp_path, kwargs):
    root = tmp_path / "root"
    root.mkdir()

    with pytest.raises(ValueError):
        scan_directory(root, **kwargs)


def test_min_size_filter_does_not_hash_excluded_files(tmp_path, monkeypatch):
    root = tmp_path / "root"
    write_file(root / "tiny.bin", b"x")

    def explode(*args, **kwargs):  # pragma: no cover - must not be called
        raise AssertionError("excluded file was inspected")

    monkeypatch.setattr(scanner, "inspect_file", explode)

    assert scan_directory(root, min_size=10).entries == ()
