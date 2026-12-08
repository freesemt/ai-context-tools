"""The version is written twice (pyproject.toml and aic_tools/__init__.py); the release workflow tags the one of pyproject.toml."""

import re
from pathlib import Path

import aic_tools

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_and_package_versions_agree():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M).group(1)
    init = (ROOT / "aic_tools" / "__init__.py").read_text(encoding="utf-8")
    assert declared == re.search(r'^__version__\s*=\s*"([^"]+)"', init, re.M).group(1)
