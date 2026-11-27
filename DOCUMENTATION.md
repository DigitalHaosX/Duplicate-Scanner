# Inkling-Lab Documentation

Inkling-Lab is a **read-only duplicate file scanner**. It walks a directory tree,
hashes regular files, groups files that are byte-for-byte identical, and reports
how much space could be reclaimed by keeping one copy of each duplicate set.

It never modifies, moves, renames, or deletes anything. There is no cleanup mode.

---

## At a glance

- Recursive directory scanning with a minimum file-size filter.
- Size-first hashing: only files whose size occurs more than once are read.
- Streaming SHA-256 hashing in 1 MiB chunks (files are never loaded whole).
- Duplicate detection by exact size **and** matching SHA-256 digest.
- Safety-first symlink and junction handling (nothing link-like is followed).
- Files that disappear, change, or cannot be read are reported, not fatal.
- Progress callbacks and cooperative cancellation in the library API.
- Deterministic text report plus a JSON-friendly report serializer.
- Library API, command-line interface, and a Tkinter desktop interface.

---

## Requirements

- Python **3.12 or newer**
- Windows, Linux, or macOS
- `pytest` only if you want to run the test suite

No third-party runtime dependencies.

---

## Installation

From the repository root:

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

**macOS / Linux**

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

This installs the package in editable mode, along with `pytest`, and registers
the `inkling-lab` and `inkling-lab-gui` commands inside the virtual environment.

If you change `[project.scripts]` in `pyproject.toml`, reinstall so the
console script is regenerated:

```powershell
python -m pip install -e . --no-deps
```

---

## Starting the app

Activate the virtual environment first, then pick one of these entry points.

### 1. Console command

```powershell
inkling-lab .
inkling-lab D:\Photos
inkling-lab D:\Photos --min-size 1048576
```

### 2. Python module

```powershell
python -m inkling_lab D:\Photos
```

### 3. Library API

```python
from inkling_lab import build_report, render_report, scan_directory

report = build_report(scan_directory(r"D:\Photos", min_size=1024))
print(render_report(report), end="")
```

### 4. Desktop app

The desktop interface uses Python's built-in Tkinter library; it does not add a
third-party runtime dependency. Launch it from the repository root:

```powershell
python -m inkling_lab.gui
```

Or, after installing/reinstalling the project, use the console script:

```powershell
inkling-lab-gui
```

The GUI calls the existing scanner on a background thread, displays live scan
progress and duplicate results, and supports cooperative cancellation. JSON,
CSV, and text exports are saved to a location you choose. To keep the scanned
folder unchanged, the GUI refuses to save an export inside that folder.

---

## Command-line reference

```text
usage: inkling-lab [-h] [--min-size BYTES] [--list-unique] [--version] directory

positional arguments:
  directory         Directory to scan recursively.

options:
  -h, --help        show this help message and exit
  --min-size BYTES  Ignore files smaller than BYTES (default: 0).
  --list-unique     Also list files whose size is unique and were therefore
                    not hashed.
  --version         show program's version number and exit
```

### Examples

Scan the current directory:

```powershell
inkling-lab .
```

Only consider files of at least 1 MiB (1,048,576 bytes):

```powershell
inkling-lab D:\Archive --min-size 1048576
```

`--min-size` accepts plain bytes only. There are no `1M` / `10GB` suffixes.
A file whose size is exactly `BYTES` is included; the filter excludes files
**smaller than** the value. The default of `0` includes empty files.

By default, files whose size occurs only once are counted in the summary but
not listed; they cannot be duplicates and are never read. Add
`--list-unique` to include them in the "Files not checked for duplicates"
section:

```powershell
inkling-lab D:\Archive --list-unique
```

The directory must exist, must be a directory, and must not itself be a symlink
or junction. The CLI refuses these cases rather than silently scanning nothing.

### Exit codes

| Code | Meaning |
| ---- | ------- |
| `0`  | Scan completed. Duplicates may or may not have been found. |
| `1`  | Unusable scan root (missing, not a directory, or a link). |
| `2`  | Invalid arguments (argparse usage error, e.g. negative `--min-size`). |

