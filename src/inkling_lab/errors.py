"""Exceptions used internally by Inkling-Lab."""

from __future__ import annotations


class ScanCancelled(Exception):
    """Raised internally when a scan is cancelled cooperatively.

    ``scan_directory`` catches this exception and returns a partial
    report. It is not raised by ``scan_directory`` itself.
    """
