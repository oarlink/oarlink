# SPDX-License-Identifier: GPL-3.0-only
"""Settings in /etc/oarlink/settings.toml: kept across updates, changed by the web page.

The installer writes the file once and never overwrites it (PiRowFlo's install.sh wrote
over hand-made changes to its supervisor configuration). Unknown keys are reported and
ignored; a value of the wrong type is an error, so a typo cannot silently change behaviour.
Saving replaces the file in one step.
"""

from __future__ import annotations

import itertools
import logging
import os
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_PATH = Path("/etc/oarlink/settings.toml")
BRAND_KINDS = (
    "ble_rower",  # any rower with its own Bluetooth protocol that can be found automatically
    "domyos", "echelon", "sportstech", "sportsplus", "fitplus", "proform", "fitshow", "pafers", "iconsole",
    "proform_sport_rl", "proform_750r", "proform_pfrw48120", "cardiofit", "skandika",
)  # fmt: skip
SOURCE_KINDS = (
    "auto", "s4", "commodule", "waterrower_a1", "smartrow", "pm5", "pm_usb", "fdf", *BRAND_KINDS, "kettler",
    "nordictrack", "ftms", "flywheel",
)  # fmt: skip
FLYWHEEL_FLANKS = ("rising", "falling", "both")
ONE_RADIO_PROFILES = ("ftms", "pm5", "cps", "csc", "bike")
COACH_SENSITIVITIES = ("low", "normal", "high")


@dataclass
class SourceSettings:
    # auto (SmartRow, S4, Concept2, FTMS) | smartrow | s4 | pm5 (Bluetooth) | pm_usb (PM3, PM4 or PM5 on
    # USB) | ftms | flywheel (a sensor on a GPIO pin) | waterrower_a1 (its paddle sensor on a GPIO pin)
    # | fdf (a First Degree Fitness monitor on USB) | commodule (WaterRower's; the same as ftms, so that
    # the page shows the rower that was chosen)
    kind: str = "auto"
    # only this rower (MAC); empty: the first one found. Kettler: its address (needed); NordicTrack:
    # the iFit tablet's IP address, to read its log with adb (empty: UDP from QZ Companion only)
    rower_address: str = ""
    rfcomm_channel: int = 0  # Kettler Coach S: its Serial Port channel; 0: looked up, else 1


@dataclass
class FlywheelSettings:
    # A reed or Hall sensor at the flywheel, wired to a GPIO pin (source.kind = "flywheel"; also the
    # paddle sensor of a WaterRower A1, "waterrower_a1", which leaves out the first two); the
    # physics and the rowers' settings are Open Rowing Monitor's (docs/rower_settings.md there)
    profile: str = "DEFAULT"  # an ORM rower profile, e.g. Concept2_RowErg, Sportstech_WRX700
    rower_settings: str = ""  # own values on top, with ORM's names: "flywheelInertia=0.1, dragFactor=110"
    gpio_chip: str = "/dev/gpiochip0"
    gpio_pin: int = 17  # the BCM number, as ORM's gpioPin
    flank: str = "rising"  # rising | falling | both: which edge is an impulse (ORM: Up)
    debounce_us: int = 50  # an edge must hold this long (ORM's gpioMinimumPulseLength)
    capture: str = ""  # a file to write every impulse's time to, as ORM records them; empty: off


@dataclass
class HeartRateSettings:
    ant_strap: bool = True
    ble_strap: bool = True
    # also while an ANT+ strap gives the heart rate: for HRV (the Bluetooth strap sends the beat-to-
    # beat times), at the cost of a connection on the Pi's radio (20 Dec 2026: that radio was full)
    ble_beside_ant: bool = False
    strap_address: str = ""  # only this BLE strap (MAC)
    ant_strap_number: int = 0  # only this ANT+ strap; 0: the first one heard


@dataclass
class TemperatureSettings:
    ant: bool = True  # the room's temperature from an ANT+ sensor (a Garmin Tempe) beside the rower
    sensor_number: int = 0  # only this sensor; 0: the first one heard


