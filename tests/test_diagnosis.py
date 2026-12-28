"""The report to send along with a question: what is in it, and what is not (diagnosis.py)."""

import logging

import pytest

from oarlink import diagnosis
from oarlink.settings import Settings


@pytest.mark.parametrize(
    ("line", "said"),
    [
        (
            "Connected to SmartRow 1234 [E1:2B:3C:4D:5E:6F] at -60 dBm",
            "SmartRow 1234 [E1:2B:3C:xx:xx:xx] at -60",
        ),
        ("dev_E1_2B_3C_4D_5E_6F", "dev_E1_2B_3C_xx:xx:xx"),
        ("locked for 192.168.2.235 after 5", "for 192.168.x.x after 5"),
        ("from fe80::1a2b:3c4d:5e6f:7a8b on", "x:x"),
        ("mail me@example.org now", "mail someone@x now"),
        ("Authorization: Bearer abc.def-123", "Bearer x"),
        ('{"api_key": "k1234567890"}', '{"api_key": "x"}'),
        ("Polar H10 07C4D837 found", "Polar H10 07C4xxxx found"),
    ],
)
def test_what_says_who_you_are_is_cut_short(line, said):
    assert said in diagnosis.masked(line)


@pytest.mark.parametrize(
    "line",
    [
        "2026-12-28 14:36:05,123 oarlink INFO Oarlink 0.2.1 starting",
        "Session 2026-12-28T143605 saved: 320 strokes, 3051 m",
        "bleak: 3.1.0, bumble: 0.0.236",
        "The kernel says 6.12.47+rpt-rpi-v8",
    ],
)
def test_the_rest_stays_as_it_is(line):
    assert diagnosis.masked(line) == line


def test_a_report(tmp_path, monkeypatch):
    kept = diagnosis.Kept(lines=3)
    monkeypatch.setattr(diagnosis, "KEPT", kept)
    log = logging.getLogger("oarlink.test_report")
    log.addHandler(kept)
    log.setLevel(logging.INFO)
    for n in range(5):
        log.info("line %d", n)
    kept.save(tmp_path)
    kept.lines.clear()
    log.info("the run of now")
    s = Settings()
    s.web.pin_hash = "scrypt$secret"
    s.coach.weight_kg = 81.5
    s.claude.goal = "sub 8"
    who = {
        "current": "2",
        "list": [{"id": "1", "name": "Annabel"}, {"id": "guest", "name": "", "guest": True}],
    }
    status = {"source": {"name": "SmartRow"}, "people": who}
    text = diagnosis.report(s, status, ["No place left"], ["hci1"], tmp_path)
    assert "Annabel" not in text and '"current": "2"' in text and who["list"][0]["name"] == "Annabel"
    assert "line 4" in text and "line 1" not in text and "the run of now" in text
    assert "No place left" in text and '"name": "SmartRow"' in text and "Python: 3." in text
    assert not any(x in text for x in ("scrypt", "81.5", "sub 8"))
    log.removeHandler(kept)
