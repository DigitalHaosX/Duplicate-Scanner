"""Inkling-Lab: a read-only duplicate file scanner."""

from inkling_lab.duplicates import find_duplicates
from inkling_lab.models import ScanPhase, ScanProgress
from inkling_lab.reporting import build_report, format_size, render_report
from inkling_lab.scanner import scan_directory
from inkling_lab.serialize import report_to_dict

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ScanPhase",
    "ScanProgress",
    "build_report",
    "find_duplicates",
    "format_size",
    "render_report",
    "report_to_dict",
    "scan_directory",
]
