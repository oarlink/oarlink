"""More than one person on a rower (people.py): whose sessions, numbers and links, and who is asked."""

import asyncio
import json

import pytest
from test_login import make, visit
from test_session_control import rowing
from weblogin import log_in

from oarlink import people as people_mod
from oarlink import recording
from oarlink import settings as settings_mod
from oarlink.people import FIRST, GUEST, People, PeopleError, Shelf, Shelves


@pytest.fixture
def home(tmp_path):
    (tmp_path / "state" / "sessions").mkdir(parents=True)
    return tmp_path


def of(home, **kw):
    return People(home / "state" / "sessions", home / "etc", **kw)


def test_alone_nothing_is_asked_or_moved(home):
    p = of(home)
    assert p.ids() == [FIRST] and not p.several() and not p.ask(False) and not p.known(GUEST)
    assert p.folder() == home / "state" / "sessions" and p.secrets() == home / "etc"
    assert not (home / "state" / "people.json").exists()


def test_a_second_person_has_all_of_their_own(home):
    p = of(home)
    with pytest.raises(PeopleError):  # the first one has no name yet
        p.add("Bo")
    bo = p.add("Bo", own="Ann")
    assert [x["name"] for x in p.listed()] == ["Ann", "Bo", ""] and p.ids() == [FIRST, bo, GUEST]
    assert p.folder(bo) != p.folder(FIRST) and p.secrets(bo) != p.secrets(FIRST)
    for wrong in ("bo", "", "x" * 21, "a\nb\x07"):
        with pytest.raises(PeopleError):
            p.add(wrong)
    s = settings_mod.Settings()
    s.coach.ftp_w, s.coach.weight_kg, s.uploads.strava = 210, 80.0, True
    his = p.switch(bo, s)
    assert (his.people.current, his.coach.ftp_w, his.coach.weight_kg, his.uploads.strava) == (
        bo,
        0,
        0.0,
        False,
    )
    his.coach.ftp_w = 150
    p.current = bo
    guest = p.switch(GUEST, his)
    assert guest.coach.ftp_w == 0 and not guest.uploads.intervals
    guest.coach.ftp_w = 300
    p.current = GUEST
    again = p.switch(FIRST, guest)
    assert again.coach.ftp_w == 210 and again.uploads.strava and again.people.current == FIRST
    assert of(home).switch(bo, again).coach.ftp_w == 150  # kept over a restart
    assert p.switch(GUEST, again).coach.ftp_w == 0  # a guest always starts with nothing
    assert p.settings_of(bo, again).coach.ftp_w == 150


def test_the_choice_is_for_one_session(home):
    now = [0.0]
    p = of(home, clock=lambda: now[0])
    p.add("Bo", own="Ann")
    assert p.ask(False) and not p.ask(True)
    p.chosen()
    assert not p.ask(False)
    p.session_over()
    assert p.ask(False)
    p.chosen()
    now[0] += people_mod.CHOICE_S + 1
    assert p.ask(False)


def test_removed_and_back_and_gone(home):
    wall = [1_800_000_000.0]
    p = of(home, wall=lambda: wall[0])
    bo = p.add("Bo", own="Ann")
    p.switch(bo, settings_mod.Settings())
    (p.folder(bo) / "x.json").write_text("{}")
    with pytest.raises(PeopleError):
        p.remove(FIRST)
    p.remove(bo)
    assert not p.several() and p.folder(bo).exists()
    assert p.add("bo") == bo and p.several()  # the same name: everything back
    p.remove(bo)
    wall[0] += people_mod.KEEP_S + 1
    p.tidy()
    assert not p.folder(bo).exists() and not p.secrets(bo).exists() and p.name(FIRST) == "Ann"
    assert p.add("Bo") == "2"


def test_the_last_other_person_stays_while_a_guest_rows(home):
    """Until 28 Dec 2026 that left Oarlink on the guest, with the tiles gone: no way back to your own."""
    p = of(home)
    two = p.add("Bo", own="Ann")
    p.current = GUEST
    with pytest.raises(PeopleError, match="Choose someone else"):
        p.remove(two)
    assert p.several() and p.known(GUEST)
    p.current = FIRST
    p.remove(two)
    assert not p.several()


def test_settings_that_name_someone_who_is_not_there(home):
    """The list was lost and the settings say person 2: the first person rows, and a new person does not
    get the numbers that stood in the settings."""
    s = settings_mod.Settings()
    s.people.current, s.coach.ftp_w = "2", 180
    p = of(home, current=s.people.current)
    s = p.at_start(s)
    assert (p.current, s.people.current, s.coach.ftp_w) == (FIRST, FIRST, 180)
    assert p.at_start(s) is s
    new = p.add("Bo", own="Ann")
    assert p.switch(new, s).coach.ftp_w == 0
    # with the first person's own numbers put away: those
    s.people.current = "9"
    assert p.at_start(s).coach.ftp_w == 180 and p.at_start(s).people.current == FIRST


def test_an_id_made_by_hand_is_left_out(home):
    people = [{"id": "1", "name": "Ann"}, {"id": "bo", "name": "Bo"}, {"id": 3, "name": "Cy"}]
    (home / "state" / "people.json").write_text(json.dumps({"people": people}))
    p = of(home)
    assert p.ids() == ["1", "3", GUEST] and p.add("Di") == "4"