@dataclass
class OutputSettings:
    ftms: bool = True
    pm5: bool = True  # a PM5 for Concept2 apps; beside FTMS with the dongle
    cps: bool = False  # Cycling Power, for watches without FTMS or FE-C (Garmin Venu, Vivoactive)
    csc: bool = False  # Cycling Speed and Cadence, for the same
    ftms_bike: bool = False  # the rowing as an FTMS indoor bike, for bike apps (Zwift and others)
    heart_rate_sensor: bool = False  # "<name> HR": the heart rate as a sensor, for apps that need one
    wheel_mm: int = 2096  # the wheel size CPS and CSC count in; set the watch to the same
    one_radio_profile: str = (
        "ftms"  # ftms | pm5 | bike (cps and csc: the bike too): what a radio without sets offers
    )
    ant: bool = True
    smartrow_copy: bool = (
        True  # with a SmartRow: a copy of the pulley for the SmartRow app (needs the dongle)
    )
    seat_pod_copy: bool = True  # with the Quiske pod as seat sensor: a copy of it for the Quiske app
    name: str = "Oarlink"
    ant_device_number: int = 0  # 0: from /etc/machine-id (the same number PiRowFlo used)


@dataclass
class RadioSettings:
    central: str = ""  # hciN or MAC of the radio for the rower and strap; empty: built-in radio
    peripheral: str = ""  # hciN or MAC of the radio for the apps; empty: USB dongle
    second_peripheral: str = "auto"  # a second dongle for the cycling profiles: auto | off | hciN or MAC
    # A radio of its own per source (MAC, hciN or "built-in"); empty: the radio for sources above.
    # A dongle named here stays with BlueZ to read and is not used for the apps.
    rower: str = ""
    strap: str = ""
    seat_pod: str = ""


@dataclass
class WebSettings:
    enabled: bool = True
    port: int = 80
    pin_hash: str = ""  # scrypt hash of the PIN; empty: changes through the web page are refused


@dataclass
class HandleSettings:
    # a phone on the handle times the strokes (the page /handle, over https); with sessions.raw_data its
    # samples are kept too (<id>.handle.csv)
    enabled: bool = False
    https_port: int = 8443  # the handle page's secure address (browsers give it the motion sensors)
    phyphox: str = "off"  # off | auto (look for the phyphox app's remote access) | the phone's address


@dataclass
class WitMotionSettings:
    # A WitMotion motion sensor (WT9011DCL-BT50) on the handle or the body: its raw data is kept
    # beside each session (<id>.witmotion.csv), for analysis afterwards; needs sessions.raw_data
    enabled: bool = False
    address: str = ""  # only this one (its MAC); empty: the first one heard


@dataclass
class SessionSettings:
    save: bool = True  # save each session (for FIT files and uploads)
    directory: str = "/var/lib/oarlink/sessions"
    # The sensors' raw data beside each session (raw_capture.py), for developing and testing Oarlink:
    # nothing in Oarlink reads it (22 Dec 2026, David: not in an ordinary installation)
    raw_data: bool = False
    # A pause longer than this ends the session. 2 until 28 Dec 2026: a rest of three minutes between
    # intervals then made two sessions, uploaded apart. Done ends it at once
    pause_min: int = 10


INTERVALS_MODES = ("activity", "note")


@dataclass
class UploadSettings:
    intervals: bool = True  # to intervals.icu, once set up (python -m oarlink --setup-intervals)
    # activity: the FIT file as an activity; note: a note on that day of the calendar instead, for
    # when the row reaches intervals.icu another way (from Strava, whose activities can't be changed)
    intervals_mode: str = "activity"
    strava: bool = True  # to Strava, once set up (python -m oarlink --setup-strava)


