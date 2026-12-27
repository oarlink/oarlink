import pytest

from oarlink import settings


def test_defaults_without_a_file(tmp_path):
    s = settings.load(tmp_path / "missing.toml")
    assert s.source.kind == "auto" and s.outputs.ant and s.web.port == 80
    assert s.coach.enabled and s.coach.seat_sensor == "auto"  # both idle without data


def test_round_trip(tmp_path):
    s = settings.Settings()
    s.source.kind = "smartrow"
    s.source.rower_address = "F9:FA:97:00:00:01"
    s.outputs.name = 'My "Rower"'
    s.heart_rate.ble_strap = False
    path = tmp_path / "settings.toml"
    settings.save(s, path)
    assert settings.load(path) == settings.tidy(s)


def test_what_cannot_apply_is_not_kept():
    """21 Dec 2026: the page kept the Bluetooth strap beside ANT+ while no Bluetooth strap was on."""
    s = settings.Settings()
    s.heart_rate.ant_strap, s.heart_rate.ble_strap, s.heart_rate.ble_beside_ant = True, False, True
    s.source.kind = "s4"
    s.outputs.smartrow_copy = s.outputs.seat_pod_copy = True
    s.sessions.save = False
    s.uploads.intervals = s.claude.enabled = True
    t = settings.from_dict(settings.asdict(s)) if hasattr(settings, "asdict") else settings.tidy(s)
    assert not (t.heart_rate.ble_beside_ant or t.outputs.smartrow_copy or t.outputs.seat_pod_copy)
    assert not (t.uploads.intervals or t.claude.enabled)
    assert t.heart_rate.ant_strap and not t.heart_rate.ble_strap  # the choices themselves stay


def test_the_copies_stay_on_without_ftms_or_pm5():
    """24 Dec 2026, David: with FTMS and PM5 off the switch for the SmartRow app was gone."""
    s = settings.Settings()
    s.outputs.ftms = s.outputs.pm5 = False
    s.outputs.smartrow_copy = s.outputs.seat_pod_copy = True
    s.coach.enabled, s.coach.seat_sensor = True, "pod"
    t = settings.tidy(s)
    assert t.outputs.smartrow_copy and t.outputs.seat_pod_copy


@pytest.mark.parametrize("strap", [True, False])
def test_the_heart_rate_sensor_stays_on_by_itself(strap):
    """24 Dec 2026, David: Oarlink HR beside the SmartRow app's copy, with FTMS and PM5 off. Without
    a strap too: a rower can give the heart rate."""
    s = settings.Settings()
    s.outputs.ftms = s.outputs.pm5 = False
    s.heart_rate.ant_strap, s.heart_rate.ble_strap = strap, False
    s.outputs.heart_rate_sensor = True
    assert settings.tidy(s).outputs.heart_rate_sensor


def test_unknown_keys_are_ignored(tmp_path, caplog):
    path = tmp_path / "s.toml"
    path.write_text('[source]\nkind = "s4"\ncolour = "red"\n[extra]\nx = 1\n')
    s = settings.load(path)
    assert s.source.kind == "s4"
    assert "source.colour" in caplog.text and "[extra]" in caplog.text


@pytest.mark.parametrize(
    "text",
    [
        '[source]\nkind = "bike"\n',
        "[source]\nkind = 3\n",
        "[web]\nport = 0\n",
        "[mqtt]\nenabled = true\n",
        '[mqtt]\ntopic = "a/#"\n',
        '[outputs]\nname = "a name that is far too long"\n',
        "[outputs]\nant = 1\n",  # int, not bool
        '[outputs]\none_radio_profile = "both"\n',
        "[outputs]\nwheel_mm = 100\n",
        'source = "s4"\n',
    ],
)
def test_bad_values_are_errors(tmp_path, text):
    path = tmp_path / "s.toml"
    path.write_text(text)
    with pytest.raises(ValueError):
        settings.load(path)


def test_control_characters_are_refused(tmp_path):
    s = settings.Settings()
    s.source.rower_address = "a\nb"
    with pytest.raises(ValueError):
        settings.save(s, tmp_path / "s.toml")


def test_a_whole_number_is_fine_for_a_decimal_setting():
    """21 Dec 2026: a weight of 80 gave "coach.weight_kg must be float, not 80"."""
    s = settings.from_dict({"coach": {"weight_kg": 80}})
    assert s.coach.weight_kg == 80.0 and isinstance(s.coach.weight_kg, float)


def test_the_old_default_language_of_claudes_report_gives_way_to_the_pages():
    """Every settings file said "English" before 27 Dec 2026, chosen by nobody."""
    assert settings.from_dict({"claude": {"language": "English"}}).claude.language == ""
    assert settings.from_dict({"claude": {"language": "German"}}).claude.language == "German"