A successful scan exits `0` even when duplicates exist, so the command composes
cleanly in scripts.

---

## Example output

```text
Inkling-Lab scan report
=======================

Scanned files: 4
Status: ok=2, unique=2, missing=0, changed=0, unreadable=0, skipped=0
Duplicate groups: 1
Recoverable space: 1.5 KiB

Duplicates
----------
1. 2 files, 1.5 KiB each, 1.5 KiB recoverable
   sha256: 4685348c9decbdf928fb1f37fe3e57c84f812ad5b2ba0e9032bed4337a86a503
   D:\Photos\backup.jpg
   D:\Photos\camera\img001.jpg
```

If nothing matches:

```text
No duplicates found.
```

Files that could not take part in the comparison are listed separately:

```text
Files not checked for duplicates
--------------------------------
missing    D:\Photos\gone.jpg
changed    D:\Photos\editing.jpg
unreadable D:\Photos\locked.db
skipped    D:\Photos\shortcut.jpg
```

---

## How it works

1. **Walk and stat** — the root is traversed iteratively with `os.scandir`.
   Children are processed in sorted order for stable results. Each regular file
   is statted and the `min_size` filter is applied; nothing is read yet.
2. **Bucket by size** — files are grouped by their size. A size that occurs
   exactly once cannot be a duplicate, so those files are recorded as `unique`
   and never opened.
3. **Hash candidates** — only files in size buckets with two or more entries are
   passed to `inspect_file`, which stats the file, streams SHA-256 in 1 MiB
   chunks, and stats it again. Progress callbacks fire while walking, while
   hashing each chunk, and on completion or cancellation.
4. **Group by digest** — within each size bucket, files are grouped by their
   recorded SHA-256. Groups with fewer than two files are dropped.
5. **Report** — groups, counts, digests, paths, and total recoverable space are
   rendered as text. No file is read or rehashed during grouping or reporting.

A scan can be cancelled cooperatively through the library API. Cancellation is
checked between files and between hash chunks; the scan then returns a partial
report containing only entries it finished processing. Cancelling during the
walk returns an empty report. Hashing always checks that a file did not change
while it was read, so interrupted or changing files never enter a duplicate
group.

**Recoverable space** is theoretical:

```text
recoverable = file size × (number of copies − 1)
```

For example, three identical 500-byte files yield `500 × 2 = 1000` bytes.
Empty duplicate files are grouped but report `0 B` recoverable.

---

## File statuses

| Status       | Meaning                                                              | Grouped? |
| ------------ | -------------------------------------------------------------------- | -------- |
| `ok`         | Read and hashed; size and mtime were unchanged during hashing.       | Yes      |
| `unique`     | Size occurred exactly once, so the file was not opened.              | No       |
| `missing`    | Vanished before or during hashing, or before the final stat.         | No       |
| `changed`    | Size or modification time changed while it was being hashed.         | No       |
| `unreadable` | Stat or read failed (permissions, sharing violations). | No |
| `skipped`    | Deliberately not read, e.g. a symlink to a file.                     | No       |

A `changed` entry keeps an informational digest of the bytes read before the
change was noticed. That digest must not be treated as authoritative, which is
why such entries are excluded from duplicate detection.

A `unique` entry keeps the size and modification time observed during the walk,
but no digest. Because its size is unique, no other file in the scan can be
byte-for-byte identical. `unreadable` therefore only appears for files that were
actually candidates for hashing.

---

## Safety and symlink policy

- **Read-only:** files are opened with mode `rb` only. The tool creates no files,
  writes nothing, and never deletes, moves, or renames anything.
- **Minimal reads:** only files whose size occurs more than once are opened for
  hashing. Files with a unique size are reported without being read at all.
- **No link following:** symlinked directories and Windows junctions/mount points
  are never traversed. This prevents traversal loops and keeps the scan inside
  the supplied tree.
