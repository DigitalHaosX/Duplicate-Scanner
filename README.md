# Inkling-Lab

A read-only duplicate file scanner.

## Scope

Finds duplicate files on disk and reports recoverable space. Never modifies,
moves, deletes, or follows anything. Strictly read-only.

## Documentation

See [DOCUMENTATION.md](DOCUMENTATION.md) for installation, CLI usage, exit
codes, the desktop UI, library API, symlink policy, and troubleshooting.

## Desktop app

With the virtual environment active, launch the graphical interface with:

```powershell
python -m inkling_lab.gui
```

The desktop app reuses the Python scanner and runs scans in the background so
the window stays responsive. It never changes scanned files.

## Decisions (approved)

1. **Recoverable space** = file size x (duplicate count - 1).
2. **Symlink policy**: never follow symlinks. Skip symlinked directories and
   report symlinked files without hashing their targets.
3. Python virtual environment at `.venv/`; pytest installed inside it. No global
   package modifications.
4. Git repository initialized in this directory.
5. **Size-first hashing**: only files whose size occurs more than once are
   hashed. Unique-size files are reported as `unique` and never read.
6. **Interface groundwork**: scans support progress callbacks and cooperative
   cancellation, and reports serialize to JSON-ready dictionaries.

## Layout

```
src/inkling_lab/   package source
tests/             test suite
```

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
```

## Test

```powershell
pytest
```
