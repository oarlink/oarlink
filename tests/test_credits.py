# SPDX-License-Identifier: GPL-3.0-only
"""Every project Oarlink takes something from is thanked in the README and followed every week."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Libraries, which a package manager follows, and manufacturers' SDKs, used as documentation
NOT_FOLLOWED = {
    "tigge/openant",
    "heuer/segno",
    "anthropics/anthropic-sdk-python",
    "garmin/fit-python-sdk",
    "mbientlab/metawear-sdk-cpp",
    "witmotion/witbluetooth_bwt901ble5_0",
}


def projects(text: str) -> set[str]:
    return {name.lower() for name in re.findall(r"\(https://github\.com/([\w.-]+/[\w.-]+)\)", text)}


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_every_source_is_credited_and_followed():
    sources = projects(read("NOTICE.md")) - NOT_FOLLOWED
    assert len(sources) > 10
    assert sources - projects(read("README.md").split("## Credits")[1]) == set()
    assert sources - projects(read("UPSTREAM.md")) == set()


def test_every_test_recording_says_where_it_comes_from():
    notice = read("NOTICE.md")
    files = [p.name for p in (ROOT / "tests" / "data").iterdir() if p.is_file()]
    assert [name for name in files if name not in notice] == []