- **Symlinked files** are reported as `skipped` without hashing their targets.
  Only link metadata is consulted to tell file links from directory links.
  Broken links are reported the same way.
- **Loop protection:** visited directories are tracked by `(device, inode)` when
  the filesystem provides inode numbers, as a second line of defence.
- **Links as roots:** the CLI rejects a symlinked or junction root. The library
  function `scan_directory` returns an empty report for such a root, because its
  policy is to never follow links.
- **Filesystem errors** in subdirectories and files never abort the scan. An
  unreadable directory is skipped; problems with files become statuses.
- **Special files** such as sockets, FIFOs, and devices are ignored.

---

## Library API

Everything the CLI does is available as plain functions.

```python
import threading
from pathlib import Path

from inkling_lab import (
    ScanPhase,
    build_report,
    find_duplicates,
    format_size,
    render_report,
    report_to_dict,
    scan_directory,
)

# 1. Scan: returns a ScanReport with duplicates=().
report = scan_directory(Path("data"), min_size=4096)

# 2. Group: either attach groups with build_report ...
report = build_report(report)

# ... or call the grouping stage directly.
groups = find_duplicates(report)

# 3. Inspect results.
for group in groups:
    print(group.sha256, group.count, format_size(group.recoverable_space))
    for entry in group.files:
        print("  ", entry.path)

# 4. Render the full report as text.
text = render_report(report)
print(text, end="")

# 5. Serialize to plain JSON-ready data for a UI, export, or history.
data = report_to_dict(report)
print(data["summary"]["recoverable_space"])

# Useful report views:
print(len(report.ok_entries))        # hashed successfully
print(len(report.unique_entries))    # unique size, never read
print(len(report.missing_entries))
print(len(report.changed_entries))
print(len(report.unreadable_entries))
print(len(report.skipped_entries))
print(report.recoverable_space)

# 6. Progress and cooperative cancellation (both optional).
def on_progress(event):
    if event.phase is ScanPhase.HASHING:
        print(event.files_done, "/", event.files_total, event.current_path)

stop = threading.Event()
report = scan_directory(
    "data",
    on_progress=on_progress,
    cancelled=stop.is_set,   # call stop.set() from another thread to cancel
)
```

`on_progress` may be called once per discovered file and once per hash chunk.
Callers that forward events over a network should throttle them. A cancelled
scan returns a partial report: entries processed before cancellation are kept,
unprocessed ones are omitted, and cancelling during the walk returns an empty
report.

### Module map

| Module | Responsibility |
| ------ | -------------- |
| `inkling_lab.models` | Frozen dataclasses: `FileEntry`, `DuplicateGroup`, `ScanReport`, `ScanProgress`; `FileStatus` and `ScanPhase` enums. |
| `inkling_lab.errors` | `ScanCancelled`; internal cooperative-cancellation signal. |
| `inkling_lab.hashing` | `hash_file` and `inspect_file`; streaming SHA-256 with per-chunk callbacks and cancellation. |
| `inkling_lab.scanner` | `scan_directory`; two-phase walk-and-stat then size-first hashing, symlink/junction policy, `min_size` filter, progress and cancellation. |
| `inkling_lab.duplicates` | `find_duplicates`; size-first, hash-confirmed grouping with no I/O. |
| `inkling_lab.reporting` | `build_report`, `render_report`, `format_size`; pure text rendering. |
| `inkling_lab.serialize` | `report_to_dict` and helpers; JSON-ready dicts with summary, entries, groups, issues, and unique files. |
| `inkling_lab.cli` | Argument parsing, root validation, exit codes. |
| `inkling_lab.__main__` | `python -m inkling_lab` entry point. |
| `inkling_lab.gui` | Tkinter desktop window; calls the existing scanner and reporting APIs. |

Grouping and reporting are pure functions over already-collected entries, so
they are cheap and easy to test. The CLI is only orchestration.

---

## Project layout

