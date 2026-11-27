# Inkling-Lab

A read-only duplicate file scanner.

## Scope

Finds duplicate files on disk and reports recoverable space. Never modifies,
moves, deletes, or follows anything. Strictly read-only.

## Decisions (approved)

1. **Recoverable space** = file size x (duplicate count - 1).
2. **Symlink policy**: never follow symlinks. Skip symlinked directories and
   report symlinked files without hashing their targets.
3. Python virtual environment at `.venv/`; pytest installed inside it. No global
   package modifications.
4. Git repository initialized in this directory.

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
