# SPDX-License-Identifier: GPL-3.0-only
"""One run of Oarlink: everything built from the settings and the radios that are there, tied together, and
taken down again. A restart is a new run: `restart()` ends this one and the service starts afresh."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import functools
import logging
import math
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from . import known_devices, radio, radio_layout, radio_wait, raw_capture, system_files
from . import settings as settings_mod
from .app import App
from .battery import Batteries
from .live_settings import LiveSettings, ReporterSlot
from .outputs import Output, pod_copy, pulley_copy
from .outputs.bike_ble import BikePersona
from .outputs.ble import BleOutput, Persona
from .outputs.cycling_ble import CPS_ADDRESS, CSC_ADDRESS, CyclingPersona
from .outputs.ftms_ble import BIKE_ADDRESS, DEFAULT_ADDRESS, AppOrder, FtmsBikePersona, FtmsPersona
from .outputs.hr_ble import DEFAULT_ADDRESS as HR_ADDRESS
from .outputs.hr_ble import HeartRatePersona
from .outputs.pm5_ble import DEFAULT_ADDRESS as PM5_ADDRESS
from .outputs.pm5_ble import Pm5Persona
from .outputs.pulley_copy import DEFAULT_ADDRESS as COPY_ADDRESS
from .people import People, Shelf, Shelves
from .pi_health import PiHealth
from .protocols.antplus import FeState
from .protocols.ftms import Command
from .pulley import PulleyBridge
from .selfupdate import Updater
from .services import (
    claude_reporter,
    destinations,
    mqtt_output,
    pages_language_of,
    peloton_paths,
    settings_dir,
)
from .session import SessionManager
from .sources import Source, UnavailableSource
from .sources.scan import ScanHub
from .system_updates import SystemUpdates
from .threads import post
from .watchdog import Watchdog

# outputs.one_radio_profile -> the persona a radio without sets offers ("cps", "csc" and "bike"
# are all the bike, which carries whichever of them are on)
PROFILE_KINDS: dict[str, type] = {
    "ftms": FtmsPersona,
    "pm5": Pm5Persona,
    "cps": BikePersona,
    "csc": BikePersona,
    "bike": BikePersona,
}

log = logging.getLogger("oarlink")

ANT_CHECK_S = 1.0  # how often a lost ANT+ stick is looked for
IDLE_RESTART_S = 300.0  # a restart Oarlink decides on itself waits until nobody rowed for this long
ANT_BACK_CHECKS = 5  # seen this many times in a row before it counts as back

# Sessions deleted long ago are erased: first when the start is over, as a Pi that is switched off after
# each row never runs for hours. (A Pi's clock that isn't set yet is behind, so nothing goes too soon.)
TIDY_FIRST_S, TIDY_EVERY_S = 600.0, 6 * 3600.0
READ_AHEAD_IDLE_S = 30.0  # nobody rowed for this long: time to read saved sessions ahead of the pages


def _rssi(owner: Any) -> int | None:
    """The signal (dBm) a Bluetooth device had when Oarlink last connected to it or heard it."""
    link = _ble_link(owner)
    inner = getattr(owner, "inner", None) or owner
    for value in (
        getattr(link, "rssi", None),
        getattr(inner, "rssi", None),
        getattr(inner, "seen_rssi", None),
    ):
        if isinstance(value, int):
            return value
    return None


def _ble_link(owner: Any) -> Any:
    """The BleLink a Bluetooth source or the seat pod connects through, if it has one."""
    inner = getattr(owner, "inner", None) or owner
    link = getattr(inner, "link", None) or getattr(inner, "_link", None)
    return link if hasattr(link, "address_type") else None


# A dongle plugged in while something for the apps had no place restarts Oarlink after this long
# without a stroke, so nobody loses their apps mid-row.
QUIET_FOR_NEW_DONGLE_S = 60.0


class Runtime:
    """Builds and runs one configuration; `restart()` ends it so the service starts afresh."""

    def __init__(
        self, args: argparse.Namespace, s: settings_mod.Settings, settings_problem: str | None = None
    ) -> None:
        self.args = args
        self.settings = s
        self.sessions_dir = Path(s.sessions.directory)  # the first person's (people.py)
        self.with_web = s.web.enabled and not args.no_web
        self.settings_problem = settings_problem  # the settings file was unusable (settings.load_or_recover)
        self.problems: list[str] = []  # what went wrong while building this run; the pages show it
        # the sensors' batteries: the page, the findings, MQTT; kept next to the sessions over restarts
        self.batteries = Batteries(path=self.state_dir / "batteries.json" if s.sessions.save else None)
        self.restart_requested = False
        self.task: asyncio.Task[Any] | None = None
        self.app: App | None = None
        self.bridge: PulleyBridge | None = None  # SmartRow pulley <-> its copy for the SmartRow app
        self._lost_tasks: set[asyncio.Task[None]] = set()  # restarts after an apps radio went away
        # What _run makes, in this order; None (or empty) until then, or when it is off
        self.adapters: list[radio.Adapter] = []
        self.late_radios: set[str] = set()  # there in the last run, not yet now (radio_wait.py)
        self.web: Any = None  # web.WebServer
        self.plan: radio.Plan
        self.hubs: dict[str, ScanHub] = {}
        self.use_ble = False
        self.people: People
        self.source: Source
        self.session: SessionManager | None = None
        self.outputs: list[Output] = []
        self.background: list[Callable[[], Coroutine[Any, Any, None]]] = []  # jobs beside the source
        self.pod_bridge: PulleyBridge | None = None  # the seat pod <-> its copy for its own app
        self.known: known_devices.KnownDevices
        self.ble_strap: Any = None  # the Bluetooth strap, for its signal on the Devices page
        self.stick: Any = None  # antstick.AntStick
        self.coach: Any = None  # outputs.coach.CoachOutput
        self.writers: list[Any] = []  # of the readings saved beside a session
        self.recorder: Any = None  # recording.Recorder
        self.shelves: Shelves | None = None
        self.keep_raw = False
        self.handle: Any = None  # handle.HandleSensor
        self.health: PiHealth
        self.system_updates: SystemUpdates
        self.updater: Updater | None = None
        self.pages_language = pages_language_of(s)
        self._report_tasks: set[asyncio.Task[Any]] = set()

    def restart(self) -> None:
        self.restart_requested = True
        if self.task is not None:
            self.task.cancel()

    def take_radios(self, adapters: Any) -> None:
        """Take the apps' radios from BlueZ. One that has gone since the radios were picked is
        lost like one that stops answering: start afresh without it (20 Dec 2026: a dongle pulled
        while Oarlink restarted left the rowing apps off until the next restart)."""
        for adapter in adapters:
            if radio.release(adapter):
                continue
            if not any(a.mac and a.mac == adapter.mac for a in radio.list_adapters()):
                log.warning("%s (%s) is gone since the radios were picked", adapter.name, adapter.mac)
                self.radio_lost(adapter)

    def radio_lost(self, adapter: radio.Adapter, wait_s: float = 15.0) -> None:
        """An apps radio stopped answering. A dongle that hangs is reset by the kernel and comes
        back under another hciN (15 Dec 2026: hci1 became hci2), so wait for its MAC to show up
        again and start afresh, which picks the radios anew. Without this the apps stayed off until
        someone restarted Oarlink."""
        if self.restart_requested or self._lost_tasks:
            return

        async def restart_when_back() -> None:
            loop = asyncio.get_running_loop()
            end = loop.time() + wait_s
            await asyncio.sleep(1.0)
            while loop.time() < end:
                if any(a.mac and a.mac == adapter.mac for a in radio.list_adapters()):
                    break
                await asyncio.sleep(1.0)
            else:
                log.warning("%s (%s) did not come back; restarting without it", adapter.name, adapter.mac)
            log.warning("Restarting to pick the radios anew after losing %s", adapter.name)
            self.restart()

        task = asyncio.get_running_loop().create_task(restart_when_back())
        self._lost_tasks.add(task)
        task.add_done_callback(self._lost_tasks.discard)

    async def remember_devices(
        self, known: Any, source: Any, coach: Callable[[], Any], every_s: float = 5.0
    ) -> None:
        """Keep the rower and the seat pod in use in My devices (the strap keeps itself): looked at
        every few seconds, so no source needs to know about it."""
        while True:
            await asyncio.sleep(every_s)
            for role, owner in (("rower", source), ("seat_pod", getattr(coach(), "pod", None))):
                link = _ble_link(owner)
                if link is not None and link.connected and link.address:
                    known.remember(role, link.address, link.device_name, link.address_type)

    async def watch_dongles(
        self, adapters: list[radio.Adapter], quiet_s: Callable[[], float], every_s: float = 10.0
    ) -> None:
        """Something for the apps had no place: start afresh when another dongle is plugged in, which
        places the apps anew (radio_layout.place), but not while someone rows (quiet_s: seconds
        since the last stroke; a restart waits for QUIET_FOR_NEW_DONGLE_S of it)."""
        known = {a.mac for a in adapters if a.mac}
        new: radio.Adapter | None = None
        while True:
            await asyncio.sleep(every_s)
            if new is None:
                now = await asyncio.to_thread(radio.list_adapters)
                found = [a for a in now if a.usb and a.mac not in known]
                if not found:
                    continue
                new = found[0]
                log.info("A dongle was plugged in (%s); placing the apps anew when nobody rows", new.mac)
            if quiet_s() >= QUIET_FOR_NEW_DONGLE_S:
                log.warning("Restarting to place the apps on the new dongle %s", new.mac)
                self.restart()
                return

    def ant_lost(self, loop: asyncio.AbstractEventLoop, wait_s: float = 600.0) -> None:
        """The ANT+ stick left the USB bus (AntStick.on_lost, from a thread): restart once it is back,
        which opens it afresh. A stick that stays away leaves ANT+ off, with the problem on the page."""

        async def restart_when_back() -> None:
            from .antstick import stick_present

            end = loop.time() + wait_s
            await asyncio.sleep(2.0)
            # The stick must stay on the bus for ANT_BACK_CHECKS checks in a row: pulling it out
            # bounces, and on 16 December 2026 a restart in the second it was briefly seen found
            # it gone again, so Oarlink ran without ANT+ after it was put back.
            present = 0
            while loop.time() < end:
                present = present + 1 if await asyncio.to_thread(stick_present) else 0
                if present >= ANT_BACK_CHECKS:
                    log.warning("The ANT+ stick is back; restarting to open it again")
                    self.restart()
                    return
                await asyncio.sleep(ANT_CHECK_S)
            log.warning("The ANT+ stick did not come back within %.0f s; ANT+ stays off", wait_s)

        def start() -> None:
            if self.restart_requested or self._lost_tasks:
                return
            task = loop.create_task(restart_when_back())
            self._lost_tasks.add(task)
            task.add_done_callback(self._lost_tasks.discard)

        post(loop, start)

    def own_addresses(self) -> set[str]:
        return {
            DEFAULT_ADDRESS,
            COPY_ADDRESS,
            PM5_ADDRESS,
            CPS_ADDRESS,
            CSC_ADDRESS,
            BIKE_ADDRESS,
            pod_copy.DEFAULT_ADDRESS,
            HR_ADDRESS,
        }

    def rower_address(self) -> str | None:
        src: Any = self.app.source if self.app else None
        inner = getattr(src, "inner", None) or src
        link = getattr(inner, "link", None)
        address = getattr(link, "address", None) or getattr(inner, "address", None)
        return str(address) if address else None

    def build_source(
        self, plan: radio.Plan, hub: Any, idle_s: Any, may_switch: Any = lambda: False
    ) -> Source:
        args, s = self.args, self.settings
        kind = args.source or s.source.kind
        address = s.source.rower_address or None
        rower_radio = plan.source("rower")
        central = rower_radio.name if rower_radio else None

        def make(kind: str, address: str | None) -> Source:
            if kind == "flywheel":
                from .flywheel.profiles import parse_settings, rower_settings
                from .sources.flywheel_gpio import FlywheelSource

                fw = s.flywheel
                return FlywheelSource(
                    rower_settings(fw.profile, parse_settings(fw.rower_settings)),
                    chip=fw.gpio_chip,
                    pin=fw.gpio_pin,
                    flank=fw.flank,
                    debounce_us=fw.debounce_us,
                    profile=fw.profile,
                    capture=Path(fw.capture) if fw.capture else None,
                )
            if kind == "waterrower_a1":
                from .sources.waterrower_a1 import WaterRowerA1Source

                fw = s.flywheel
                return WaterRowerA1Source(
                    chip=fw.gpio_chip,
                    pin=fw.gpio_pin,
                    flank=fw.flank,
                    debounce_us=fw.debounce_us,
                    capture=Path(fw.capture) if fw.capture else None,
                )
            if kind == "pm_usb":
                from .sources.pm_usb import PmUsbSource

                return PmUsbSource()
            if kind == "kettler":
                from .sources.kettler_rfcomm import KettlerSource

                return KettlerSource(s.source.rower_address.strip(), s.source.rfcomm_channel)
            if kind == "nordictrack":
                from .sources.nordictrack_ifit import NordicTrackSource

                return NordicTrackSource(s.source.rower_address)
            if kind == "s4":
                from .sources.s4_usb import S4Source

                return S4Source(capture=args.s4_capture)
            if kind == "fdf":
                from .sources.fdf_usb import FdfSource

                return FdfSource()
            if central is None:
                raise RuntimeError(f"a {kind} rower needs a second Bluetooth radio (USB dongle)")
            if kind in settings_mod.BRAND_KINDS:
                from .rowers import by_id
                from .sources.brand_ble import BrandRowerSource

                chosen = None if kind == "ble_rower" else [by_id(kind)]
                return BrandRowerSource(
                    central, hub=hub, address=address, exclude=self.own_addresses, protocols=chosen
                )
            if kind == "pm5":
                from .sources.pm5_ble import Pm5Source

                return Pm5Source(central, hub=hub, address=address, exclude=self.own_addresses)
            if kind in ("ftms", "commodule"):
                from .sources.ftms_ble import FtmsSource

                return FtmsSource(central, hub=hub, address=address, exclude=self.own_addresses)
            from .sources.smartrow_ble import SmartRowSource

            return SmartRowSource(
                central,
                address=address,
                exclude_addresses=tuple(self.own_addresses()),
                idle_s=idle_s,
                hub=hub,
                bridge=self.bridge,
            )

        if kind == "replay":
            from .sources.replay import ReplaySource

            name = args.replay.name.lower()
            replay_kind = args.replay_kind or (
                "smartrow" if "smartrow" in name else "s4" if "s4" in name else "ftms"
            )
            if replay_kind == "flywheel":
                from .flywheel.profiles import parse_settings, rower_settings

                fw = s.flywheel
                return ReplaySource(
                    "flywheel",
                    args.replay,
                    speed=args.speed,
                    loop=args.loop,
                    rower_settings=rower_settings(fw.profile, parse_settings(fw.rower_settings)),
                )
            return ReplaySource(replay_kind, args.replay, speed=args.speed, loop=args.loop)
        if kind != "auto":
            return make(kind, address)
        from .sources.auto import AutoSource
        from .sources.s4_usb import find_port

        async def s4_present() -> bool:
            return await asyncio.to_thread(find_port) is not None

        async def pm_usb_present() -> bool:
            from .sources.pm_usb import find_pm

            return await asyncio.to_thread(find_pm) is not None

        return AutoSource(
            make,
            hub,
            s4_present,
            exclude=self.own_addresses,
            may_switch=may_switch,
            pm_usb_present=pm_usb_present,
        )

    async def run(self) -> None:
        self.task = asyncio.current_task()
        loop = asyncio.get_running_loop()
        dog = asyncio.create_task(
            Watchdog(
                last_tick=lambda: self.app.last_tick if self.app is not None else None,
                idle=lambda: not self._has_rowed() or self._idle_s() > IDLE_RESTART_S,
                restart=self.restart,
                clock=loop.time,
            ).run()
        )
        try:
            await self._run()
        finally:
            dog.cancel()

    async def _run(self) -> None:
        """Each part in its turn: what comes later uses what came before."""
        self.late_radios = await radio_wait.wait(self.state_dir)
        lay = self._choose_radios()
        self.people = People(self.sessions_dir, settings_dir(self.args), self.settings.people.current)
        self.settings = self.people.at_start(self.settings)
        self._make_bridges(lay)  # before the rower, which is read through one
        self._make_session()
        self._make_ble_outputs(lay)
        self._make_known_devices()
        self._make_strap_and_motion_sensor()
        await self._make_ant()
        if self.settings.mqtt.enabled:
            mqtt = mqtt_output(self.args, self.settings)
            mqtt.batteries = self.batteries.all
            self.outputs.append(mqtt)
        self._make_coach()
        self._make_recorder()
        self._use_pause(self.settings.sessions.pause_min * 60.0)
        self._keep_raw_data()
        self._make_handle()
        self._make_peloton()
        self._make_watchers(lay)
        self.app = App(
            self.source,
            self.outputs,
            session=self.session,
            status_path=self.args.status_file,
            background=self.background,
        )
        web_server = await self._start_web() if self.with_web else None
        await self._run_app(web_server)

    @property
    def state_dir(self) -> Path:
        """/var/lib/oarlink: what is kept beside the sessions."""
        return self.sessions_dir.parent

    @property
    def replays(self) -> bool:
        """A recording played back is no rowing: no Claude report (it costs), no uploads (uploads.py
        skips such sessions too, also after a switch back to the rower)."""
        return (self.args.source or self.settings.source.kind) == "replay"

    # ------------------------------------------------------------------ radios

    def _choose_radios(self) -> radio_layout.Layout:
        s = self.settings
        self.adapters = adapters = radio.list_adapters()
        log.info(
            "Bluetooth adapters: %s",
            ", ".join(f"{a.name}={a.mac or '?'} ({'usb' if a.usb else 'built-in'})" for a in adapters)
            or "none",
        )
        kind = self.args.source or s.source.kind
        try:
            lay = radio_layout.layout(s, adapters, kind)
        except RuntimeError as exc:
            # A radio named in the settings that isn't there (a dongle unplugged, another Pi) ended
            # Oarlink at every start before the 13 Dec 2026 review, web page and all.
            log.error("%s: choosing the radios automatically", exc)
            self.problems.append(
                f"The [radio] settings don't fit the radios on this Pi ({exc}); "
                "they were chosen automatically. Fix [radio] in settings.toml."
            )
            lay = radio_layout.layout(
                dataclasses.replace(s, radio=settings_mod.RadioSettings()), adapters, kind
            )
        self.plan = plan = lay.plan
        self.hubs = {a.name: ScanHub(a.name) for a in plan.source_radios}  # one scanner per radio that reads
        self.use_ble = plan.peripheral is not None and any(keys for _, keys in lay.groups)
        log.info(
            "Radios: rower and strap on %s, apps on %s%s%s%s",
            plan.central.name if plan.central else "none",
            plan.peripheral.name if plan.peripheral else "none",
            f", cycling profiles on {plan.second.name}" if plan.second else "",
            "".join(f", {role} on {a.name}" for role, a in plan.sources.items()),
            " (one radio: the apps' radio reads the sources too)" if plan.shared else "",
        )
        for key in lay.unplaced:
            label = radio_layout.LABELS[key]
            log.warning("No place on the Bluetooth radios for the %s", label)
            self.problems.append(
                f"No place left on the Bluetooth dongles for the {label}: turn off something you "
                "don't use in Settings, or plug in another dongle."
            )
        return lay

    def _hub_for(self, role: str) -> Any:
        a = self.plan.source(role)
        return self.hubs.get(a.name) if a is not None else None

    # ------------------------------------------------------------------ the rower and the session

    def _make_session(self) -> None:
        try:
            self.source = self.build_source(
                self.plan, self._hub_for("rower"), self._idle_s, lambda: not self._has_rowed()
            )
        except RuntimeError as exc:
            log.error("%s; change the rower on the web page", exc)
            self.source = UnavailableSource(str(exc))
        self.session = SessionManager(self.source.capabilities)

    def _has_rowed(self) -> bool:
        return self.session is not None and self.session.has_rowed

    def _idle_s(self) -> float:
        return self.session.idle_s(asyncio.get_running_loop().time()) if self.session is not None else 0.0

    def _on_command(self, command: Command) -> None:
        if self.app is not None:
            self.app.handle_command(command)

    def _on_heart_rate(self, bpm: int, time: float, src: str) -> None:
        if self.app is not None:
            self.app.heart_rate(bpm, time, src)

    def _on_temperature(self, celsius: float, time: float) -> None:
        if self.app is not None:
            self.app.temperature(celsius, time)

    # ------------------------------------------------------------------ Bluetooth for the apps

    def _personas(self) -> dict[str, Persona]:
        o, session = self.settings.outputs, self.session
        assert session is not None
        made: dict[str, Persona] = {}
        ftms_apps = AppOrder()
        if o.ftms:
            made["ftms"] = FtmsPersona(
                name=o.name,
                on_command=self._on_command,
                capabilities=lambda: session.capabilities,
                apps=ftms_apps,
            )
        if o.pm5:
            clock = asyncio.get_running_loop().time
            made["pm5"] = Pm5Persona(on_heart_rate=lambda bpm: self._on_heart_rate(bpm, clock(), "pm5_app"))
        # One bike with FTMS, CPS and CSC as they are on (bike_ble.py: one identity for watches
        # that pair, and one device in Zwift's lists)
        if o.cps or o.csc or o.ftms_bike:
            made["bike"] = BikePersona(
                o.name,
                ftms_bike=FtmsBikePersona(
                    name=o.name,
                    on_command=self._on_command,
                    capabilities=lambda: session.capabilities,
                    apps=ftms_apps,
                )
                if o.ftms_bike
                else None,
                cps=CyclingPersona(True, o.name, wheel_mm=o.wheel_mm) if o.cps else None,
                csc=CyclingPersona(False, o.name, wheel_mm=o.wheel_mm) if o.csc else None,
            )
        # The heart rate as a sensor of its own, for apps that take it only from one (CityRow Go):
        # with the cycling profiles, so on a second dongle it leaves the rowing apps their room
        if o.heart_rate_sensor:
            made["hr_sensor"] = HeartRatePersona(o.name)
        return made

    def _make_bridges(self, lay: radio_layout.Layout) -> None:
        s, o = self.settings, self.settings.outputs
        placed = {k for _, keys in lay.groups for k in keys}
        smartrow = (self.args.source or s.source.kind) in ("auto", "smartrow")
        if self.use_ble and o.smartrow_copy and smartrow and "smartrow_copy" in placed:
            self.bridge = PulleyBridge()
        if self.use_ble and o.seat_pod_copy and s.coach.seat_sensor == "pod" and "pod_copy" in placed:
            self.pod_bridge = PulleyBridge()

    def _make_ble_outputs(self, lay: radio_layout.Layout) -> None:
        if not self.use_ble:
            return
        plan, o = self.plan, self.settings.outputs
        made = self._personas()
        # radio_layout places them on the dongles with room; the copies are offered below on
        # the radio radio_layout put them on. A radio without sets offers only the first: the one the
        # settings choose
        profile = PROFILE_KINDS[o.one_radio_profile]
        for n, (adapter, keys) in enumerate(lay.groups):
            group = [made[k] for k in keys if k in made]
            group.sort(key=lambda p: not isinstance(p, profile))
            ble = BleOutput(
                group,
                transport=f"hci-socket:{adapter.index}",
                keys_file=str(
                    self.state_dir / ("bluetooth-keys.json" if n == 0 else "bluetooth-keys-2.json")
                ),
                on_lost=functools.partial(self.radio_lost, adapter),
            )
            if plan.shared and adapter is plan.peripheral:
                from .sources import ble_backend

                ble_backend.share(adapter.name, ble)  # the sources are read through its Bumble device
            if self.bridge is not None and "smartrow_copy" in keys:
                pulley_copy.offer(ble, self.bridge)
            if self.pod_bridge is not None and "pod_copy" in keys:
                pod_copy.offer(ble, self.pod_bridge)
            self.outputs.append(ble)

    # ------------------------------------------------------------------ sensors

    def _make_known_devices(self) -> None:
        # My devices (Devices page): the rower, straps and seat pods used, kept beside the sessions
        path = self.state_dir / known_devices.FILE if self.settings.sessions.save else None
        self.known = known_devices.KnownDevices(path)
        known_devices.ACTIVE = self.known  # searches for a rower or seat pod prefer what it knows

    def _not_a_sensor(self) -> set[str]:
        rower = self.rower_address()
        return self.own_addresses() | ({rower} if rower else set())

    def _make_strap_and_motion_sensor(self) -> None:
        s, hub, on_radio = self.settings, self._hub_for("strap"), self.plan.source("strap")
        if hub is None or on_radio is None:
            return
        if s.heart_rate.ble_strap:
            from .sources.heartrate_ble import HeartRateStrap

            session = self.session
            assert session is not None
            self.ble_strap = HeartRateStrap(
                on_radio.name,
                self._on_heart_rate,
                hub=hub,
                address=s.heart_rate.strap_address or None,
                exclude=self._not_a_sensor,
                on_rr=lambda rr: self.recorder.add_rr(rr) if self.recorder is not None else None,
                quiet=lambda: session.hr_source not in (None, "ble_strap"),
                hold=lambda: not s.heart_rate.ble_beside_ant and session.hr_source == "ant_strap",
                on_battery=lambda name, pct: self.batteries.report(name, pct),
                memory=self.known,
            )
            self.background.append(self.ble_strap.run)
        if s.witmotion.enabled:
            # on the radio that reads the strap: on testdag 5 it carried the WitMotion at 50 Hz
            # beside the SmartRow and the pod
            from .sources.witmotion_ble import WitMotion

            witmotion = WitMotion(
                on_radio.name,
                hub,
                address=s.witmotion.address or None,
                exclude=self._not_a_sensor,
                on_battery=lambda pct: self.batteries.report("Motion sensor", pct),
            )
            self.background.append(witmotion.run)

    async def _make_ant(self) -> None:
        s = self.settings
        if not (s.outputs.ant or s.heart_rate.ant_strap or s.temperature.ant):
            return
        from .antstick import AntStick, stick_present

        loop = asyncio.get_running_loop()
        stick = AntStick(on_lost=functools.partial(self.ant_lost, loop))
        try:
            await asyncio.to_thread(stick.open)
        except Exception as exc:
            log.warning("No ANT+: %s", exc)
            # No stick on the bus (yet): start ANT+ when one is put in. A stick that is there
            # but fails to open is not watched, or Oarlink would restart over and over.
            if not await asyncio.to_thread(stick_present):
                log.info("Oarlink starts ANT+ when a stick is put in")
                self.ant_lost(loop, wait_s=math.inf)
            return
        self.stick = stick
        if s.outputs.ant:
            from .outputs.ant import AntOutput

            self.outputs.append(AntOutput(stick, device_number=s.outputs.ant_device_number or None))
        if s.heart_rate.ant_strap:
            from .sources.heartrate_ant import AntHeartRateStrap

            strap = AntHeartRateStrap(stick, self._on_heart_rate, device_number=s.heart_rate.ant_strap_number)
            strap.on_battery = lambda pct, status: self.batteries.report(
                f"ANT+ strap {strap.found}" if strap.found else "ANT+ strap", pct, status
            )  # with its number: a strap heard over Bluetooth too is then seen to be the same one
            strap.start()
        if s.temperature.ant:
            from .sources.temperature_ant import AntTemperature

            AntTemperature(
                stick,
                self._on_temperature,
                device_number=s.temperature.sensor_number,
                on_battery=lambda status: self.batteries.report("Temperature sensor", None, status),
            ).start()
        stick.start()

    # ------------------------------------------------------------------ the coach and the saved sessions

    def _intervals(self) -> Any:
        """intervals.icu of who rows now, for the coach's numbers."""
        try:
            from .uploads import IntervalsIcu
        except ImportError:  # no aiohttp (the web extra): no settings from intervals.icu
            return None
        return IntervalsIcu(self.people.secrets() / "intervals.json")

    def _make_coach(self) -> None:
        s = self.settings
        if not s.coach.enabled:
            return
        from .outputs.coach import CoachOutput

        pod_radio = self.plan.source("seat_pod")
        self.coach = coach = CoachOutput(
            s.coach.ftp_w,
            s.coach.sensitivity,
            w_prime_j=s.coach.w_prime_j,
            max_hr=s.coach.max_hr,
            weight_kg=s.coach.weight_kg,
            hr_zones=s.coach.hr_zones,
            sessions_dir=self.people.folder() if s.sessions.save else None,
            workouts_dir=s.coach.workouts,
            seat_sensor=s.coach.seat_sensor,
            seat_pod=(
                pod_radio.name if pod_radio else None,
                self._hub_for("seat_pod"),
                s.coach.seat_pod_address,
                self.own_addresses,
            ),
            technique_level=s.coach.technique_level,
            pod_beside=s.coach.pod_beside,
            raw_data=s.sessions.raw_data,
            intervals=self._intervals(),
            current_session=lambda: self.recorder.current() if self.recorder is not None else None,
            battery_notes=self.batteries.notes,
        )
        if coach.pod is not None:
            coach.pod.on_battery = lambda pct: self.batteries.report("Seat pod", pct)
        if self.pod_bridge is not None and hasattr(coach.seat, "use_copy"):
            coach.seat.use_copy(self.pod_bridge, self.state_dir / "seat-pod-gatt.json")
        self.writers += [w for w in (coach.seat_writer, *coach.pod_writers) if w is not None]
        self.outputs.append(coach)

    def _make_shelf(self, person: str) -> Shelf:
        from .uploads import Uploader

        people, args = self.people, self.args
        mine = people.settings_of(person, self.settings)
        folder, links = people.folder(person), people.secrets(person)
        reporter = ReporterSlot(
            lambda new: claude_reporter(args, new, lambda: self.pages_language.code, folder, links)
        )
        reporter.use(mine)
        uploader = Uploader(
            folder,
            destinations(args, mine, links),
            prepare=reporter.ensure,
            language=lambda: self.pages_language.code,
        )
        return Shelf(folder, uploader, reporter, lambda new: destinations(args, new, links))

    def _make_recorder(self) -> None:
        if not self.settings.sessions.save:
            return
        from .recording import Recorder

        if not self.replays:
            # there also with nothing to do yet: Settings can turn the uploads on (live_settings.py)
            self.shelves = Shelves(self.people, self._make_shelf)
            self.background.append(self.shelves.run)
        self.recorder = Recorder(
            self.people.folder(),
            source_name=lambda: self.source.name,
            on_saved=self._on_saved,
            uploads_status=lambda: self.shelves.now.uploader.status() if self.shelves else {},
            coach_summary=self.coach.summary if self.coach is not None else None,
            coach_snapshot=self.coach.snapshot if self.coach is not None else None,
            place=self._place_session,
            others=lambda: [self.people.folder(p) for p in self.people.ids()],
        )
        self.outputs.append(self.recorder)
        self.background += [self._tidy_people, self._read_ahead]

    async def _tidy_people(self) -> None:
        await asyncio.sleep(TIDY_FIRST_S)
        while True:
            await asyncio.to_thread(self.people.tidy)
            await asyncio.sleep(TIDY_EVERY_S)

    async def _read_ahead(self) -> None:
        """The web server's look at the saved sessions, while nobody rows."""

        def resting() -> bool:
            row = self.recorder is not None and self.recorder.id is not None
            return not row and (not self._has_rowed() or self._idle_s() > READ_AHEAD_IDLE_S)

        if self.web is not None:
            await self.web.read_ahead(resting)

    def _place_session(self) -> Path:
        """A session begins: the folder of who rows, for it and for all that is written beside it."""
        folder = self.people.folder()
        for writer in self.writers:
            writer.directory = folder
        return folder

    def _on_saved(self, session_id: str) -> None:
        if self.shelves is None or self.recorder is None:
            self.people.session_over()
            return
        shelf = self.shelves.saved(session_id, self.recorder.directory)
        if shelf.uploader.sends():
            shelf.uploader.saved(session_id)  # the uploads write the report first
        elif shelf.reporter.current is not None:  # no uploads: the report for the session page
            task = asyncio.get_running_loop().create_task(shelf.reporter.ensure(session_id))
            self._report_tasks.add(task)
            task.add_done_callback(self._report_tasks.discard)

    def _use_pause(self, seconds: float) -> None:
        """How long a pause may last before the session is over: the same for whoever ends one."""
        if self.recorder is not None:
            self.recorder.end_after_s = seconds
        if self.coach is not None:
            self.coach.coach.new_session_s = seconds
        for output in self.outputs:
            if isinstance(state := getattr(output, "fe_state", None), FeState):
                state.finished_after_s = seconds

    def _follow_person(self, person: str) -> None:
        """Someone else rows (people.py): the coach goes by their strokes and links from now on."""
        if person == self.people.current:
            return
        log.info("Person %s rows now", person)
        self.people.current = person
        if self.coach is not None and self.settings.sessions.save:
            self.coach.use_person(self.people.folder(), self._intervals())

    def _keep_raw_data(self) -> None:
        self.keep_raw = self.recorder is not None and self.settings.sessions.raw_data
        raw_capture.use(self.keep_raw)
        if not self.keep_raw:
            return
        # the raw messages of the pulley and the pod beside each session (raw_capture.py)
        self._write_beside(
            *(
                raw_capture.RawWriter(str(self.people.folder()), kept, suffix)
                for suffix, kept in raw_capture.SUFFIXES.items()
            )
        )

    def _write_beside(self, *writers: Any) -> None:
        """Readings saved beside the session being rowed, once a second."""
        self.writers += writers

        async def save() -> None:
            while True:
                for w in writers:
                    current = self.recorder.current() if self.recorder is not None else None
                    await asyncio.to_thread(w.update, current)
                await asyncio.sleep(1.0)

        self.background.append(save)

    def _make_handle(self) -> None:
        s = self.settings
        if not (s.handle.enabled and self.with_web):
            return
        from .handle import HandleSensor, HandleWriter, phyphox_loop

        self.handle = handle = HandleSensor()
        if self.coach is not None:
            handle.easy = self.coach.easy_now
            if self.coach.seat is not None:
                handle.seat = self.coach.seat_window
        if s.handle.phyphox != "off":
            self.background.append(lambda: phyphox_loop(handle, s.handle.phyphox))
        if self.recorder is not None:
            self.recorder.phone_rhythm = handle.summary
            if self.keep_raw:
                self._write_beside(HandleWriter(str(self.people.folder()), handle))

    # ------------------------------------------------------------------ the rest, beside it all

    def _make_peloton(self) -> None:
        if not self.settings.peloton.enabled:
            return
        from .peloton import PelotonJobs
        from .uploads import IntervalsIcu

        calendar = (
            IntervalsIcu(settings_dir(self.args) / "intervals.json")
            if self.settings.peloton.calendar
            else None
        )
        paths = peloton_paths(self.args, self.settings)
        self.background.append(PelotonJobs(paths, calendar=calendar).run)

    def _make_watchers(self, lay: radio_layout.Layout) -> None:
        self.health = PiHealth(self.state_dir)
        self.background.append(self.health.run)
        self.system_updates = SystemUpdates(state=self.state_dir)
        if self.with_web:
            old_files = system_files.outdated()
            if old_files:
                self.problems.append(system_files.PROBLEM)
            self.updater = Updater(self.state_dir, system_files=old_files)
            self.background.append(self.updater.run)
        if (lay.unplaced and self.use_ble) or self.late_radios:
            self.background.append(
                lambda: self.watch_dongles(
                    self.adapters, lambda: self._idle_s() if self._has_rowed() else math.inf
                )
            )
        self.background.append(lambda: self.remember_devices(self.known, self.source, lambda: self.coach))

    def _all_problems(self) -> list[str]:
        """For the pages' alerts."""
        out = [*self.problems]
        for owner in (self.source, getattr(self.coach, "pod", None)):
            if found := getattr(owner, "problem", None):
                out.append(found)
        out += self.health.problems()
        out += self.system_updates.problems()
        if self.shelves is not None:
            out += self.shelves.now.uploader.problems()
        stick = self.stick
        if stick is not None and stick.error is not None:
            out.append(
                "The ANT+ stick was removed or reset; Oarlink restarts as soon as it is back."
                if stick.lost
                else f"The ANT+ stick stopped ({stick.error}); ANT+ is off till Oarlink restarts."
            )
        return out

    def _page_status(self) -> dict[str, Any]:
        assert self.app is not None
        claude = self._claude()
        return {
            **self.app.status_dict(),
            "pi": self.health.status(),
            "system_updates": self.system_updates.status(),
            **({"claude": claude.status()} if claude is not None else {}),
        }

    def _claude(self) -> Any:
        return self.shelves.now.reporter.current if self.shelves is not None else None

    def _send_again(self, session_id: str) -> list[str]:
        return self.shelves.now.uploader.again(session_id) if self.shelves is not None else []

    async def _start_web(self) -> Any:
        from .session_control import SessionControl
        from .web import WebServer

        s, coach = self.settings, self.coach
        control = None
        if self.recorder is not None:
            control = SessionControl(self.recorder, coach.new_session if coach is not None else None)
        live = LiveSettings(
            coach,
            shelf=(lambda: self.shelves.now if self.shelves is not None else None),
            pause=self._use_pause,
            person=self._follow_person,
        )
        server = WebServer(
            self._page_status,
            s,
            self.args.config,
            self.restart,
            coach=coach.page_state if coach is not None else None,
            sessions_dir=self.sessions_dir if s.sessions.save else None,
            session_control=control,
            handle=self.handle,
            claude=self._claude,
            apply_live=live,
            settings_problem=self.settings_problem,
            batteries=self.batteries.all,
            updater=self.updater,
            switch_system_updates=self.system_updates.switch,
            peloton_index=peloton_paths(self.args, s).index if s.peloton.enabled else None,
            known=self.known,
            language_seen=self.pages_language.seen,
            send_again=self._send_again if self.shelves is not None else None,
            signals=lambda: {
                "rower": _rssi(self.source),
                "strap": _rssi(self.ble_strap),
                "seat_pod": _rssi(coach.pod if coach is not None else None),
            },
            problems=self._all_problems,
            people=self.people if s.sessions.save else None,
        )
        try:
            self.web = server
            await server.start(s.web.port, https_port=s.handle.https_port, tls_dir=self.state_dir / "tls")
        except OSError as exc:
            log.warning("No web page on port %d: %s", s.web.port, exc)
            return None
        return server

    async def _run_app(self, web_server: Any) -> None:
        assert self.app is not None
        if self.use_ble:
            if not self.plan.shared:
                from .sources.stale_links import release

                await release(self.known.addresses())  # links a killed Oarlink left behind
            self.take_radios(self.plan.peripherals)
        try:
            await self.app.run()
        except asyncio.CancelledError:
            log.info("Restarting" if self.restart_requested else "Stopping")
        finally:
            if web_server is not None:
                await web_server.stop()
            if self.stick is not None:
                await asyncio.to_thread(self.stick.stop)
            if self.use_ble:
                for adapter in self.plan.peripherals:
                    radio.give_back(adapter)
