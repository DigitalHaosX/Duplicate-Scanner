"""Tests for the Inkling-Lab command-line interface."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

from inkling_lab import __version__
from inkling_lab.cli import EXIT_ERROR, EXIT_OK, main

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]


def write_file(path: pathlib.Path, data: bytes) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def make_junction(link: pathlib.Path, target: pathlib.Path) -> None:
    if os.name != "nt":  # pragma: no cover - platform
        pytest.skip("junctions are only available on Windows")
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(link))
    except (AttributeError, OSError) as exc:  # pragma: no cover - platform
        pytest.skip(f"junctions unavailable: {exc}")


# ---------------------------------------------------------------------------
# Normal runs
# ---------------------------------------------------------------------------


def test_cli_reports_duplicates_and_exits_zero(tmp_path, capsys):
    root = tmp_path / "root"
    write_file(root / "photos" / "a.jpg", b"payload")
    write_file(root / "copy.jpg", b"payload")
    write_file(root / "unique.txt", b"different")

    exit_code = main([str(root)])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK == 0
    assert captured.err == ""
    assert "Inkling-Lab scan report" in captured.out
    assert "Scanned files: 3" in captured.out
    assert (
        "Status: ok=2, unique=1, missing=0, changed=0, unreadable=0, skipped=0"
        in captured.out
    )
    assert "Duplicate groups: 1" in captured.out
    assert "1. 2 files, 7 B each, 7 B recoverable" in captured.out
    assert str(root / "photos" / "a.jpg") in captured.out
    assert str(root / "copy.jpg") in captured.out
    assert str(root / "unique.txt") not in captured.out


def test_cli_reports_no_duplicates(tmp_path, capsys):
    root = tmp_path / "root"
    write_file(root / "one.txt", b"one")
    write_file(root / "two.txt", b"two")

    exit_code = main([str(root)])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert "No duplicates found." in captured.out
    assert "Duplicate groups: 0" in captured.out
    assert captured.err == ""


def test_cli_list_unique_flag(tmp_path, capsys):
    root = tmp_path / "root"
    write_file(root / "a.bin", b"aaaa")
    write_file(root / "b.bin", b"bbbb")
    write_file(root / "solo.bin", b"solo!")

    assert main([str(root)]) == EXIT_OK
    default_out = capsys.readouterr().out
    assert "unique=1" in default_out
    assert "solo.bin" not in default_out

    assert main([str(root), "--list-unique"]) == EXIT_OK
    listed_out = capsys.readouterr().out
    assert "unique=1" in listed_out
    unique_lines = [
        line for line in listed_out.splitlines() if line.startswith("unique")
    ]
    assert unique_lines == [f"unique     {root / 'solo.bin'}"]


def test_cli_min_size_filters_files(tmp_path, capsys):
    root = tmp_path / "root"
    write_file(root / "small.bin", b"tiny")
    write_file(root / "large-a.bin", b"x" * 64)
    write_file(root / "large-b.bin", b"x" * 64)

    exit_code = main([str(root), "--min-size", "10"])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert "Scanned files: 2" in captured.out
    assert "Duplicate groups: 1" in captured.out
    assert str(root / "small.bin") not in captured.out


def test_cli_min_size_equals_form(tmp_path, capsys):
    root = tmp_path / "root"
    write_file(root / "small.bin", b"tiny")

    exit_code = main([str(root), "--min-size=10"])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert "Scanned files: 0" in captured.out


def test_cli_output_ends_with_exactly_one_newline(tmp_path, capsys):
    root = tmp_path / "root"
    write_file(root / "one.bin", b"one")

    assert main([str(root)]) == EXIT_OK
    out = capsys.readouterr().out

    assert out.endswith("\n")
    assert not out.endswith("\n\n")


# ---------------------------------------------------------------------------
# Argument errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["-1", "-1024", "not-a-number", "1.5"])
def test_cli_rejects_invalid_min_size(tmp_path, capsys, value):
    root = tmp_path / "root"
    root.mkdir()

    with pytest.raises(SystemExit) as excinfo:
        main([str(root), "--min-size", value])

    captured = capsys.readouterr()
    assert excinfo.value.code == 2
    assert "--min-size" in captured.err
    assert "Traceback" not in captured.err


def test_cli_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])

    captured = capsys.readouterr()
    assert excinfo.value.code == 0
    assert "usage:" in captured.out
    assert "--min-size" in captured.out
    assert "--list-unique" in captured.out


def test_cli_version_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    captured = capsys.readouterr()
    assert excinfo.value.code == 0
    assert f"inkling-lab {__version__}" in captured.out


# ---------------------------------------------------------------------------
# Root errors
# ---------------------------------------------------------------------------


def test_cli_missing_root_is_an_error(tmp_path, capsys):
    missing = tmp_path / "does-not-exist"

    exit_code = main([str(missing)])
    captured = capsys.readouterr()

    assert exit_code == EXIT_ERROR == 1
    assert captured.out == ""
    assert "error:" in captured.err
    assert "directory not found" in captured.err
    assert "Traceback" not in captured.err


def test_cli_file_as_root_is_an_error(tmp_path, capsys):
    path = write_file(tmp_path / "plain.bin", b"x")

    exit_code = main([str(path)])
    captured = capsys.readouterr()

    assert exit_code == EXIT_ERROR
    assert captured.out == ""
    assert "not a directory" in captured.err


def test_cli_symlinked_root_is_refused(tmp_path, capsys):
    real = tmp_path / "real"
    write_file(real / "file.bin", b"x")
    link = tmp_path / "junction"
    make_junction(link, real)

    exit_code = main([str(link)])
    captured = capsys.readouterr()

    assert exit_code == EXIT_ERROR
    assert captured.out == ""
    assert "symlink" in captured.err


# ---------------------------------------------------------------------------
# Read-only guarantee and packaging
# ---------------------------------------------------------------------------


def test_cli_does_not_modify_anything(tmp_path, capsys):
    root = tmp_path / "root"
    files = [
        write_file(root / "a.bin", b"a" * 32),
        write_file(root / "nested" / "b.bin", b"b" * 32),
        write_file(root / "nested" / "c.bin", b"c" * 8),
    ]
    before = {
        path: (path.stat().st_size, path.stat().st_mtime_ns, path.read_bytes())
        for path in files
    }
    listing_before = sorted(p.as_posix() for p in root.rglob("*"))

    assert main([str(root)]) == EXIT_OK
    capsys.readouterr()

    after = {
        path: (path.stat().st_size, path.stat().st_mtime_ns, path.read_bytes())
        for path in files
    }
    assert after == before
    assert sorted(p.as_posix() for p in root.rglob("*")) == listing_before


def test_python_dash_m_execution(tmp_path):
    root = tmp_path / "root"
    write_file(root / "a.bin", b"duplicate")
    write_file(root / "b.bin", b"duplicate")

    result = subprocess.run(
        [sys.executable, "-m", "inkling_lab", str(root)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0
    assert "Inkling-Lab scan report" in result.stdout
    assert "Duplicate groups: 1" in result.stdout
    assert result.stderr == ""


def test_python_dash_m_reports_root_error(tmp_path):
    missing = tmp_path / "does-not-exist"

    result = subprocess.run(
        [sys.executable, "-m", "inkling_lab", str(missing)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == EXIT_ERROR
    assert result.stdout == ""
    assert "directory not found" in result.stderr


def test_installed_console_script_runs(tmp_path):
    suffix = ".exe" if os.name == "nt" else ""
    script = pathlib.Path(sys.executable).with_name(f"inkling-lab{suffix}")
    if not script.exists():  # pragma: no cover - depends on local install
        pytest.skip("inkling-lab console script is not installed")

    result = subprocess.run(
        [str(script), "--version"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert result.returncode == 0
    assert f"inkling-lab {__version__}" in result.stdout
