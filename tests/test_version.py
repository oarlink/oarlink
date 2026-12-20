# SPDX-License-Identifier: GPL-3.0-only
"""The version in pyproject.toml (what PyPI gets) and the one Oarlink reports are the same."""

import tomllib
from pathlib import Path

import oarlink


def test_the_package_and_pyproject_agree_on_the_version():
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8"))
    assert oarlink.__version__ == pyproject["project"]["version"]
