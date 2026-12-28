# Contributing to Oarlink

Thanks for helping. Oarlink is meant for every rower, and most rowers, apps and watches are not in the author's home: a report from yours is often the most useful contribution.

## Reporting

- **Something doesn't work**: [open a bug report](https://github.com/oarlink/oarlink/issues/new?template=bug-report.yml).
- **You tried Oarlink with a rower, app, watch or sensor**, working or not: [open a hardware report](https://github.com/oarlink/oarlink/issues/new?template=hardware-report.yml). See [Rowers, tried and untried](docs/rowers.md#tried-and-untried) for what helps most.
- **A security problem**: not in an issue; see [SECURITY.md](SECURITY.md).

Add the log from `journalctl -u oarlink` around the moment it went wrong, and the version (Settings, Oarlink and the Pi, or `python -m oarlink --version`). Leave out keys, tokens and your PIN.

## Setting up

```sh
git clone https://github.com/oarlink/oarlink.git
cd oarlink
python -m venv .venv
.venv/bin/pip install -e .[ble,ant,s4,web,claude,dev]
```

The extras: `ble`, `ant`, `s4`, `web` and `claude` (the installer takes all of them), and `dev` for the tests and checks. Most of Oarlink runs without a Pi: a recording replays as a rower (`--source replay --replay FILE`), and the web page runs on a laptop.

## Before a pull request

Run what the CI runs:

```sh
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy
.venv/bin/pytest -q
```

The tests of the pages in a real browser (`tests/test_browser.py`: a phone, a tablet and a computer, with [axe](https://github.com/dequelabs/axe-core) for WCAG 2.2 AA) are skipped without the extra `browser`: `pip install -e .[browser]`, and `playwright install chromium` if you have no Chrome or Edge.

- Add a test for what you change. A test that would have failed before the change is best.
- Keep one change per pull request, with a description of what it changes and why, and how you tried it (on which rower or recording).
- Code that comes from another project: say where from, keep its licence terms, and add it to [NOTICE.md](NOTICE.md).
- Comments and docs explain why, in plain English.

## Languages

The pages are written in English. In another language, `web/lang.js` puts the translation from `web/lang/<code>.json` in its place, in the browser: page text, the coach's sentences, chart labels and the spoken cues. The English text is the key, with `{0}` for what is filled in and `<0>...</0>` for a tag inside a sentence. A sentence without a translation stays English as a whole.

- **A new or changed text on a page** needs its line in each file in `web/lang/`. `python tests/lang_keys.py --fill` puts what is missing there with an empty translation, and the tests fail until it is filled in. Can't write the language? Say so in the pull request.
- **A new language** is one file, and nothing else in the code:
  1. `python tests/lang_keys.py --new fr Français fr-FR` makes `web/lang/fr.json` with every text the pages can show, still empty. Check `decimal` and `thousands`, and give the language's own words under `terms`: Claude writes its report with them.
  2. Translate the values. An empty one shows the English, so you can look at the pages along the way: the language is in the list at once.
  3. `python -m pytest tests/test_lang.py tests/test_browser.py` checks it as it does the others: nothing missing, each hole and tag in place, no English left in what the coach says, and every page on a phone, a tablet and a computer.
  4. Name it in the README and in `docs/settings.md`.
- `{1?a:b}` in a translation gives `a` when hole 1 has something in it, and `b` when it is empty: `{0} ha{1?len:al}` for `{0} stroke{1}`.
- Rowers use the page from the seat, so keep labels and cues about as short as the English ones. The zone names (Easy, Moderate, Challenging, Max) stay as they are.

What leaves without a page (Claude's report, the text with an upload to intervals.icu and Strava) follows the language of the page opened last; `translate.py` does the same lookup in Python. The log, the command line and the docs are English only.

## Layout

```
src/oarlink/
  metrics.py, session.py      the shared data model, and a session's totals
  sources/                     the rowers and sensors (Bluetooth, USB, GPIO, ANT+)
  rowers/                      rowers with their own protocol
  flywheel/                    Open Rowing Monitor's physics, for a flywheel sensor
  protocols/                   pure encoders and decoders (FTMS, PM5, cycling, SmartRow, S4, ANT+, MQTT)
  outputs/                     the apps' radio and each output, and the coach as an output
  radio.py, radio_layout.py    which radio does what
  coach.py, kleshnev.py,       the coach, its figures, rhythm and stroke parts, technique,
  rhythm.py, phases.py,        ladders and W' balance, planned workouts
  technique.py, steps.py,
  workout.py, workout_file.py
  seat.py, seat_pod.py, handle.py, raw_capture.py
                               seat sensors, the phone on the handle, raw data beside a session
  recording.py, session_views.py, fit.py, tcxfile.py
                               saved sessions, and their files
  uploads.py, claude_report.py, peloton/
                               intervals.icu and Strava, Claude's report, Peloton classes
  known_devices.py, devices_view.py
                               My devices, and the Devices page
  web/                         the web pages, their translations (web/lang), and the server: a file per subject
deploy/                        the installer, service, udev and polkit rules, upkeep scripts
tests/                         unit and replay tests
```

## Credits and upstream

Oarlink ports work from SmartRowBridge, PiRowFlo, Open Rowing Monitor, qdomyos-zwift and others: [NOTICE.md](NOTICE.md) lists it file by file, and [UPSTREAM.md](UPSTREAM.md) the commits Oarlink has reviewed in each. A fix that belongs in one of those projects is best sent there too.