@dataclass
class CoachSettings:
    enabled: bool = True  # the interval coach; it acts only on a force curve, else does nothing
    ftp_w: int = 0  # your rowing FTP; 0: from intervals.icu when set up, else efforts by steady rowing alone
    w_prime_j: int = 0  # your W' (J), for W' balance; 0: from intervals.icu when set up
    max_hr: int = 0  # your maximum heart rate; 0: from intervals.icu when set up
    weight_kg: float = 0.0  # your body weight: force per kg and weight-corrected test times (Kleshnev 5.2)
    # each heart-rate zone's top in bpm, low to high ("125,140,155,170,185"); empty: from
    # intervals.icu when set up, else worked out from max_hr (tops at 60/70/80/90/100 %)
    hr_zones: str = ""
    sensitivity: str = "normal"  # low | normal | high: how readily the cues speak up
    workouts: str = "/var/lib/oarlink/workouts"  # FIT workout files put here are followed; empty: off
    seat_sensor: str = (
        "auto"  # auto | off | pod | a serial port: a TF-Luna lidar (or a Quiske pod) timing the seat
    )
    seat_pod_address: str = ""  # with seat_sensor pod: only this pod (MAC); empty: the first one found
    # with a lidar as seat sensor: a Quiske pod recorded beside it (<id>.podseat.csv), to compare the
    # two; the coach goes by the lidar. Needs sessions.raw_data
    pod_beside: bool = False
    technique_level: str = "easy"  # easy | moderate | challenging: the seat's technique targets


@dataclass
class MqttSettings:
    enabled: bool = False
    broker: str = ""  # host name or IP address of the broker
    port: int = 1883
    tls: bool = False
    username: str = ""  # the password: python -m oarlink --setup-mqtt
    topic: str = "oarlink"  # publishes <topic>/metrics and <topic>/status


@dataclass
class PelotonSettings:
    # Peloton's row classes on the coach page (Classes), ranked by their class plans; with your own
    # sign-in to Peloton's unofficial members API (python -m oarlink --setup-peloton). Off by default.
    enabled: bool = False
    calendar: bool = True  # also the class's skyline on planned Peloton rows in intervals.icu (if set up)


@dataclass
class ClaudeSettings:
    # A report on each saved session, written by Claude (Anthropic's API); key: python -m oarlink
    # --setup-claude. Off by default: the session's totals and the coach's analysis, heart rate
    # included, then go to Anthropic.
    enabled: bool = False
    model: str = "claude-opus-5-5"
    effort: str = "medium"  # low | medium | high: how much it thinks (and costs)
    language: str = ""  # the report's language, e.g. German; empty: the pages' (translate.PagesLanguage)
    goal: str = ""  # what you train for, in your own words; the report fits the next session to it
    sessions_per_week: int = 0  # how often you row; 0: not said


@dataclass
class McpSettings:
    # Your saved sessions for an AI assistant such as Claude (mcp_server.py): read only, only from the
    # home network, only with the key made in Settings. Off by default.
    enabled: bool = False


@dataclass
class PeopleSettings:
    # Who rows now (people.py): the numbers in [coach], [claude] and [uploads] are theirs. Changed with
    # the tiles on the live page, not by hand; "1" is the first person
    current: str = "1"