```text
Inkling-Lab/
├── pyproject.toml
├── README.md
├── DOCUMENTATION.md
├── src/
│   └── inkling_lab/
│       ├── __init__.py
│       ├── __main__.py
│       ├── cli.py
│       ├── duplicates.py
│       ├── errors.py
│       ├── gui/
│       │   ├── __init__.py
│       │   ├── __main__.py
│       │   └── app.py
│       ├── hashing.py
│       ├── models.py
│       ├── reporting.py
│       ├── scanner.py
│       └── serialize.py
└── tests/
    ├── test_cli.py
    ├── test_duplicates.py
    ├── test_gui.py
    ├── test_hashing.py
    ├── test_reporting.py
    ├── test_scaffold.py
    ├── test_scanner.py
    └── test_serialize.py
```

---

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

A handful of tests create real symlinks. On Windows this requires the
`SeCreateSymbolicLinkPrivilege` (running as administrator or enabling Developer
Mode). Without it those tests are skipped, not failed; junction-based and fake
`DirEntry` tests still exercise the same link-handling code. The rest of the
suite is unaffected.

---

## Limitations

- Only files whose size occurs more than once are hashed, once per scan; there
  is no cache and no cross-run reuse. Unique-size files are never read.
- Size buckets come from the stat performed during the walk. A file that changes
  size after that stat can be skipped as unique, or hashed unnecessarily; if it
  is hashed, the normal before/after stat check still applies.
- Scanning is single-threaded.
- Duplicate detection compares only recorded size and digest; it does not do a
  byte-by-byte confirmation pass.
- Hard links appear as separate paths. If two paths point at the same inode,
  they can be reported as duplicates even though reclaiming space depends on
  removing both links.
- The CLI outputs human-readable text only. `report_to_dict` exposes JSON-ready
  data to library users; there is no CSV or machine format from the CLI yet.
- No exclusion patterns, ignore lists, or path globs.
- `--min-size` takes raw bytes; no unit suffixes.
- The tool reports; it never offers or performs deletion.
- Files still being written while the scan runs will usually surface as
  `changed` and are excluded from grouping.
- Cancellation is cooperative and checked between files and hash chunks, so a
  stalled filesystem read can delay it until the current chunk returns.

---

## Troubleshooting

**`inkling-lab` is not recognized**

The console script lives in the virtual environment. Activate it first, or call
the module:

```powershell
.\.venv\Scripts\Activate.ps1
inkling-lab .
# or
.\.venv\Scripts\python.exe -m inkling_lab .
```

If the command disappeared after editing `pyproject.toml`, reinstall:

```powershell
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

**Symlink tests are skipped with `WinError 1314`**

Expected on unprivileged Windows accounts. Enable Developer Mode or run the
tests from an elevated shell to execute them.

**The scan reports `directory not found` for a path that exists**

Check whether the path is a symlink or junction. The CLI refuses to scan those
roots on purpose.

**Duplicate files report `0 B` recoverable**

They are empty. Empty files are valid duplicates, but keeping one copy saves
nothing.

**A file is counted but not listed in the report**

It is probably `unique`: its size occurs only once, so it was not hashed and is
hidden from the "Files not checked for duplicates" list by default. Re-run with
`--list-unique` to see those paths, or inspect `report.unique_entries` through
the library.

**Some files are missing from the report**

They were smaller than `--min-size`, are not regular files, or are behind an
unreadable directory. Unreadable individual files appear with the `unreadable`
status.

---

## Design decisions

These were agreed at the start of the project and remain in force:

1. Recoverable space = file size × (duplicate count − 1).
2. Symlinks are never followed. Symlinked directories are skipped; symlinked
   files are reported without hashing their targets.
3. The project uses a local `.venv/`; no global package changes.
4. The repository is initialized in this directory.
5. Strictly read-only: inspect, hash, group, and report only.
6. Size-first hashing: only files whose size occurs more than once are read;
   unique-size files are reported as `unique` and never hashed.
7. Progress reporting and cancellation are optional library features; the CLI
   runs a full scan without them.
