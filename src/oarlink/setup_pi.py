# SPDX-License-Identifier: GPL-3.0-only
"""oarlink-setup: install Oarlink on a Raspberry Pi from PyPI, without a git checkout.

    python3 -m venv ~/oarlink-setup && ~/oarlink-setup/bin/pip install oarlink
    sudo ~/oarlink-setup/bin/oarlink-setup --enable

It runs deploy/install.sh as shipped in this package (the same script as in the repository),
telling it to install this very version of Oarlink from PyPI into /opt/oarlink. The options are
install.sh's: --enable, --uninstall, --purge. ~/oarlink-setup is only the installer; Oarlink runs
from /opt/oarlink, and later updates come through Settings.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import __version__

OPTIONS = ("--enable", "--uninstall", "--purge")


def deploy_dir() -> Path:
    """The install script and its service files: in the installed package, or the checkout's."""
    shipped = Path(__file__).parent / "deploy"
    return shipped if shipped.is_dir() else Path(__file__).resolve().parents[2] / "deploy"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(a in ("-h", "--help") for a in args):
        print(__doc__)
        return 0
    unknown = [a for a in args if a not in OPTIONS]
    if unknown:
        print(f"oarlink-setup: unknown option {unknown[0]}; options: {', '.join(OPTIONS)}", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("oarlink-setup: this installs Oarlink on a Raspberry Pi (Linux)", file=sys.stderr)
        return 1
    if os.geteuid() != 0:
        print("oarlink-setup: run it with sudo", file=sys.stderr)
        return 1
    script = deploy_dir() / "install.sh"
    if not script.is_file():
        print(f"oarlink-setup: {script} is missing from this package", file=sys.stderr)
        return 1
    env = {**os.environ, "OARLINK_VERSION": __version__}
    return subprocess.call(["sh", str(script), *args], env=env)


if __name__ == "__main__":
    sys.exit(main())
