# SPDX-License-Identifier: GPL-3.0-only
"""deploy/requirements.lock from deploy/constraints.txt: the same versions, with the SHA-256 of each file PyPI
has for them. The Pi installs only files that fit (28 Dec 2026), so a package replaced on the way, or on a
mirror, is refused.

    python .github/scripts/lock.py            write it anew, after constraints.txt changed
    python .github/scripts/lock.py --check    is it what PyPI says? (CI, every week)
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
HEAD = """\
# Made by .github/scripts/lock.py from constraints.txt; don't change it by hand.
# With these hashes pip refuses any file that isn't the one PyPI had when this was made.
"""


def files(pin: tuple[str, str]) -> str:
    name, version = pin
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as r:
        found = sorted(f["digests"]["sha256"] for f in json.load(r)["urls"] if not f["yanked"])
    if not found:
        raise SystemExit(f"{name} {version}: no files on PyPI")
    return " \\\n".join([f"{name}=={version}", *(f"    --hash=sha256:{h}" for h in found)])


def main() -> int:
    text = (DEPLOY / "constraints.txt").read_text(encoding="utf-8")
    pins = re.findall(r"^([\w.-]+)==([\w.]+)$", text, re.M)
    with ThreadPoolExecutor(8) as pool:
        lock = HEAD + "\n".join(pool.map(files, pins)) + "\n"
    path = DEPLOY / "requirements.lock"
    if "--check" in sys.argv:
        # A maker may add a file (a wheel for a new Python) later; one we have may never go or change
        had = set(re.findall(r"sha256:(\w+)", path.read_text(encoding="utf-8")))
        gone = had - set(re.findall(r"sha256:(\w+)", lock))
        print(f"{len(pins)} packages, {len(had)} files" + (f"; NOT on PyPI any more: {gone}" if gone else ""))
        return 1 if gone else 0
    path.write_text(lock, encoding="utf-8", newline="\n")
    print(f"{len(pins)} packages in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
