"""FTP, W', maximum heart rate and heart-rate zones: the settings first, then intervals.icu, then
zones worked out from the maximum heart rate."""

import pytest

from oarlink.outputs.coach import CoachOutput
from oarlink.settings import Settings, zone_tops, zones_from_max

ICU = {
    "ftp": 210.0,
    "w_prime": 18000.0,
    "max_hr": 188,
    "hr_zones": {"tops": [130, 150, 165, 178, 188], "names": ["Recovery", "Endurance"]},
}


def test_zone_tops():
    assert zone_tops("125, 140,155,170,185") == [125, 140, 155, 170, 185]
    assert zone_tops("140,125,155") is None  # not rising
    assert zone_tops("125,140") is None  # too few
    assert zone_tops("125,x,155") is None
    assert zones_from_max(190) == [114, 133, 152, 171, 190]


def test_settings_check_max_hr_and_zones():
    s = Settings()
    s.coach.max_hr, s.coach.hr_zones = 190, "125,140,155,170,185"
    s.validate()
    s.coach.max_hr = 90
    with pytest.raises(ValueError, match="max_hr"):
        s.validate()
    s.coach.max_hr, s.coach.hr_zones = 0, "125,120,130"
    with pytest.raises(ValueError, match="hr_zones"):
        s.validate()


def test_nothing_set_takes_intervals_icu():
    c = CoachOutput()
    assert c.numbers()["hr_zone_tops"] is None
    c.apply_intervals(ICU)
    n = c.numbers()
    assert (n["ftp_w"], n["ftp_from"], n["w_prime_from"]) == (210, "intervals.icu", "intervals.icu")
    assert n["hr_zone_tops"] == [130, 150, 165, 178, 188] and n["hr_zones_from"] == "intervals.icu"
    assert c.coach.hr_zones["names"] == ["Recovery", "Endurance", "Z3", "Z4", "Z5"]
    assert c.coach.hr_zones["max_hr"] == 188


def test_settings_come_first():
    c = CoachOutput(ftp_w=200, w_prime_j=15000, max_hr=192, hr_zones="120,140,160,175,192")
    c.apply_intervals(ICU)
    n = c.numbers()
    assert (n["ftp_w"], n["ftp_from"], n["w_prime_j"], n["w_prime_from"]) == (
        200,
        "settings",
        15000,
        "settings",
    )
    assert n["hr_zone_tops"] == [120, 140, 160, 175, 192] and n["hr_zones_from"] == "settings"
    assert n["max_hr"] == 192


def test_zones_from_the_maximum_heart_rate():
    c = CoachOutput(max_hr=190)
    assert c.numbers()["hr_zone_tops"] == [114, 133, 152, 171, 190]
    assert c.numbers()["hr_zones_from"] == "max heart rate"
    c.apply_intervals(ICU)  # intervals.icu's own zones are better than worked-out ones
    assert c.numbers()["hr_zones_from"] == "intervals.icu" and c.numbers()["max_hr"] == 190
    d = CoachOutput()
    d.apply_intervals({"max_hr": 180})  # intervals.icu with a maximum but no zones
    assert d.numbers()["hr_zone_tops"] == [108, 126, 144, 162, 180]