def test_strava_is_linked_for_who_rows_also_after_a_restart(home):
    """Until 28 Dec 2026 it went to the first person's folder then: their sessions to another's Strava."""
    p = of(home)
    two = p.add("Bo", own="Ann")
    p.current = two  # as the settings said at the start
    server = make(home, people=p, sessions_dir=p.base)
    assert server.strava.directory == p.secrets(two) != server.secrets_dir


def test_a_damaged_list_leaves_the_first_person(home):
    (home / "state" / "people.json").write_text("{")
    p = of(home, current="7")
    assert p.current == FIRST and p.ids() == [FIRST]


def shelves(p, made):
    class Uploader:
        def __init__(self, person):
            self.person = person

    def make(person):
        made.append(person)
        return Shelf(p.folder(person), Uploader(person), None, lambda s: [])

    return Shelves(p, make)


def test_a_session_begun_without_choosing_goes_to_who_it_was(home):
    p, made = of(home), []
    bo = p.add("Bo", own="Ann")
    sh = shelves(p, made)
    folder = p.folder(FIRST)
    r, rec, _out, control = rowing(folder)
    rec.place = p.folder
    rec.on_saved = lambda session_id: sh.saved(session_id, rec.directory)
    r.row(120, 105)
    (folder / f"{rec.id}.seat.csv").write_text("t,cm\n1,2\n")
    p.current = bo  # tapped while rowing
    first = control.act("finish")["session"]
    assert recording.list_ids(folder) == [] and recording.list_ids(p.folder(bo)) == [first]
    assert (p.folder(bo) / f"{first}.seat.csv").read_text() == "t,cm\n1,2\n"
    # readings written a moment later follow, without their heading
    (folder / f"{first}.seat.csv").write_text("t,cm\n3,4\n")
    people_mod.move_session(folder, p.folder(bo), first)
    assert (p.folder(bo) / f"{first}.seat.csv").read_text() == "t,cm\n1,2\n3,4\n"
    r.row(120, 105)
    second = control.act("finish")["session"]
    assert recording.list_ids(p.folder(bo)) == [first, second]  # at once in the right place
    assert not list(folder.glob("*.json"))


def test_choosing_on_the_page(home):
    p = of(home)
    p.secrets_base.mkdir()
    ended = []

    class Control:
        session = None

        def status(self):
            return {"session": self.session, "strokes": 9, "drill": False}

        def act(self, action, on=True):
            ended.append((p.current, action))
            self.session = None
            return {"action": action}

    control = Control()
    server = make(home, people=p, sessions_dir=p.base, session_control=control)
    server.settings.sessions.directory = server._in_use["sessions"]["directory"] = str(p.base)

    async def scenario(client, h):
        assert (await client.post("/api/people/choose", json={"person": "2"}, headers=h)).status == 401
        log_in(server, client)

        async def post(path, **body):
            r = await client.post(f"/api/people/{path}", json=body, headers=h)
            return r.status, await r.json()

        assert "people" not in await (await client.get("/status.json")).json()
        await client.post("/api/settings", json={"coach": {"ftp_w": 210}}, headers=h)
        assert (await post("add", name="Bo", own="Ann"))[0] == 200
        assert (await (await client.get("/status.json")).json())["people"]["ask"] is True
        status, said = await post("choose", person="2")
        assert status == 200 and said["current"] == "2" and said["ask"] is False
        assert (await (await client.get("/api/settings")).json())["settings"]["coach"]["ftp_w"] == 0
        assert server.sessions.directory == p.folder("2") and server.links_dir == p.secrets("2")
        assert server.needs_restart() == []
        control.session = "2026-12-28T100000"
        status, said = await post("choose", person=FIRST)
        assert status == 409 and said["session_running"] and p.current == "2"
        assert (await post("choose", person=FIRST, row="done"))[0] == 200
        assert ended == [("2", "finish")] and p.current == FIRST
        control.session = "2026-12-28T110000"
        assert (await post("choose", person=GUEST, row="mine"))[0] == 200 and len(ended) == 1
        assert (await post("choose", person="9"))[0] == 404
        assert (await post("remove", person=FIRST))[0] == 400
        assert (await post("rename", person="2", name="Bob"))[1]["list"][1]["name"] == "Bob"
        r = await client.post("/api/settings", json={"people": {"current": "2"}}, headers=h)
        assert r.status == 400  # only with the tiles

    visit(server, scenario)
    saved = settings_mod.load(home / "settings.toml")
    assert saved.people.current == GUEST
    kept = json.loads((home / "state" / "people.json").read_text())["people"]
    assert kept[0]["kept"]["coach.ftp_w"] == 210


def test_everyones_uploads_keep_running(home):
    p, ran = of(home), []
    p.add("Bo", own="Ann")

    class Runs:
        def __init__(self, name):
            self.name = name

        async def run(self):
            ran.append(self.name)
            await asyncio.Event().wait()

    sh = Shelves(p, lambda person: Shelf(p.folder(person), Runs(person), Runs(person), lambda s: []))

    async def go():
        task = asyncio.create_task(sh.run())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert sorted(ran) == sorted(["1", "1", "2", "2", GUEST, GUEST])
