# SPDX-License-Identifier: GPL-3.0-only
"""What Oarlink sends to or fetches from, made from the settings and the keys beside them: for the run
(runtime.py) and for the one-off commands (tools.py)."""

from __future__ import annotations

import argparse
import importlib.util
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import settings as settings_mod
from .translate import LANGUAGE_FILE, PagesLanguage

log = logging.getLogger(__name__)


def settings_dir(args: argparse.Namespace) -> Path:
    return Path(args.config).parent


def peloton_paths(args: argparse.Namespace, s: settings_mod.Settings) -> Any:
    from .peloton import Paths

    state = Path(s.sessions.directory).parent  # /var/lib/oarlink
    return Paths(
        auth=settings_dir(args) / "peloton-auth.json",
        cache=state / "peloton-cache",
        index=state / "peloton" / "classes.json",
        sessions=Path(s.sessions.directory),
    )


def claude_reporter(
    args: argparse.Namespace,
    s: settings_mod.Settings,
    pages: Callable[[], str] = lambda: "en",
    folder: Path | None = None,  # the sessions of whom it is for (people.py), and their links
    links: Path | None = None,
) -> Any:
    """Claude's session reports, when turned on, set up and the SDK is there; else None."""
    if not (s.claude.enabled and s.sessions.save):
        return None
    # Not loaded here: that takes a Pi 3 some ten seconds, in which nothing else runs (25 Dec 2026)
    if importlib.util.find_spec("anthropic") is None:
        log.warning(
            "Claude reports are on but the Anthropic SDK is not installed (pip install 'oarlink[claude]')"
        )
        return None
    from .claude_report import KEY_FILE, ClaudeReporter
    from .uploads import IntervalsIcu

    reporter = ClaudeReporter(
        folder or Path(s.sessions.directory),
        settings_dir(args) / KEY_FILE,
        model=s.claude.model,
        effort=s.claude.effort,
        language=s.claude.language,
        goal=s.claude.goal,
        sessions_per_week=s.claude.sessions_per_week,
        intervals=IntervalsIcu((links or settings_dir(args)) / "intervals.json"),
        pages=pages,
    )
    if not reporter.configured():
        log.warning("Claude reports are on but there is no key (python -m oarlink --setup-claude)")
        return None
    log.info("Claude reports on (%s, effort %s)", s.claude.model, s.claude.effort)
    return reporter


def mqtt_output(args: argparse.Namespace, s: settings_mod.Settings) -> Any:
    from .outputs.mqtt import MqttOutput
    from .uploads import read_secret

    secret = read_secret(settings_dir(args) / "mqtt.json") or {}
    m = s.mqtt
    return MqttOutput(m.broker.strip(), m.port, m.topic, m.username, str(secret.get("password", "")), m.tls)


def destinations(args: argparse.Namespace, s: settings_mod.Settings, links: Path | None = None) -> list[Any]:
    links = links or settings_dir(args)
    from .uploads import IntervalsIcu, Strava

    out: list[Any] = []
    if s.uploads.intervals:
        out.append(IntervalsIcu(links / "intervals.json", mode=s.uploads.intervals_mode))
    if s.uploads.strava:
        out.append(Strava(links / "strava.json"))
    return out


def pages_language_of(s: settings_mod.Settings) -> PagesLanguage:
    return PagesLanguage(Path(s.sessions.directory).parent / LANGUAGE_FILE if s.sessions.save else None)
