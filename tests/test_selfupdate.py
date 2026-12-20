# SPDX-License-Identifier: GPL-3.0-only
"""Settings' Updates (selfupdate.py): looking on PyPI, checking and handing over a wheel."""

import asyncio
import contextlib
import hashlib
import json

from oarlink import selfupdate
from oarlink.selfupdate import Updater, parse_version, releases

WHEEL = b"PK\x03\x04 a wheel"


def pypi(*versions, wheel=WHEEL, yanked=(), sha=None):
    def files(v):
        return [
            {
                "filename": f"oarlink-{v}-py3-none-any.whl",
                "packagetype": "bdist_wheel",
                "url": f"https://files.pythonhosted.org/packages/xx/oarlink-{v}-py3-none-any.whl",
                "digests": {"sha256": sha or hashlib.sha256(wheel).hexdigest()},
                "yanked": v in yanked,
            },
            {
                "filename": f"oarlink-{v}.tar.gz",
                "packagetype": "sdist",
                "url": "https://files.pythonhosted.org/x",
            },
        ]

    return {"releases": {v: files(v) for v in versions}}


def updater(tmp_path, index, current="0.1.1", notes="Faster."):
    asked = []

    async def fetch_json(url):
        asked.append(url)
        if isinstance(index, Exception):
            raise index
        return index if "pypi.org" in url else {"body": notes}

    async def fetch_bytes(url, limit):
        asked.append(url)
        return WHEEL

    u = Updater(tmp_path, current, fetch_json, fetch_bytes, clock=lambda: 1000.0)
    return u, asked


def test_versions():
    assert parse_version("0.10.2") == (0, 10, 2)
    assert parse_version("0.2.0rc1") is None and parse_version("") is None
    assert parse_version("1.0.dev3") is None


def test_only_final_unyanked_releases_with_a_wheel_on_pypis_file_host():
    index = pypi("0.1.0", "0.2.0", "0.3.0", yanked=("0.3.0",))
    index["releases"]["0.4.0b1"] = index["releases"]["0.2.0"]
    index["releases"]["0.5.0"] = [dict(index["releases"]["0.2.0"][0], url="https://evil.example/x.whl")]
    assert sorted(releases(index)) == ["0.1.0", "0.2.0"]


def test_a_newer_version_is_shown_with_its_notes(tmp_path):
    u, _ = updater(tmp_path, pypi("0.1.0", "0.2.0", "0.10.0"))
    asyncio.run(u.check())
    st = u.status()
    assert st["latest"] == "0.10.0" and st["newer"] and st["notes"] == "Faster."
    assert st["notes_url"].endswith("/releases/tag/v0.10.0") and st["error"] is None


def test_up_to_date(tmp_path):
    u, asked = updater(tmp_path, pypi("0.1.0"))
    asyncio.run(u.check())
    assert not u.status()["newer"] and len(asked) == 1  # no notes looked up


def test_pypi_out_of_reach_is_said_not_raised(tmp_path):
    u, _ = updater(tmp_path, OSError("offline"))
    asyncio.run(u.check())
    assert u.status()["error"] == "could not reach PyPI (OSError)" and u.status()["latest"] is None


def test_install_hands_a_checked_wheel_to_the_helper(tmp_path):
    u, _ = updater(tmp_path, pypi("0.1.1", "0.2.0"))
    assert asyncio.run(u.install("0.2.0")) is None
    d = tmp_path / "update"
    assert (d / "oarlink-0.2.0-py3-none-any.whl").read_bytes() == WHEEL
    assert (d / "request").read_text() == "0.2.0\n"
    assert json.loads((d / "installed.json").read_text()) == {"previous": "0.1.1", "to": "0.2.0"}
    assert u.status()["pending"]
    assert asyncio.run(u.install("0.2.0")) == "an update is already under way"


def test_a_wheel_that_does_not_match_pypis_checksum_is_not_handed_over(tmp_path):
    u, _ = updater(tmp_path, pypi("0.1.0", "0.2.0", sha="0" * 64))
    assert "checksum" in asyncio.run(u.install("0.2.0"))
    assert not (tmp_path / "update" / "request").exists()


def test_only_versions_on_pypi(tmp_path):
    u, _ = updater(tmp_path, pypi("0.1.1", "0.2.0"))
    assert "not on PyPI" in asyncio.run(u.install("9.9.9"))
    assert "already running" in asyncio.run(u.install("0.1.1"))


def test_after_the_update_the_result_and_the_way_back(tmp_path):
    first, _ = updater(tmp_path, pypi("0.1.1", "0.2.0"))
    asyncio.run(first.install("0.2.0"))
    d = tmp_path / "update"
    (d / "request").unlink()  # what oarlink-update does
    (d / "result.json").write_text('{"ok": true, "version": "0.2.0", "message": "installed", "time": 5}')
    after, _ = updater(tmp_path, pypi("0.1.1", "0.2.0"), current="0.2.0")
    asyncio.run(after.check())
    st = after.status()
    assert st["result"]["ok"] and st["back"] == "0.1.1" and not st["newer"] and not st["pending"]


def test_the_check_runs_once_a_day(monkeypatch, tmp_path):
    u, asked = updater(tmp_path, pypi("0.1.0"))
    sleeps = []

    async def sleep(s):
        sleeps.append(s)
        if len(sleeps) > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(selfupdate.asyncio, "sleep", sleep)
    with contextlib.suppress(asyncio.CancelledError):
        asyncio.run(u.run())
    assert sleeps == [selfupdate.FIRST_CHECK_S, selfupdate.CHECK_EVERY_S, selfupdate.CHECK_EVERY_S]
    assert len(asked) == 2


def test_release_notes_as_plain_text():
    md = (
        "Faster.\r\n\nSee the [README](https://x/readme), `deploy/install.sh`.\n\n"
        "\U0001f916 Generated with [Claude Code](https://c)\n"
    )
    assert selfupdate.plain_notes(md) == "Faster.\n\nSee the README, deploy/install.sh."
    assert selfupdate.plain_notes("x" * 4000).endswith(" …")


def test_no_way_back_to_a_version_without_updates(tmp_path):
    """20 Dec 2026: Back to 0.1.0 worked, and left Settings without its Updates."""
    u, _ = updater(tmp_path, pypi("0.1.0", "0.1.1", "0.2.0"), current="0.2.0")
    asyncio.run(u.check())
    assert "no way back" in asyncio.run(u.install("0.1.0"))
    (tmp_path / "update").mkdir()
    (tmp_path / "update" / "installed.json").write_text('{"previous": "0.1.0", "to": "0.2.0"}')
    assert u.status()["back"] is None
