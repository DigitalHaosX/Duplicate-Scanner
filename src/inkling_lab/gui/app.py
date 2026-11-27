"""Tkinter desktop interface for Inkling-Lab.

The interface deliberately delegates all scanning, hashing, grouping, and
text/JSON formatting to the existing Python backend. The scan runs on a
worker thread; Tk widgets are only updated by the main thread.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk

from inkling_lab import __version__
from inkling_lab.models import FileStatus, ScanPhase, ScanProgress, ScanReport
from inkling_lab.reporting import build_report, format_size, render_report
from inkling_lab.scanner import scan_directory
from inkling_lab.serialize import report_to_dict

_BACKGROUND = "#11151c"
_PANEL = "#191f29"
_PANEL_ALT = "#202834"
_BORDER = "#2b3543"
_TEXT = "#edf2f7"
_MUTED = "#9ba8b8"
_ACCENT = "#54d6b2"
_ACCENT_DARK = "#153b38"
_WARNING = "#e7bd6a"
_ERROR = "#f08c88"
_FONT = "Segoe UI"


def _rounded_polygon(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    steps: int = 8,
    **options: object,
) -> int:
    """Draw an exact rounded rectangle from sampled quarter-circle arcs.

    Tk's ``smooth`` polygon spline collapses small corner radii into what looks
    like a square, so the corners are built from explicit arc points instead.
    """
    radius = max(0.0, min(float(radius), (x2 - x1) / 2, (y2 - y1) / 2))
    if radius == 0:
        points: list[float] = [x1, y1, x2, y1, x2, y2, x1, y2]
    else:
        points = []
        for center_x, center_y, start, end in (
            (x2 - radius, y1 + radius, 270.0, 360.0),
            (x2 - radius, y2 - radius, 0.0, 90.0),
            (x1 + radius, y2 - radius, 90.0, 180.0),
            (x1 + radius, y1 + radius, 180.0, 270.0),
        ):
            for index in range(steps + 1):
                angle = math.radians(start + (end - start) * index / steps)
                points.append(center_x + radius * math.cos(angle))
                points.append(center_y + radius * math.sin(angle))
    return canvas.create_polygon(points, smooth=False, **options)


class _RoundedButton(tk.Canvas):
    """A flat canvas button with rounded corners and hover/pressed states."""

    _THEMES = {
        "accent": {
            "background": _ACCENT,
            "foreground": "#0d201c",
            "active": "#78e6c7",
            "pressed": "#36b99a",
            "disabled_background": "#344b48",
            "disabled_foreground": "#9ba8a5",
            "font": (_FONT, 10, "bold"),
        },
        "secondary": {
            "background": _PANEL_ALT,
            "foreground": _TEXT,
            "active": "#303b4a",
            "pressed": "#17202a",
            "disabled_background": "#1b222c",
            "disabled_foreground": "#6b7887",
            "font": (_FONT, 10),
        },
        "danger": {
            "background": "#4a292d",
            "foreground": "#ffd8d5",
            "active": "#633338",
            "pressed": "#3a2024",
            "disabled_background": "#2a1c1f",
            "disabled_foreground": "#8a6a6d",
            "font": (_FONT, 10),
        },
        "tab": {
            "background": _PANEL_ALT,
            "foreground": _MUTED,
            "active": "#26313d",
            "pressed": "#1b222c",
            "disabled_background": _PANEL_ALT,
            "disabled_foreground": _MUTED,
            "font": (_FONT, 10),
        },
        "tab_selected": {
            "background": _ACCENT_DARK,
            "foreground": _ACCENT,
            "active": _ACCENT_DARK,
            "pressed": _ACCENT_DARK,
            "disabled_background": _ACCENT_DARK,
            "disabled_foreground": _ACCENT,
            "font": (_FONT, 10),
        },
    }

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command=None,
        *,
        kind: str = "secondary",
        padx: int = 13,
        pady: int = 8,
        radius: int = 9,
        background: str = _BACKGROUND,
        state: str = "normal",
    ) -> None:
        theme = dict(self._THEMES[kind])
        self._font = tkfont.Font(
            family=theme["font"][0],
            size=theme["font"][1],
            weight=theme["font"][2] if len(theme["font"]) > 2 else "normal",
        )
        super().__init__(
            parent,
            width=self._font.measure(text) + padx * 2,
            height=self._font.metrics("linespace") + pady * 2,
            background=background,
            highlightthickness=0,
            borderwidth=0,
            takefocus=1,
            cursor="hand2" if state != "disabled" else "arrow",
        )
        self._text = text
        self._command = command
        self._theme = theme
        self._kind = kind
        self._radius = radius
        self._state = state
        self._hovered = False
        self._pressed = False
        self._draw()
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<Configure>", lambda _event: self._draw(), add="+")
        self.bind("<Return>", lambda _event: self.invoke(), add="+")
        self.bind("<space>", lambda _event: self.invoke(), add="+")

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1 or height <= 1:
            width = int(self["width"])
            height = int(self["height"])
        theme = self._theme
        if self._state == "disabled":
            fill = theme["disabled_background"]
            foreground = theme["disabled_foreground"]
        else:
            fill = theme["background"]
            if self._pressed:
                fill = theme["pressed"]
            elif self._hovered:
                fill = theme["active"]
            foreground = theme["foreground"]
        _rounded_polygon(
            self,
            1,
            1,
            width - 1,
            height - 1,
            self._radius,
            fill=fill,
            outline="",
            tags="background",
        )
        self.create_text(
            width / 2,
            height / 2,
            text=self._text,
            fill=foreground,
            font=self._font,
            tags="label",
        )

    def _on_enter(self, _event: tk.Event) -> None:
        if self._state != "disabled":
            self._hovered = True
            self._draw()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._pressed = False
        self._draw()
        self.configure(cursor="hand2")

    def _on_press(self, _event: tk.Event) -> None:
        if self._state != "disabled":
            self._pressed = True
            self.configure(cursor="hand2")
            self._draw()

    def _on_release(self, event: tk.Event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        if (
            was_pressed
            and self._state != "disabled"
            and 0 <= event.x <= self.winfo_width()
            and 0 <= event.y <= self.winfo_height()
        ):
            self.invoke()

    def invoke(self) -> None:
        if self._state != "disabled" and self._command is not None:
            self._command()

    def configure(self, cnf=None, **kw):  # type: ignore[override]
        state = kw.pop("state", None)
        if isinstance(cnf, dict):
            cnf = dict(cnf)
            state = cnf.pop("state", state)
        result = super().configure(cnf, **kw)
        if state is not None:
            self._state = state
            self._hovered = False
            self._pressed = False
            self.configure(cursor="hand2" if state != "disabled" else "arrow")
            self._draw()
        return result

    config = configure

    def set_state(self, state: str) -> None:
        self.configure(state=state)

    def set_kind(self, kind: str) -> None:
        """Swap the colour theme, used for selected/unselected tabs."""
        if kind == self._kind:
            return
        self._kind = kind
        self._theme = dict(self._THEMES[kind])
        self._draw()


class _TreeTooltip:
    """Show complete cell text when a result-table value is clipped."""

    def __init__(self, tree: ttk.Treeview) -> None:
        self.tree = tree
        self.full_values: dict[tuple[str, str], str] = {}
        self.pending: str | None = None
        self.pending_key: tuple[str, str] | None = None
        self.window: tk.Toplevel | None = None
        self.measure_font = tkfont.Font(family=_FONT, size=9)
        tree.bind("<Motion>", self._on_motion, add="+")
        tree.bind("<Leave>", self._hide, add="+")
        tree.bind("<ButtonPress>", self._hide, add="+")

    def _on_motion(self, event: tk.Event) -> None:
        row = self.tree.identify_row(event.y)
        column_id = self.tree.identify_column(event.x)
        columns = self.tree["columns"]
        if not row or not column_id.startswith("#"):
            self._hide()
            return
        try:
            index = int(column_id[1:]) - 1
            column = columns[index]
        except (ValueError, IndexError):
            self._hide()
            return

        displayed = self.tree.set(row, column)
        full_text = self.full_values.get((row, column), displayed)
        available = max(50, self.tree.column(column, "width") - 18)
        if not displayed or (
            full_text == displayed and self.measure_font.measure(displayed) <= available
        ):
            self._hide()
            return

        key = (row, column)
        if key == self.pending_key:
            return
        self._hide()
        self.pending_key = key
        self.pending = self.tree.after(
            450,
            lambda text=full_text, x=event.x_root, y=event.y_root: self._show(
                text, x, y
            ),
        )

    def _show(self, text: str, screen_x: int, screen_y: int) -> None:
        self.pending = None
        if not self.tree.winfo_exists():
            return
        tip = tk.Toplevel(self.tree)
        tip.overrideredirect(True)
        tip.configure(background=_BORDER)
        label = tk.Label(
            tip,
            text=text,
            background=_PANEL_ALT,
            foreground=_TEXT,
            font=(_FONT, 9),
            justify="left",
            wraplength=620,
            padx=10,
            pady=8,
            borderwidth=1,
        )
        label.pack(padx=1, pady=1)
        tip.update_idletasks()
        x = min(screen_x + 14, tip.winfo_screenwidth() - tip.winfo_width() - 8)
        y = min(screen_y + 18, tip.winfo_screenheight() - tip.winfo_height() - 8)
        tip.geometry(f"+{max(4, x)}+{max(4, y)}")
        self.window = tip

    def _hide(self, _event: tk.Event | None = None) -> None:
        if self.pending is not None:
            try:
                self.tree.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
        self.pending_key = None
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None


def format_bytes(value: int) -> str:
    """Format a non-negative byte count for the dashboard."""
    return format_size(value)


def _short_digest(digest: str) -> str:
    """Keep the hash column compact; the full digest is available on hover."""
    if len(digest) <= 24:
        return digest
    return f"{digest[:12]}…{digest[-8:]}"


def report_to_csv(report: ScanReport) -> str:
    """Serialize duplicate members to CSV using the standard library."""
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        (
            "group_sha256",
            "group_size_bytes",
            "group_recoverable_bytes",
            "file_name",
            "path",
            "file_size_bytes",
            "file_sha256",
        )
    )
    for group in report.duplicates:
        group_size = group.files[0].size if group.files else None
        for entry in group.files:
            writer.writerow(
                (
                    group.sha256,
                    group_size,
                    group.recoverable_space,
                    entry.path.name,
                    str(entry.path),
                    entry.size,
                    entry.sha256,
                )
            )
    return output.getvalue()


def export_is_inside_scan_root(destination: str | Path, root: str | Path) -> bool:
    """Prevent a report export from writing into the directory being scanned."""
    try:
        target = Path(destination).resolve()
        scan_root = Path(root).resolve()
        return target == scan_root or target.is_relative_to(scan_root)
    except (OSError, ValueError):
        # If containment cannot be established, fail closed.
        return True


class InklingDesktop:
    """The single-window desktop application."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"Inkling-Lab {__version__}")
        self.root.geometry("1160x820")
        self.root.minsize(900, 680)
        self.root.configure(background=_BACKGROUND)

        self.folder = tk.StringVar()
        self.min_size = tk.StringVar(value="0")
        self.status_text = tk.StringVar(value="Choose a folder to begin.")
        self.files_seen = tk.StringVar(value="0")
        self.files_hashed = tk.StringVar(value="0 / 0")
        self.elapsed = tk.StringVar(value="00:00")
        self.current_path = tk.StringVar(value="")
        self.summary_values = {
            "files": tk.StringVar(value="—"),
            "groups": tk.StringVar(value="—"),
            "copies": tk.StringVar(value="—"),
            "space": tk.StringVar(value="—"),
        }

        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel_event: threading.Event | None = None
        self.scan_thread: threading.Thread | None = None
        self.scan_started_at: float | None = None
        self.active_report: ScanReport | None = None
        self.scan_root: Path | None = None
        self.last_progress: ScanProgress | None = None
        self._progress_running = False

        self._configure_styles()
        self._build_layout()
        self.duplicate_tree.insert(
            "",
            "end",
            values=("Ready to scan", "Choose a folder and start a scan.", "", ""),
            tags=("empty",),
        )
        self.issue_tree.insert(
            "",
            "end",
            values=("No scan yet", "", "Status details will appear here.", ""),
            tags=("empty",),
        )
        self.root.after(100, self._drain_events)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.bind("<Control-o>", lambda _event: self._browse())
        self.root.bind("<F5>", lambda _event: self._start_scan())
        self.root.bind("<Escape>", lambda _event: self._cancel_scan())

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            ".",
            background=_BACKGROUND,
            foreground=_TEXT,
            font=(_FONT, 10),
        )
        style.configure("TFrame", background=_BACKGROUND)
        style.configure("Panel.TFrame", background=_PANEL)
        style.configure("CardShell.TFrame", background=_BACKGROUND)
        style.configure(
            "TLabel", background=_BACKGROUND, foreground=_TEXT, font=(_FONT, 10)
        )
        style.configure(
            "Muted.TLabel",
            background=_BACKGROUND,
            foreground=_MUTED,
            font=(_FONT, 9),
        )
        style.configure(
            "Panel.TLabel", background=_PANEL, foreground=_TEXT, font=(_FONT, 10)
        )
        style.configure(
            "PanelMuted.TLabel",
            background=_PANEL,
            foreground=_MUTED,
            font=(_FONT, 9),
        )
        style.configure(
            "Title.TLabel",
            background=_BACKGROUND,
            foreground=_TEXT,
            font=(_FONT, 20, "bold"),
        )
        style.configure(
            "Section.TLabel",
            background=_PANEL,
            foreground=_TEXT,
            font=(_FONT, 11, "bold"),
        )
        style.configure(
            "Version.TLabel",
            background=_ACCENT_DARK,
            foreground=_ACCENT,
            font=(_FONT, 9, "bold"),
        )
        style.configure(
            "Metric.TLabel",
            background=_PANEL,
            foreground=_TEXT,
            font=(_FONT, 23, "bold"),
        )
        style.configure(
            "AccentMetric.TLabel",
            background=_PANEL,
            foreground=_ACCENT,
            font=(_FONT, 24, "bold"),
        )
        style.configure(
            "Accent.TButton",
            background=_ACCENT,
            foreground="#0d201c",
            font=(_FONT, 10, "bold"),
            padding=(15, 9),
            borderwidth=0,
            focuscolor=_ACCENT,
        )
        style.map(
            "Accent.TButton",
            background=[
                ("pressed", "#36b99a"),
                ("active", "#78e6c7"),
                ("disabled", "#344b48"),
            ],
            foreground=[("disabled", "#9ba8a5")],
        )
        style.configure(
            "Secondary.TButton",
            background=_PANEL_ALT,
            foreground=_TEXT,
            padding=(11, 8),
            borderwidth=0,
            focuscolor=_ACCENT,
        )
        style.map(
            "Secondary.TButton",
            background=[("pressed", "#17202a"), ("active", "#303b4a")],
        )
        style.configure(
            "Danger.TButton",
            background="#4a292d",
            foreground="#ffd8d5",
            padding=(12, 8),
            borderwidth=0,
        )
        style.map(
            "Danger.TButton",
            background=[("pressed", "#3a2024"), ("active", "#633338")],
        )
        style.configure(
            "TEntry",
            fieldbackground=_PANEL_ALT,
            foreground=_TEXT,
            insertcolor=_TEXT,
            bordercolor=_BORDER,
            padding=8,
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", _ACCENT)],
            lightcolor=[("focus", _ACCENT)],
        )
        style.configure(
            "TNotebook",
            background=_BACKGROUND,
            borderwidth=0,
            focuscolor=_ACCENT,
            tabmargins=(0, 5, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=_PANEL_ALT,
            foreground=_MUTED,
            padding=(18, 10),
            borderwidth=0,
            focuscolor=_ACCENT,
            bordercolor=_BORDER,
            lightcolor=_PANEL_ALT,
            darkcolor=_PANEL_ALT,
            relief="flat",
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", _PANEL), ("active", "#26313d")],
            foreground=[("selected", _ACCENT)],
            bordercolor=[("selected", _BORDER)],
            lightcolor=[("selected", _PANEL)],
            darkcolor=[("selected", _PANEL)],
        )
        style.configure(
            "Treeview",
            background=_PANEL,
            fieldbackground=_PANEL,
            foreground=_TEXT,
            rowheight=32,
            borderwidth=0,
            font=(_FONT, 9),
            relief="flat",
            bordercolor=_BORDER,
            lightcolor=_PANEL,
            darkcolor=_PANEL,
            focuscolor=_ACCENT,
        )
        style.configure(
            "Treeview.Heading",
            background=_PANEL_ALT,
            foreground=_MUTED,
            font=(_FONT, 9, "bold"),
            relief="flat",
            padding=(8, 8),
            bordercolor=_BORDER,
            lightcolor=_PANEL_ALT,
            darkcolor=_PANEL_ALT,
        )
        style.map(
            "Treeview",
            background=[("selected", "#26413f")],
            foreground=[("selected", _TEXT)],
        )
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=_PANEL_ALT,
            background=_ACCENT,
            bordercolor=_PANEL,
            lightcolor=_ACCENT,
            darkcolor=_ACCENT,
        )
        style.configure(
            "Warning.Horizontal.TProgressbar",
            troughcolor=_PANEL_ALT,
            background=_WARNING,
            bordercolor=_PANEL,
            lightcolor=_WARNING,
            darkcolor=_WARNING,
        )
        style.configure(
            "Error.Horizontal.TProgressbar",
            troughcolor=_PANEL_ALT,
            background=_ERROR,
            bordercolor=_PANEL,
            lightcolor=_ERROR,
            darkcolor=_ERROR,
        )
        for orientation in ("Vertical", "Horizontal"):
            style.configure(
                f"Dark.{orientation}.TScrollbar",
                troughcolor=_PANEL_ALT,
                background=_PANEL_ALT,
                darkcolor=_BORDER,
                lightcolor=_BORDER,
                bordercolor=_BORDER,
                arrowcolor=_MUTED,
                relief="flat",
            )
            style.map(
                f"Dark.{orientation}.TScrollbar",
                background=[("active", "#354150")],
            )

    def _build_layout(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        header = ttk.Frame(self.root, padding=(26, 12, 26, 8))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        mark = tk.Canvas(
            header, width=42, height=42, background=_BACKGROUND, highlightthickness=0
        )
        mark.grid(row=0, column=0, rowspan=2, padx=(0, 12))
        _rounded_polygon(
            mark, 2, 2, 40, 40, 10, fill=_PANEL_ALT, outline=_BORDER, width=1
        )
        mark.create_rectangle(11, 10, 23, 27, outline=_ACCENT, width=2)
        mark.create_line(15, 15, 20, 15, fill=_ACCENT, width=1)
        mark.create_line(15, 19, 20, 19, fill=_ACCENT, width=1)
        mark.create_line(19, 17, 29, 17, fill=_ACCENT, width=2)
        mark.create_line(29, 17, 29, 31, fill=_ACCENT, width=2)
        mark.create_line(29, 31, 17, 31, fill=_ACCENT, width=2)
        ttk.Label(header, text="Inkling-Lab", style="Title.TLabel").grid(
            row=0, column=1, sticky="sw"
        )
        ttk.Label(
            header,
            text="READ-ONLY DUPLICATE SCANNER",
            style="Muted.TLabel",
        ).grid(row=1, column=1, sticky="nw", pady=(2, 0))
        ttk.Label(
            header, text=f"v{__version__}", style="Version.TLabel", padding=(9, 4)
        ).grid(row=0, column=2, padx=(0, 9))
        _RoundedButton(
            header,
            "⚙  Settings",
            self._show_settings,
            background=_BACKGROUND,
        ).grid(row=0, column=3, rowspan=2, sticky="e")

        body = ttk.Frame(self.root, padding=(26, 0, 26, 14))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=5, uniform="dashboard")
        body.columnconfigure(1, weight=7, uniform="dashboard")
        body.rowconfigure(2, weight=1)

        self._build_scan_panel(body)
        self._build_progress_panel(body)
        self._build_summary(body)
        self._build_results(body)

    def _panel(
        self, parent: ttk.Frame, *, padding: int | tuple[int, int] = 17
    ) -> ttk.Frame:
        pad_x, pad_y = (padding, padding) if isinstance(padding, int) else padding
        frame = ttk.Frame(parent, style="CardShell.TFrame", padding=padding)
        surface = tk.Canvas(
            frame,
            background=_BACKGROUND,
            highlightthickness=0,
            borderwidth=0,
            takefocus=False,
        )
        # ttk padding insets child placement; negative offsets and compensating
        # size make the surface span the whole card, not just its content area.
        surface.place(
            x=-pad_x,
            y=-pad_y,
            relwidth=1,
            relheight=1,
            width=pad_x * 2,
            height=pad_y * 2,
        )
        surface.tk.call("lower", surface._w)

        def draw_surface(event: tk.Event) -> None:
            surface.delete("surface")
            width = max(4, event.width)
            height = max(4, event.height)
            _rounded_polygon(
                surface,
                1,
                1,
                width - 1,
                height - 1,
                14,
                fill=_PANEL,
                outline=_BORDER,
                width=1,
                tags="surface",
            )

        surface.bind("<Configure>", draw_surface)
        return frame

    def _build_scan_panel(self, parent: ttk.Frame) -> None:
        panel = self._panel(parent, padding=13)
        self.scan_panel = panel
        panel.grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8)
        )
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text="Scan a folder", style="Section.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 9)
        )
        ttk.Label(panel, text="Folder", style="PanelMuted.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12)
        )
        self.folder_entry = ttk.Entry(
            panel, textvariable=self.folder, state="readonly"
        )
        self.folder_entry.grid(row=1, column=1, sticky="ew", padx=(0, 9))
        self.browse_button = _RoundedButton(
            panel,
            "Browse…",
            self._browse,
            background=_PANEL,
        )
        self.browse_button.grid(row=1, column=2, padx=(0, 7))
        self.clear_button = _RoundedButton(
            panel,
            "Clear",
            self._clear_folder,
            background=_PANEL,
        )
        self.clear_button.grid(row=1, column=3)

        options = ttk.Frame(panel, style="Panel.TFrame")
        options.grid(row=2, column=1, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Label(options, text="Minimum size", style="PanelMuted.TLabel").pack(
            side="left", padx=(0, 9)
        )
        self.min_size_entry = ttk.Entry(
            options, textvariable=self.min_size, width=12
        )
        self.min_size_entry.pack(side="left")
        ttk.Label(
            options,
            text="bytes  ·  0 includes empty files",
            style="PanelMuted.TLabel",
        ).pack(side="left", padx=(8, 0))

        actions = ttk.Frame(panel, style="Panel.TFrame")
        actions.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.start_button = _RoundedButton(
            actions,
            "▶  Start scan",
            self._start_scan,
            kind="accent",
            padx=15,
            pady=9,
            background=_PANEL,
        )
        self.start_button.pack(side="left", padx=(0, 8))
        self.cancel_button = _RoundedButton(
            actions,
            "Cancel",
            self._cancel_scan,
            kind="danger",
            padx=13,
            state="disabled",
            background=_PANEL,
        )
        self.cancel_button.pack(side="left")

    def _build_progress_panel(self, parent: ttk.Frame) -> None:
        panel = self._panel(parent, padding=11)
        panel.grid(row=1, column=0, sticky="nsew", padx=(0, 8), pady=(0, 8))
        panel.columnconfigure(0, weight=1)
        top = ttk.Frame(panel, style="Panel.TFrame")
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)
        self.status_indicator = tk.Canvas(
            top,
            width=14,
            height=14,
            background=_PANEL,
            highlightthickness=0,
            takefocus=False,
        )
        self.status_indicator.grid(row=0, column=0, padx=(0, 7))
        self._status_dot = self.status_indicator.create_oval(
            3, 3, 11, 11, fill=_MUTED, outline=""
        )
        self.status_label = ttk.Label(
            top, textvariable=self.status_text, style="Panel.TLabel"
        )
        self.status_label.grid(row=0, column=1, sticky="w")
        self.progress_bar = ttk.Progressbar(
            panel, mode="indeterminate", style="Horizontal.TProgressbar"
        )
        self.progress_bar.grid(
            row=1, column=0, sticky="ew", pady=(10, 0)
        )
        self.progress_bar.stop()
        stats = ttk.Frame(panel, style="Panel.TFrame")
        stats.grid(row=2, column=0, sticky="ew", pady=(11, 0))
        for col in range(3):
            stats.columnconfigure(col, weight=1)
        self._progress_stat(stats, 0, "FILES DISCOVERED", self.files_seen)
        self._progress_stat(stats, 1, "FILES HASHED", self.files_hashed)
        self._progress_stat(stats, 2, "ELAPSED", self.elapsed)
        self.current_path_label = ttk.Label(
            panel,
            textvariable=self.current_path,
            style="PanelMuted.TLabel",
            wraplength=420,
        )
        self.current_path_label.grid(
            row=3, column=0, sticky="ew", pady=(11, 0)
        )
        self.current_path_label.bind(
            "<Configure>",
            lambda event: self.current_path_label.configure(
                wraplength=max(230, event.width - 8)
            ),
        )

    @staticmethod
    def _progress_stat(
        parent: ttk.Frame, column: int, label: str, value: tk.StringVar
    ) -> None:
        block = ttk.Frame(parent, style="Panel.TFrame")
        block.grid(row=0, column=column, sticky="w")
        ttk.Label(
            block,
            text=label,
            style="PanelMuted.TLabel",
            font=(_FONT, 8, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            block, textvariable=value, style="Panel.TLabel", font=(_FONT, 11, "bold")
        ).pack(anchor="w", pady=(2, 0))

    @staticmethod
    def _draw_metric_icon(canvas: tk.Canvas, kind: str) -> None:
        canvas.create_oval(4, 4, 32, 32, fill=_ACCENT_DARK, outline="")
        if kind == "files":
            canvas.create_rectangle(13, 10, 23, 27, outline=_ACCENT, width=1.5)
            canvas.create_line(15, 15, 21, 15, fill=_ACCENT, width=1)
            canvas.create_line(15, 19, 21, 19, fill=_ACCENT, width=1)
            canvas.create_line(15, 23, 20, 23, fill=_ACCENT, width=1)
        elif kind == "groups":
            for x, y in ((13, 18), (22, 14), (22, 24)):
                canvas.create_oval(
                    x - 2, y - 2, x + 2, y + 2, outline=_ACCENT, width=1.5
                )
            canvas.create_line(15, 17, 20, 15, fill=_ACCENT, width=1)
            canvas.create_line(15, 20, 20, 23, fill=_ACCENT, width=1)
        elif kind == "copies":
            canvas.create_rectangle(11, 13, 21, 26, outline=_ACCENT, width=1.5)
            canvas.create_rectangle(16, 10, 26, 23, outline=_ACCENT, width=1.5)
        else:
            canvas.create_line(11, 27, 26, 27, fill=_ACCENT, width=1.3)
            canvas.create_line(12, 25, 12, 20, fill=_ACCENT, width=2)
            canvas.create_line(18, 25, 18, 15, fill=_ACCENT, width=2)
            canvas.create_line(24, 25, 24, 11, fill=_ACCENT, width=2)

    def _set_status(self, text: str, state: str = "idle") -> None:
        colors = {
            "idle": _MUTED,
            "walking": _ACCENT,
            "hashing": _ACCENT,
            "complete": _ACCENT,
            "cancelled": _WARNING,
            "error": _ERROR,
        }
        color = colors.get(state, _MUTED)
        self.status_text.set(text)
        self.status_indicator.itemconfigure(self._status_dot, fill=color)
        self.status_label.configure(foreground=color)

    def _build_summary(self, parent: ttk.Frame) -> None:
        wrapper = ttk.Frame(parent, style="TFrame")
        wrapper.grid(row=1, column=1, sticky="nsew", pady=(0, 8))
        for column in range(2):
            wrapper.columnconfigure(column, weight=1, uniform="summary")
            wrapper.rowconfigure(column, weight=1, uniform="summary")
        metrics = (
            ("FILES SCANNED", "files", "files"),
            ("DUPLICATE GROUPS", "groups", "groups"),
            ("DUPLICATE FILES", "copies", "copies"),
            ("RECOVERABLE SPACE", "space", "space"),
        )
        self.metric_cards: list[ttk.Frame] = []
        for index, (title, key, icon) in enumerate(metrics):
            row, column = divmod(index, 2)
            card = self._panel(wrapper, padding=(16, 12))
            self.metric_cards.append(card)
            card.grid(
                row=row,
                column=column,
                sticky="nsew",
                padx=(0, 6) if column == 0 else (2, 0),
                pady=(0, 4) if row == 0 else (2, 0),
            )
            label_row = ttk.Frame(card, style="Panel.TFrame")
            label_row.pack(fill="x")
            icon_canvas = tk.Canvas(
                label_row,
                width=36,
                height=36,
                background=_PANEL,
                highlightthickness=0,
                takefocus=False,
            )
            icon_canvas.pack(side="left", padx=(0, 8))
            self._draw_metric_icon(icon_canvas, icon)
            ttk.Label(
                label_row,
                text=title,
                style="PanelMuted.TLabel",
                font=(_FONT, 8, "bold"),
            ).pack(side="left", anchor="center")
            ttk.Label(
                card,
                textvariable=self.summary_values[key],
                style="AccentMetric.TLabel" if key == "space" else "Metric.TLabel",
            ).pack(anchor="w", pady=(4, 0))

    def _build_results(self, parent: ttk.Frame) -> None:
        panel = self._panel(parent, padding=(10, 8))
        panel.grid(row=2, column=0, columnspan=2, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)

        top = ttk.Frame(panel, style="Panel.TFrame")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text="Scan results", style="Section.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(top, text="Export", style="PanelMuted.TLabel").grid(
            row=0, column=1, sticky="e", padx=(0, 7)
        )
        self.export_buttons: list[_RoundedButton] = []
        for text, kind in (("JSON", "json"), ("CSV", "csv"), ("TXT", "txt")):
            button = _RoundedButton(
                top,
                text,
                lambda export_kind=kind: self._export(export_kind),
                state="disabled",
                background=_PANEL,
            )
            button.grid(row=0, column=2 + len(self.export_buttons), padx=(0, 5))
            self.export_buttons.append(button)

        tab_bar = ttk.Frame(panel, style="Panel.TFrame")
        tab_bar.grid(row=1, column=0, sticky="w")
        page_holder = ttk.Frame(panel, style="Panel.TFrame")
        page_holder.grid(row=2, column=0, sticky="nsew")
        panel.rowconfigure(2, weight=1)
        page_holder.columnconfigure(0, weight=1)
        page_holder.rowconfigure(0, weight=1)
        duplicate_tab = ttk.Frame(
            page_holder, style="Panel.TFrame", padding=(0, 6, 0, 0)
        )
        issue_tab = ttk.Frame(
            page_holder, style="Panel.TFrame", padding=(0, 6, 0, 0)
        )
        self._tab_pages: list[ttk.Frame] = [duplicate_tab, issue_tab]
        for page in self._tab_pages:
            page.grid(row=0, column=0, sticky="nsew")
        self._tab_buttons: list[_RoundedButton] = []
        for index, text in enumerate(("Duplicates", "Other statuses")):
            button = _RoundedButton(
                tab_bar,
                text,
                lambda tab=index: self._select_tab(tab),
                kind="tab",
                padx=16,
                pady=7,
                background=_PANEL,
            )
            button.pack(side="left", padx=(0, 6), pady=(0, 6))
            self._tab_buttons.append(button)
        self._select_tab(0)
        self.duplicate_tree = self._make_tree(
            duplicate_tab,
            (
                ("item", "Group / file", 200, False),
                ("path", "Full path", 390, True),
                ("size", "File size", 105, False),
                ("hash", "SHA-256", 210, False),
            ),
        )
        self.duplicate_tooltip = _TreeTooltip(self.duplicate_tree)
        self.duplicate_tree.bind(
            "<Control-c>",
            lambda _event: self._copy_result_value(
                self.duplicate_tree, self.duplicate_tooltip
            ),
            add="+",
        )
        self.duplicate_tree.tag_configure(
            "group",
            background="#222d38",
            foreground=_ACCENT,
            font=(_FONT, 9, "bold"),
        )
        self.duplicate_tree.tag_configure(
            "empty", foreground=_MUTED, background=_PANEL
        )
        self.duplicate_tree.tag_configure(
            "copy_even", background="#1d2530", foreground=_TEXT
        )
        self.duplicate_tree.tag_configure(
            "copy_odd", background=_PANEL, foreground=_TEXT
        )
        self.issue_tree = self._make_tree(
            issue_tab,
            (
                ("status", "Status", 130, False),
                ("name", "File", 220, False),
                ("path", "Full path", 520, True),
                ("size", "File size", 110, False),
            ),
        )
        self.issue_tooltip = _TreeTooltip(self.issue_tree)
        self.issue_tree.bind(
            "<Control-c>",
            lambda _event: self._copy_result_value(
                self.issue_tree, self.issue_tooltip
            ),
            add="+",
        )
        self.issue_tree.tag_configure(
            "missing", foreground=_WARNING, background=_PANEL
        )
        self.issue_tree.tag_configure(
            "changed", foreground=_WARNING, background=_PANEL
        )
        self.issue_tree.tag_configure(
            "unreadable", foreground=_ERROR, background=_PANEL
        )
        self.issue_tree.tag_configure(
            "skipped", foreground=_MUTED, background=_PANEL
        )
        self.issue_tree.tag_configure("row_even", background="#1d2530")
        self.issue_tree.tag_configure("row_odd", background=_PANEL)

    def _select_tab(self, index: int) -> None:
        for position, button in enumerate(self._tab_buttons):
            button.set_kind("tab_selected" if position == index else "tab")
        self._tab_pages[index].tkraise()

    @staticmethod
    def _make_tree(
        parent: ttk.Frame,
        columns: tuple[tuple[str, str, int, bool], ...],
    ) -> ttk.Treeview:
        names = tuple(column[0] for column in columns)
        tree = ttk.Treeview(
            parent, columns=names, show="headings", selectmode="browse"
        )
        for name, title, width, stretch in columns:
            tree.heading(name, text=title, anchor="w")
            tree.column(name, width=width, minwidth=80, stretch=stretch, anchor="w")
        vertical = ttk.Scrollbar(
            parent,
            orient="vertical",
            command=tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        horizontal = ttk.Scrollbar(
            parent,
            orient="horizontal",
            command=tree.xview,
            style="Dark.Horizontal.TScrollbar",
        )
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        return tree

    def _browse(self) -> None:
        selected = filedialog.askdirectory(
            parent=self.root,
            title="Choose a folder to scan",
            mustexist=True,
        )
        if selected:
            self.folder.set(selected)
            self._clear_results()
            self.scan_root = None
            self._set_status("Folder selected. Ready to scan.")

    def _clear_folder(self) -> None:
        if self.scan_thread and self.scan_thread.is_alive():
            return
        self.folder.set("")
        self.scan_root = None
        self._clear_results()
        self._set_status("Choose a folder to begin.")

    def _start_scan(self) -> None:
        if self.scan_thread and self.scan_thread.is_alive():
            return
        raw_root = self.folder.get().strip()
        if not raw_root:
            messagebox.showinfo("Choose a folder", "Select a folder before scanning.")
            return
        try:
            min_size = int(self.min_size.get().strip())
            if min_size < 0:
                raise ValueError
        except ValueError:
            self._set_status("Minimum size must be 0 bytes or greater.", "error")
            messagebox.showerror(
                "Invalid minimum size", "Enter a whole number of bytes (0 or more)."
            )
            return

        root = Path(raw_root)
        try:
            is_junction = getattr(os.path, "isjunction", lambda _path: False)
            if root.is_symlink() or is_junction(root):
                raise ValueError("For safety, a link or junction cannot be scanned.")
            if not root.is_dir():
                raise ValueError("The selected path is not an accessible directory.")
        except (OSError, ValueError) as exc:
            self._set_status("This folder cannot be scanned.", "error")
            messagebox.showerror("Cannot scan this folder", str(exc))
            return

        self._clear_results()
        self.duplicate_tree.insert(
            "",
            "end",
            values=("Scanning…", "Results will appear here when the scan finishes.", "", ""),
            tags=("empty",),
        )
        self.issue_tree.insert(
            "",
            "end",
            values=("Scanning…", "", "Status details will appear after the scan.", ""),
            tags=("empty",),
        )
        self.scan_root = root.resolve()
        self.active_report = None
        self.cancel_event = threading.Event()
        self.scan_started_at = time.monotonic()
        self.last_progress = None
        self.files_seen.set("0")
        self.files_hashed.set("0 / 0")
        self.elapsed.set("00:00")
        self.current_path.set("")
        self._set_status("Starting scan…", "walking")
        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self._set_scan_inputs_enabled(False)
        self._set_exports_enabled(False)
        self.progress_bar.configure(
            mode="indeterminate", style="Horizontal.TProgressbar"
        )
        self.progress_bar.start(12)
        self._progress_running = True

        cancel_event = self.cancel_event
        self.scan_thread = threading.Thread(
            target=self._scan_worker,
            args=(root, min_size, cancel_event),
            name="inkling-lab-scan",
            daemon=True,
        )
        self.scan_thread.start()
        self._tick_elapsed()

    def _scan_worker(
        self, root: Path, min_size: int, cancel_event: threading.Event
    ) -> None:
        try:
            scanned = scan_directory(
                root,
                min_size=min_size,
                on_progress=lambda progress: self.events.put(("progress", progress)),
                cancelled=cancel_event.is_set,
            )
            self.events.put(("result", build_report(scanned)))
        except Exception as exc:  # surface unexpected backend errors in the UI
            self.events.put(("error", exc))

    def _cancel_scan(self) -> None:
        if self.cancel_event is None or not self.scan_thread:
            return
        if self.scan_thread.is_alive():
            self.cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self._set_status(
                "Cancellation requested… finishing the current read.", "cancelled"
            )

    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "progress":
                    self._update_progress(payload)  # type: ignore[arg-type]
                elif kind == "result":
                    self._finish_scan(payload)  # type: ignore[arg-type]
                elif kind == "error":
                    self._finish_error(payload)  # type: ignore[arg-type]
        except queue.Empty:
            pass
        self.root.after(100, self._drain_events)

    def _update_progress(self, progress: ScanProgress) -> None:
        self.last_progress = progress
        self.files_seen.set(str(progress.files_seen))
        self.files_hashed.set(f"{progress.files_done} / {progress.files_total}")
        if progress.current_path is not None:
            self.current_path.set(str(progress.current_path))
        else:
            self.current_path.set("")

        if progress.phase in (ScanPhase.WALKING, ScanPhase.PLANNING):
            self._set_status(
                "Walking folders…"
                if progress.phase is ScanPhase.WALKING
                else "Planning hashes…",
                "walking",
            )
            self.progress_bar.configure(mode="indeterminate")
            if not self._progress_running:
                self.progress_bar.start(12)
                self._progress_running = True
        elif progress.phase is ScanPhase.HASHING:
            if self._progress_running:
                self.progress_bar.stop()
                self._progress_running = False
            self.progress_bar.configure(
                mode="determinate",
                maximum=max(progress.bytes_total, 1),
                style="Horizontal.TProgressbar",
            )
            self.progress_bar["value"] = progress.bytes_done
            self._set_status("Hashing duplicate-size candidates…", "hashing")
        elif progress.phase is ScanPhase.COMPLETE:
            self._set_status("Scan complete.", "complete")
        elif progress.phase is ScanPhase.CANCELLED:
            self._set_status(
                "Scan cancelled. Showing completed results.", "cancelled"
            )

    def _tick_elapsed(self) -> None:
        if self.scan_thread and self.scan_thread.is_alive() and self.scan_started_at:
            seconds = int(time.monotonic() - self.scan_started_at)
            self.elapsed.set(f"{seconds // 60:02d}:{seconds % 60:02d}")
            self.root.after(250, self._tick_elapsed)

    def _finish_scan(self, report: ScanReport) -> None:
        if self._progress_running:
            self.progress_bar.stop()
            self._progress_running = False
        else:
            self.progress_bar.stop()
        if self.scan_started_at is not None:
            seconds = int(time.monotonic() - self.scan_started_at)
            self.elapsed.set(f"{seconds // 60:02d}:{seconds % 60:02d}")
        self.active_report = report
        cancelled = bool(
            self.last_progress and self.last_progress.phase is ScanPhase.CANCELLED
        )
        if cancelled:
            self.progress_bar.configure(
                mode="determinate", style="Warning.Horizontal.TProgressbar"
            )
            if self.last_progress is not None:
                self.progress_bar.configure(
                    maximum=max(self.last_progress.bytes_total, 1)
                )
                self.progress_bar["value"] = self.last_progress.bytes_done
            self._set_status("Scan cancelled. Partial results are shown.", "cancelled")
        else:
            self.progress_bar.configure(
                mode="determinate",
                maximum=100,
                style="Horizontal.TProgressbar",
            )
            self.progress_bar["value"] = 100
            self._set_status(
                "Scan complete. Your files were not changed.", "complete"
            )
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self._set_scan_inputs_enabled(True)
        self._set_exports_enabled(True)
        self._populate_results(report)

    def _finish_error(self, error: Exception) -> None:
        self.progress_bar.stop()
        self._progress_running = False
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self._set_scan_inputs_enabled(True)
        self.progress_bar.configure(
            mode="determinate", style="Error.Horizontal.TProgressbar"
        )
        self.progress_bar["value"] = 0
        self._set_status("The scan could not be completed.", "error")
        messagebox.showerror("Scan error", str(error), parent=self.root)

    def _populate_results(self, report: ScanReport) -> None:
        duplicate_files = sum(group.count for group in report.duplicates)
        self.summary_values["files"].set(f"{len(report.entries):,}")
        self.summary_values["groups"].set(f"{len(report.duplicates):,}")
        self.summary_values["copies"].set(f"{duplicate_files:,}")
        self.summary_values["space"].set(format_bytes(report.recoverable_space))

        self.duplicate_tree.delete(*self.duplicate_tree.get_children())
        if not report.duplicates:
            self.duplicate_tree.insert(
                "",
                "end",
                values=("No duplicate groups found", "", "", ""),
                tags=("empty",),
            )
        else:
            for index, group in enumerate(report.duplicates, start=1):
                size = group.files[0].size if group.files else 0
                group_iid = self.duplicate_tree.insert(
                    "",
                    "end",
                    values=(
                        f"GROUP {index:02d}  ·  {group.count} copies",
                        f"{format_bytes(size or 0)} each  ·  "
                        f"{format_bytes(group.recoverable_space)} recoverable",
                        "",
                        _short_digest(group.sha256),
                    ),
                    tags=("group",),
                )
                self.duplicate_tooltip.full_values[
                    (group_iid, "hash")
                ] = group.sha256
                for entry in group.files:
                    row_tag = (
                        "copy_even"
                        if len(self.duplicate_tree.get_children()) % 2 == 0
                        else "copy_odd"
                    )
                    file_iid = self.duplicate_tree.insert(
                        "",
                        "end",
                        values=(
                            entry.path.name,
                            str(entry.path),
                            format_bytes(entry.size or 0),
                            _short_digest(entry.sha256 or ""),
                        ),
                        tags=(row_tag,),
                    )
                    self.duplicate_tooltip.full_values[
                        (file_iid, "path")
                    ] = str(entry.path)
                    if entry.sha256:
                        self.duplicate_tooltip.full_values[
                            (file_iid, "hash")
                        ] = entry.sha256

        self.issue_tree.delete(*self.issue_tree.get_children())
        statuses = (
            FileStatus.MISSING,
            FileStatus.CHANGED,
            FileStatus.UNREADABLE,
            FileStatus.SKIPPED,
        )
        issue_index = 0
        for status in statuses:
            for entry in sorted(
                (item for item in report.entries if item.status is status),
                key=lambda item: item.path.as_posix(),
            ):
                issue_iid = self.issue_tree.insert(
                    "",
                    "end",
                    values=(
                        status.value.title(),
                        entry.path.name,
                        str(entry.path),
                        "" if entry.size is None else format_bytes(entry.size),
                    ),
                    tags=(
                        status.value,
                        "row_even" if issue_index % 2 == 0 else "row_odd",
                    ),
                )
                self.issue_tooltip.full_values[
                    (issue_iid, "path")
                ] = str(entry.path)
                issue_index += 1
        if not self.issue_tree.get_children():
            self.issue_tree.insert(
                "",
                "end",
                values=("No issues", "", "", ""),
                tags=("empty",),
            )
            self.issue_tree.tag_configure("empty", foreground=_MUTED)

    def _clear_results(self) -> None:
        self.active_report = None
        for value in self.summary_values.values():
            value.set("—")
        if hasattr(self, "duplicate_tree"):
            self.duplicate_tree.delete(*self.duplicate_tree.get_children())
            self.issue_tree.delete(*self.issue_tree.get_children())
            self.duplicate_tooltip.full_values.clear()
            self.issue_tooltip.full_values.clear()
            self.duplicate_tree.insert(
                "",
                "end",
                values=("Ready to scan", "Choose a folder and start a scan.", "", ""),
                tags=("empty",),
            )
            self.issue_tree.insert(
                "",
                "end",
                values=("No scan yet", "", "Status details will appear here.", ""),
                tags=("empty",),
            )
        if hasattr(self, "export_buttons"):
            self._set_exports_enabled(False)

    def _set_scan_inputs_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.browse_button.configure(state=state)
        self.clear_button.configure(state=state)
        self.min_size_entry.configure(state=state)

    def _copy_result_value(
        self, tree: ttk.Treeview, tooltip: _TreeTooltip
    ) -> str:
        selected = tree.focus()
        if not selected:
            return "break"
        tags = tree.item(selected, "tags")
        if "group" in tags:
            value = tooltip.full_values.get(
                (selected, "hash"), tree.set(selected, "hash")
            )
            label = "Digest"
        else:
            value = tooltip.full_values.get(
                (selected, "path"), tree.set(selected, "path")
            )
            label = "Path"
        if value:
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self._set_status(f"{label} copied to clipboard.", "complete")
        return "break"

    def _set_exports_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled and self.active_report is not None else "disabled"
        for button in self.export_buttons:
            button.configure(state=state)

    def _export(self, kind: str) -> None:
        report = self.active_report
        root = self.scan_root
        if report is None or root is None:
            return
        options = {
            "json": ("JSON report", "*.json", "json"),
            "csv": ("CSV duplicate list", "*.csv", "csv"),
            "txt": ("Text report", "*.txt", "txt"),
        }
        title, pattern, extension = options[kind]
        destination = filedialog.asksaveasfilename(
            parent=self.root,
            title=f"Export {title}",
            defaultextension=extension,
            filetypes=[(title, pattern), ("All files", "*.*")],
        )
        if not destination:
            return
        if export_is_inside_scan_root(destination, root):
            self._set_status(
                "Choose an export location outside the scan folder.", "error"
            )
            messagebox.showerror(
                "Choose a different location",
                "Reports cannot be saved inside the selected scan folder. "
                "Choose a location outside it to keep the scan directory unchanged.",
                parent=self.root,
            )
            return
        try:
            if kind == "json":
                content = json.dumps(report_to_dict(report), indent=2, ensure_ascii=False)
            elif kind == "csv":
                content = report_to_csv(report)
            else:
                content = render_report(report, include_unique=True)
            Path(destination).write_text(content, encoding="utf-8", newline="")
        except OSError as exc:
            self._set_status("The report could not be exported.", "error")
            messagebox.showerror("Export failed", str(exc), parent=self.root)
            return
        self._set_status(f"Report exported to {destination}", "complete")

    def _show_settings(self) -> None:
        window = tk.Toplevel(self.root)
        window.title("Inkling-Lab settings")
        window.geometry("500x390")
        window.resizable(False, False)
        window.configure(background=_BACKGROUND)
        window.transient(self.root)
        window.grab_set()

        content = ttk.Frame(window, padding=24)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="Settings & safety", style="Title.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            content,
            text="Inkling-Lab preferences for this scan session.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(3, 18))

        safety = self._panel(content, padding=16)
        safety.pack(fill="x", pady=(0, 12))
        ttk.Label(safety, text="Read-only protection", style="Section.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            safety,
            text=(
                "Scanned files are opened only for reading. Inkling-Lab never "
                "deletes, moves, renames, or edits them. Report exports inside "
                "the selected scan folder are blocked."
            ),
            style="PanelMuted.TLabel",
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        options = self._panel(content, padding=16)
        options.pack(fill="x", pady=(0, 16))
        ttk.Label(options, text="Current scan option", style="Section.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            options,
            text=(
                "Minimum file size is set on the dashboard. The value is in bytes; "
                "0 includes empty files."
            ),
            style="PanelMuted.TLabel",
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        _RoundedButton(
            content,
            "Done",
            window.destroy,
            kind="accent",
            padx=15,
            pady=9,
            background=_BACKGROUND,
        ).pack(anchor="e")
        window.bind("<Escape>", lambda _event: window.destroy())
        window.bind("<Return>", lambda _event: window.destroy())

    def _close(self) -> None:
        if self.scan_thread and self.scan_thread.is_alive():
            should_close = messagebox.askyesno(
                "Scan in progress",
                "Request a safe cancellation and close the window?",
                parent=self.root,
            )
            if not should_close:
                return
            if self.cancel_event is not None:
                self.cancel_event.set()
        self.root.destroy()


def main() -> None:
    """Launch the Tkinter desktop application."""
    root = tk.Tk()
    InklingDesktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
