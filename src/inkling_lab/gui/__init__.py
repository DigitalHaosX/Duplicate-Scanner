"""Tkinter desktop frontend for Inkling-Lab.

The frontend lives in its own package so it stays separate from the scanning
backend; it only calls the public scanner, reporting, and serialization APIs.
"""

from inkling_lab.gui.app import (
    InklingDesktop,
    _short_digest,
    export_is_inside_scan_root,
    format_bytes,
    main,
    report_to_csv,
)

__all__ = [
    "InklingDesktop",
    "_short_digest",
    "export_is_inside_scan_root",
    "format_bytes",
    "main",
    "report_to_csv",
]