@dataclass
class Settings:
    source: SourceSettings = field(default_factory=SourceSettings)
    flywheel: FlywheelSettings = field(default_factory=FlywheelSettings)
    heart_rate: HeartRateSettings = field(default_factory=HeartRateSettings)
    temperature: TemperatureSettings = field(default_factory=TemperatureSettings)
    outputs: OutputSettings = field(default_factory=OutputSettings)
    radio: RadioSettings = field(default_factory=RadioSettings)
    web: WebSettings = field(default_factory=WebSettings)
    handle: HandleSettings = field(default_factory=HandleSettings)
    witmotion: WitMotionSettings = field(default_factory=WitMotionSettings)
    sessions: SessionSettings = field(default_factory=SessionSettings)
    uploads: UploadSettings = field(default_factory=UploadSettings)
    mqtt: MqttSettings = field(default_factory=MqttSettings)
    coach: CoachSettings = field(default_factory=CoachSettings)
    claude: ClaudeSettings = field(default_factory=ClaudeSettings)
    peloton: PelotonSettings = field(default_factory=PelotonSettings)
    mcp: McpSettings = field(default_factory=McpSettings)
    people: PeopleSettings = field(default_factory=PeopleSettings)

    def validate(self) -> None:
        if self.source.kind not in SOURCE_KINDS:
            raise ValueError(
                f"source.kind must be one of {', '.join(SOURCE_KINDS)}, not {self.source.kind!r}"
            )
        from .flywheel.profiles import parse_settings, rower_settings

        fw = self.flywheel
        rower_settings(fw.profile, parse_settings(fw.rower_settings))  # ValueError if unknown or wrong
        if fw.flank not in FLYWHEEL_FLANKS:
            raise ValueError(f"flywheel.flank must be one of {', '.join(FLYWHEEL_FLANKS)}")
        if not 0 <= fw.gpio_pin <= 63 or not 0 <= fw.debounce_us <= 100_000:
            raise ValueError("flywheel.gpio_pin must be 0-63 and flywheel.debounce_us 0-100000")
        if not fw.gpio_chip.startswith("/dev/gpiochip"):
            raise ValueError("flywheel.gpio_chip must be a /dev/gpiochipN device")
        if self.source.kind == "kettler" and not self.source.rower_address.strip():
            raise ValueError("source.rower_address must hold the Kettler Coach S's Bluetooth address")
        if not 0 <= self.source.rfcomm_channel <= 30:
            raise ValueError("source.rfcomm_channel must be 0-30")
        if self.outputs.one_radio_profile not in ONE_RADIO_PROFILES:
            raise ValueError(f"outputs.one_radio_profile must be one of {', '.join(ONE_RADIO_PROFILES)}")
        if not 500 <= self.outputs.wheel_mm <= 3000:
            raise ValueError("outputs.wheel_mm must be 500-3000")
        if not 0 <= self.outputs.ant_device_number <= 65535:
            raise ValueError("outputs.ant_device_number must be 0-65535")
        address = self.heart_rate.strap_address.strip()
        if address and not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}", address):
            raise ValueError("heart_rate.strap_address must be a Bluetooth address like A0:9E:1A:12:34:56")
        if not 0 <= self.temperature.sensor_number <= 65535:
            raise ValueError("temperature.sensor_number must be 0-65535")
        if not 0 <= self.heart_rate.ant_strap_number <= 65535:
            raise ValueError("heart_rate.ant_strap_number must be 0-65535")
        if self.uploads.intervals_mode not in INTERVALS_MODES:
            raise ValueError(f"uploads.intervals_mode must be one of {', '.join(INTERVALS_MODES)}")
        if not 2 <= self.sessions.pause_min <= 60:
            raise ValueError("sessions.pause_min must be 2-60")
        if not 1 <= self.web.port <= 65535:
            raise ValueError("web.port must be 1-65535")
        if not 1 <= self.handle.https_port <= 65535 or self.handle.https_port == self.web.port:
            raise ValueError("handle.https_port must be 1-65535 and not the web page's port")
        if not re.fullmatch(r"off|auto|[\w.:/-]{1,80}", self.handle.phyphox):
            raise ValueError(
                "handle.phyphox must be the phone's address, such as 192.168.1.20:8080 (or off, or auto)"
            )
        if not 1 <= self.mqtt.port <= 65535:
            raise ValueError("mqtt.port must be 1-65535")
        topic = self.mqtt.topic
        if not topic.strip("/") or any(c in topic for c in "+#\0") or not topic.isprintable():
            raise ValueError("mqtt.topic must be a topic name without + or #")
        if self.claude.effort not in ("low", "medium", "high"):
            raise ValueError("claude.effort must be low, medium or high")
        if not self.claude.model.strip():
            raise ValueError("claude.model must not be empty")
        if self.mqtt.enabled and not self.mqtt.broker.strip():
            raise ValueError("mqtt.broker is needed when mqtt is enabled")
        if self.coach.sensitivity not in COACH_SENSITIVITIES:
            raise ValueError(f"coach.sensitivity must be one of {', '.join(COACH_SENSITIVITIES)}")
        from .technique import LEVELS

        if self.coach.technique_level not in LEVELS:
            raise ValueError(f"coach.technique_level must be one of {', '.join(LEVELS)}")
        if not 0 <= self.coach.ftp_w <= 1000:
            raise ValueError("coach.ftp_w must be 0-1000")
        if not 0 <= self.coach.w_prime_j <= 100_000:
            raise ValueError("coach.w_prime_j must be 0-100000")
        if not 0 <= self.claude.sessions_per_week <= 14 or len(self.claude.goal) > 200:
            raise ValueError("claude.sessions_per_week must be 0-14 and claude.goal at most 200 characters")
        if self.coach.weight_kg and not 30 <= self.coach.weight_kg <= 200:
            raise ValueError("coach.weight_kg must be 30-200 (or 0: not used)")
        if self.coach.max_hr and not 100 <= self.coach.max_hr <= 230:
            raise ValueError("coach.max_hr must be 0 or 100-230")
        if self.coach.hr_zones.strip():
            tops = zone_tops(self.coach.hr_zones)
            if tops is None:
                raise ValueError("coach.hr_zones: 3 to 7 tops in bpm, rising, such as 125,140,155,170,185")
        seat = self.coach.seat_sensor
        if seat not in ("off", "auto", "pod") and not seat.startswith("/dev/"):
            raise ValueError("coach.seat_sensor must be off, auto, pod or a /dev/ port")
        pod = self.coach.seat_pod_address.strip()
        if pod and not re.fullmatch(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}", pod):
            raise ValueError("coach.seat_pod_address must be a Bluetooth address like D8:E2:E9:12:34:56")
        name = self.outputs.name
        if not name or len(name.encode()) > 20 or not name.isprintable():
            raise ValueError("outputs.name must be 1-20 printable bytes")


