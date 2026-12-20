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
    assert settings.load(path) == s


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
