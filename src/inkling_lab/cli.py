"""Command-line interface for Inkling-Lab.

Thin orchestration only: parse arguments, scan, group, render. No scanning,
hashing, grouping, or formatting logic lives here.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from inkling_lab import __version__
from inkling_lab.reporting import build_report, render_report
from inkling_lab.scanner import scan_directory

EXIT_OK = 0
EXIT_ERROR = 1


def _non_negative_int(value: str) -> int:
    """argparse type for sizes: an integer >= 0."""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer: {value!r}") from exc
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def _is_junction(path: Path) -> bool:
    """Return True if ``path`` is a junction/mount point (Windows)."""
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is None:
        return False
    try:
        return isjunction(path)
    except OSError:
        return True


def _root_problem(root: Path) -> str | None:
    """Return a human-readable problem with the scan root, or None."""
    try:
        if root.is_symlink() or _is_junction(root):
            return f"refusing to scan symlinked path: {root}"
        if not root.exists():
            return f"directory not found: {root}"
        if not root.is_dir():
            return f"not a directory: {root}"
    except OSError as exc:
        return f"cannot access {root}: {exc}"
    return None


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the ``inkling-lab`` command."""
    parser = argparse.ArgumentParser(
        prog="inkling-lab",
        description="Read-only duplicate file scanner.",
    )
    parser.add_argument(
        "directory",
        help="Directory to scan recursively.",
    )
    parser.add_argument(
        "--min-size",
        type=_non_negative_int,
        default=0,
        metavar="BYTES",
        help="Ignore files smaller than BYTES (default: 0).",
    )
    parser.add_argument(
        "--list-unique",
        action="store_true",
        help=(
            "Also list files whose size is unique and were therefore "
            "not hashed."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return a process exit code.

    A completed scan exits 0 even when duplicates are found; unusable
    arguments exit 2 via argparse, and an unusable scan root exits 1.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    root = Path(args.directory)
    problem = _root_problem(root)
    if problem is not None:
        print(f"inkling-lab: error: {problem}", file=sys.stderr)
        return EXIT_ERROR

    report = build_report(scan_directory(root, min_size=args.min_size))
    sys.stdout.write(
        render_report(report, include_unique=args.list_unique)
    )
    return EXIT_OK