ZONE_SHARES = (0.6, 0.7, 0.8, 0.9, 1.0)  # zones from the maximum heart rate: each zone's top


def zone_tops(text: str) -> list[int] | None:
    """Heart-rate zone tops from the setting ("125,140,155"); None if they aren't 3 to 7 rising bpm."""
    try:
        tops = [int(p) for p in text.replace(" ", "").split(",") if p]
    except ValueError:
        return None
    if not 3 <= len(tops) <= 7 or any(not 60 <= t <= 240 for t in tops):
        return None
    if any(b <= a for a, b in itertools.pairwise(tops)):
        return None
    return tops


def zones_from_max(max_hr: int) -> list[int]:
    return [round(max_hr * share) for share in ZONE_SHARES]


def _section(cls: type, data: dict[str, Any], name: str) -> Any:
    obj = cls()
    known = {f.name: f for f in fields(cls)}
    for key, value in data.items():
        f = known.get(key)
        if f is None:
            log.warning("Unknown setting %s.%s ignored", name, key)
            continue
        default = getattr(obj, key)
        if type(default) is float and type(value) is int:
            value = float(value)  # 80 is a fine weight: JSON and TOML write a whole number without .0
        if type(value) is not type(default):
            raise ValueError(f"{name}.{key} must be {type(default).__name__}, not {value!r}")
        setattr(obj, key, value)
    return obj


def from_dict(data: dict[str, Any]) -> Settings:
    s = Settings()
    for f in fields(Settings):
        section = data.get(f.name, {})
        if not isinstance(section, dict):
            raise ValueError(f"[{f.name}] must be a table")
        setattr(s, f.name, _section(type(getattr(s, f.name)), section, f.name))
    for key in data:
        if key not in {f.name for f in fields(Settings)}:
            log.warning("Unknown settings section [%s] ignored", key)
    s.validate()
    tidy(s)
    return s


