"""Deleted and discarded sessions: listed, put back, gone for good (deleted.py)."""

import os
import time

import pytest
from test_session_control import rowing

from oarlink import deleted, recording


@pytest.fixture
def two(tmp_path):
    """One session deleted after it was saved, one discarded while rowing."""
    r, _rec, _out, control = rowing(tmp_path)
    r.row(120, 105)
    saved = control.act("finish")["session"]
    (tmp_path / f"{saved}.seat.csv").write_text("t\n1\n")
    assert recording.move_aside(tmp_path, saved) == []
    r.row(100, 105)
    dropped = control.act("discard")["session"]
    assert recording.list_ids(tmp_path) == []
    return tmp_path, saved, dropped


def test_they_are_listed_and_put_back(two):
    folder, saved, dropped = two
    found = deleted.listed(folder)
    assert {x["id"] for x in found} == {saved, dropped}
    assert all(x["days_left"] == deleted.KEEP_DAYS and x["distance_m"] > 0 for x in found)
    for session_id in two[1:]:
        assert deleted.put_back(folder, session_id) and not deleted.put_back(folder, session_id)
        record = recording.read(folder, session_id)
        assert record["complete"] and "discarded" not in record
    assert (folder / f"{saved}.seat.csv").exists()
    assert deleted.listed(folder) == [] and not list((folder / recording.DISCARDED).iterdir())


def test_one_whose_place_is_taken_stays_where_it_is(two):
    folder, saved, _ = two
    recording.write_json(recording.session_path(folder, saved), {"id": saved})
    assert not deleted.put_back(folder, saved)
    assert recording.read(folder, saved) == {"id": saved} and len(deleted.listed(folder)) == 2


def test_for_good_and_only_what_is_in_the_folder(two):
    folder, saved, dropped = two
    other = folder / recording.DISCARDED / "notes.txt"
    other.write_text("mine")
    assert not deleted.erase(folder, "../settings") and not deleted.put_back(folder, "../settings")
    assert deleted.erase(folder, saved) and not deleted.erase(folder, saved)
    assert [x["id"] for x in deleted.listed(folder)] == [dropped] and other.exists()


def test_after_a_month_they_go_by_themselves(two):
    folder, saved, _ = two
    # as 0.2.1 left it, which gave the files no time: rowed long ago, deleted just now
    old = time.time() - (deleted.KEEP_DAYS + 1) * deleted.DAY_S
    for path in (folder / recording.DISCARDED).glob(f"{saved}.*"):
        os.utime(path, (old, old))
    assert deleted.tidy(folder) == 0
    assert all(x["days_left"] == deleted.KEEP_DAYS for x in deleted.listed(folder))
    assert deleted.tidy(folder, time.time() + (deleted.KEEP_DAYS - 1) * deleted.DAY_S) == 0
    assert deleted.tidy(folder, time.time() + (deleted.KEEP_DAYS + 1) * deleted.DAY_S) == 2
    assert deleted.listed(folder) == []
