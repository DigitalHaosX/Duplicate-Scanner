"""Scaffold smoke test: package imports and exposes a version."""

import inkling_lab


def test_package_imports():
    assert inkling_lab.__version__


def test_version_matches_pyproject():
    assert inkling_lab.__version__ == "0.1.0"