def tidy(s: Settings) -> Settings:
    """Switch off what cannot apply given the rest (21 Dec 2026: the page kept "keep the Bluetooth
    strap connected beside ANT+" on while no Bluetooth strap was on). The Settings page hides or
    greys the same choices (web/settings-rules.js); here a file or a request can't keep them either."""
    hr = s.heart_rate
    hr.ble_beside_ant = hr.ble_beside_ant and hr.ant_strap and hr.ble_strap
    o = s.outputs
    o.smartrow_copy = o.smartrow_copy and s.source.kind in ("auto", "smartrow")
    o.seat_pod_copy = o.seat_pod_copy and s.coach.enabled and s.coach.seat_sensor == "pod"
    if s.claude.language == "English":  # what every file had until 27 Dec 2026, chosen by nobody
        s.claude.language = ""
    if not s.sessions.save:  # uploads and Claude's report work on saved sessions
        s.uploads.intervals = s.uploads.strava = False
        s.claude.enabled = False
        s.sessions.raw_data = False
    if not s.sessions.raw_data:  # it gives raw data and nothing else
        s.witmotion.enabled = False
    c = s.coach
    c.pod_beside = c.pod_beside and c.enabled and s.sessions.raw_data and c.seat_sensor not in ("off", "pod")
    return s


def load(path: Path = DEFAULT_PATH) -> Settings:
    """The settings in `path`, or the defaults when there is no such file."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        log.info("No %s: using the defaults", path)
        return Settings()
    return from_dict(tomllib.loads(text))


BAD_SUFFIX = ".bad"  # an unusable settings file is kept beside it under this name


def load_or_recover(path: Path = DEFAULT_PATH) -> tuple[Settings, str | None]:
    """The settings in `path`, and None; or, when the file is unusable (a typo, a power cut
    while it was written), what could be saved from it and what was wrong.

    Starting with the plain defaults would drop the PIN, and the web page refuses every change
    without one: the settings could then only be repaired over SSH. So the file is kept as
    settings.toml.bad, and every line that still reads as a valid setting is used, the PIN's hash
    first of all. The pages say what happened."""
    try:
        return load(path), None
    except (ValueError, OSError) as exc:  # tomllib.TOMLDecodeError is a ValueError
        problem = str(exc) or type(exc).__name__
    log.error("Settings in %s not usable (%s): using what could be read from it", path, problem)
    try:
        raw = path.read_bytes()
    except OSError:
        return Settings(), problem
    bad = path.with_name(path.name + BAD_SUFFIX)
    try:
        fd = os.open(bad, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # the PIN hash is in it
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        log.error("The unusable settings are kept in %s", bad)
    except OSError as exc:
        log.warning("Could not keep a copy in %s: %s", bad, exc)
    return salvage(raw.decode("utf-8", errors="replace")), problem


def salvage(text: str) -> Settings:
    """Every `key = value` line of a damaged settings file that is still a valid setting, on top
    of the defaults. Lines are read one by one, so one broken line costs only itself."""
    s = Settings()
    sections = {f.name for f in fields(Settings)}
    section: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            section = section if section in sections else None
            continue
        if section is None or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        try:
            value = tomllib.loads(line).get(key)
        except ValueError:
            continue
        obj = getattr(s, section)
        if not hasattr(obj, key) or type(value) is not type(getattr(obj, key)):
            continue
        before = getattr(obj, key)
        setattr(obj, key, value)
        try:
            s.validate()
        except ValueError:
            setattr(obj, key, before)
    return s


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)  # TOML floats as Python writes them: 0.0, 72.5
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        if any(ord(c) < 0x20 for c in escaped):
            raise ValueError("control characters are not allowed in settings")
        return f'"{escaped}"'
    raise TypeError(f"cannot write {value!r} to TOML")


def dumps(s: Settings) -> str:
    lines = ["# Oarlink settings. Changed by the web page; kept across updates.", ""]
    for f in fields(Settings):
        lines.append(f"[{f.name}]")
        section = getattr(s, f.name)
        for sf in fields(section):
            lines.append(f"{sf.name} = {_toml_value(getattr(section, sf.name))}")
        lines.append("")
    return "\n".join(lines)


def save(s: Settings, path: Path = DEFAULT_PATH) -> None:
    """Write the settings in one step (readable by the service only: the PIN hash is in it)."""
    s.validate()
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(dumps(s))
        f.flush()
        os.fsync(f.fileno())  # on the card before it replaces the old file (a power cut)
    os.replace(tmp, path)
    sync_dir(path.parent)


def sync_dir(directory: Path) -> None:
    """Make a rename in `directory` last through a power cut (POSIX; a no-op elsewhere)."""
    if os.name != "posix":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
