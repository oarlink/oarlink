"""The SQLite index beside the sessions (open point 13, 21 Dec 2026): built from the session files,
kept up to date, and answering the stroke-level questions."""

import os

import pytest
from test_coach_page import rowed_session

from oarlink import recording
from oarlink.session_index import FILE, SessionIndex


def test_the_index_is_built_from_the_files_and_kept_up_to_date(tmp_path):
    session_id, _ = rowed_session(tmp_path)
    index = SessionIndex(tmp_path)
    assert index.sync() == 1 and index.sync() == 0  # the second time: nothing changed
    (found,) = index.search()
    assert found["id"] == session_id and found["intervals"] == 1 and found["force_curves"]
    assert found["distance_m"] == 2500 and found["strokes"] == 250
    assert index.search(min_distance_m=3000) == [] and index.search(with_intervals=False) == []
    day = found["started"][:10]
    assert index.search(since=day, until=day) and index.search(since="2099-01-01") == []

    # A changed file is indexed again; a deleted one leaves the index.
    path = recording.session_path(tmp_path, session_id)
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 5))
    assert index.sync() == 1
    path.unlink()
    assert index.sync() == 0 and index.search() == []


def test_the_index_can_be_thrown_away(tmp_path):
    rowed_session(tmp_path)
    SessionIndex(tmp_path).sync()
    (tmp_path / FILE).write_bytes(b"not a database")  # broken or of an older layout
    index = SessionIndex(tmp_path)
    assert index.sync() == 1 and len(index.search()) == 1


def test_force_at_one_place_in_the_drive_and_curves_per_quarter(tmp_path):
    session_id, _ = rowed_session(tmp_path)
    index = SessionIndex(tmp_path)
    at = index.force_at(session_id, 50)
    assert at["strokes"] >= 240 and len(at["quarters_mean_n"]) == 4 and len(at["series"]) == at["strokes"]
    assert all(q and q > 0 for q in at["quarters_mean_n"])
    quarters = index.curves_by_quarter(session_id)["quarters"]
    assert len(quarters) == 4 and all(len(q["curve_n"]) == 24 for q in quarters)
    assert sum(q["strokes"] for q in quarters) == at["strokes"] and 20 <= quarters[0]["peak_at_pct"] <= 80
    with pytest.raises(ValueError):
        index.force_at(session_id, 120)
    with pytest.raises(ValueError):
        index.force_at("../x", 50)
    with pytest.raises(LookupError):
        index.force_at("2020-01-01T000000", 50)
    with pytest.raises(ValueError):
        index.search(since="21-12-2026")
