# SPDX-License-Identifier: GPL-3.0-only
"""Settings used at once (22 Dec 2026, David: why does filling in a weight restart Oarlink?)."""

import asyncio
from dataclasses import fields

from test_web import PIN, run

from oarlink import settings as settings_mod
from oarlink.live_settings import LIVE, LiveSettings, ReporterSlot, changed
from oarlink.outputs.coach import CoachOutput
from oarlink.people import Shelf
from oarlink.uploads import Uploader


def coach_settings(**kw):
    s = settings_mod.Settings()
    for key, value in kw.items():
        setattr(s.coach, key, value)
    return s


def test_every_live_setting_exists():
    names = {
        f"{section.name}.{key.name}"
        for section in fields(settings_mod.Settings)
        for key in fields(getattr(settings_mod.Settings(), section.name))
    }
    assert names >= LIVE


def test_changed_names_the_settings():
    a = {"coach": {"ftp_w": 1, "weight_kg": 0.0}}
    assert changed(a, {"coach": {"ftp_w": 1, "weight_kg": 80.0}}) == {"coach.weight_kg"}
    assert changed(a, a) == set()


def test_the_page_says_what_waits_for_a_restart(tmp_path):
    async def scenario(client, origin):
        h = {"Origin": origin}
        assert (await client.post("/api/login", json={"pin": PIN}, headers=h)).status == 200

        async def post(body):
            r = await client.post("/api/settings", json=body, headers=h)
            assert r.status == 200
            return await r.json()

        r = await post({"coach": {"weight_kg": 80}, "uploads": {"strava": False}})
        assert r["needs_restart"] == [] and r["settings"]["coach"]["weight_kg"] == 80
        assert "pin_hash" not in r["settings"]["web"]
        r = await post({"outputs": {"name": "Other"}, "coach": {"ftp_w": 210}})
        assert r["needs_restart"] == ["outputs.name"]
        page = await (await client.get("/api/settings")).json()  # another page sees it too
        assert page["needs_restart"] == ["outputs.name"]
        assert (await post({"outputs": {"name": "Oarlink"}}))["needs_restart"] == []  # put back

    _, events, path = run(scenario, tmp_path)
    assert events["restarts"] == 0
    assert settings_mod.load(path).coach.weight_kg == 80


def test_a_change_that_cannot_be_used_at_once_waits_for_a_restart(tmp_path):
    def broken(_settings):
        raise RuntimeError("no")

    async def scenario(client, origin):
        h = {"Origin": origin}
        await client.post("/api/login", json={"pin": PIN}, headers=h)
        r = await (await client.post("/api/settings", json={"coach": {"weight_kg": 80}}, headers=h)).json()
        assert r["ok"] and r["needs_restart"] == ["coach.weight_kg"]

    run(scenario, tmp_path, apply_live=broken)


def test_the_coach_takes_new_numbers():
    coach = CoachOutput(ftp_w=200, seat_sensor="off")
    use = LiveSettings(coach)
    use(coach_settings(ftp_w=220, weight_kg=80.0, max_hr=180, sensitivity="high", technique_level="moderate"))
    n = coach.numbers()
    assert (n["ftp_w"], n["ftp_from"], n["ftp_next_w"]) == (220, "settings", None)
    assert n["hr_zones_from"] == "max heart rate" and n["hr_zone_tops"][-1] == 180
    assert coach.coach.weight_kg == 80 and coach.coach.settings.sensitivity == "high"
    assert coach.coach.settings.technique_level == "moderate"
    use(coach_settings(hr_zones="120,140,160"))
    n = coach.numbers()
    assert n["ftp_w"] is None and n["hr_zone_tops"] == [120, 140, 160] and n["max_hr"] is None


def test_a_new_ftp_waits_for_the_next_session():
    """Mid-row the zones, and what counts as an effort, don't move under the rower."""
    coach = CoachOutput(ftp_w=200, seat_sensor="off")
    use = LiveSettings(coach)
    coach.coach.strokes_total = 5
    use(coach_settings(ftp_w=220))
    assert coach.numbers()["ftp_w"] == 200 and coach.numbers()["ftp_next_w"] == 220
    coach.new_session()
    assert coach.numbers()["ftp_w"] == 220 and coach.numbers()["ftp_next_w"] is None
    coach.coach.strokes_total = 5
    use(coach_settings(ftp_w=0))  # emptied: none from the next session, unless intervals.icu has one
    coach.new_session()
    assert coach.numbers()["ftp_w"] is None


def test_an_emptied_number_comes_from_intervals_icu_again():
    coach = CoachOutput(ftp_w=200, seat_sensor="off")
    coach.apply_intervals({"ftp": 190, "w_prime": 12000, "max_hr": 175, "hr_zones": None})
    use = LiveSettings(coach)
    assert coach.numbers()["ftp_w"] == 200
    use(coach_settings(ftp_w=0))
    n = coach.numbers()
    assert (n["ftp_w"], n["ftp_from"]) == (190, "intervals.icu")
    assert n["w_prime_j"] == 12000 and n["max_hr"] == 175
    use(coach_settings(ftp_w=205))
    assert (coach.numbers()["ftp_w"], coach.numbers()["ftp_from"]) == (205, "settings")


class Goes:
    title = "Somewhere"

    def __init__(self, key, linked=True):
        self.key, self.linked = key, linked

    def configured(self):
        return self.linked


def test_uploads_turned_on_and_off(tmp_path):
    async def go():
        uploader = Uploader(tmp_path, [Goes("a", linked=False)])
        assert not uploader.sends()  # then Claude's report is written without waiting for an upload
        reports = ReporterSlot(lambda s: None)
        shelf = Shelf(tmp_path, uploader, reports, lambda s: [Goes("b")] if s.uploads.strava else [])
        LiveSettings(shelf=lambda: shelf)(settings_mod.Settings())
        assert uploader.sends() and [d.key for d in uploader.destinations] == ["b"]
        assert uploader._wake.is_set()  # what waits is sent now, not at the next round

    asyncio.run(go())


def test_one_reporter_is_kept_and_given_new_values():
    """Two reporters beside each other could write a session's report twice, and each costs money."""

    class Reporter:
        def __init__(self, model):
            self.model = model

        def adopt(self, other):
            self.model = other.model

        async def ensure(self, session_id):
            return {"by": self.model}

    slot = ReporterSlot(lambda s: Reporter(s.claude.model) if s.claude.enabled else None)
    s = settings_mod.Settings()
    slot.use(s)
    assert slot.current is None and asyncio.run(slot.ensure("x")) is None
    s.claude.enabled = True
    slot.use(s)
    first = slot.current
    s.claude.enabled = False
    slot.use(s)
    assert slot.current is None
    s.claude.enabled, s.claude.model = True, "other"
    slot.use(s)
    assert slot.current is first and asyncio.run(slot.ensure("x")) == {"by": "other"}
