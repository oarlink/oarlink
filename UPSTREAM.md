# Upstream projects: what Oarlink has reviewed

Oarlink takes code and ideas from other projects (see NOTICE.md). For each, this is the last commit
whose changes have been reviewed for Oarlink. A weekly check lists the commits after it and writes
what matters for Oarlink into `docs/upstream-updates.md`, as a pull request; nothing is taken over
automatically. After a review, move the commit here forward.

| Project | Repository and branch | Reviewed up to | Date |
|---|---|---|---|
| PiRowFlo | [inonoob/pirowflo](https://github.com/inonoob/pirowflo) `master` | `d09632cafbb6aa60ef1f87172b3b97e27294abe1` | 2026-12-21 |
| SmartRowBridge | [madooroy/SmartRowBridge](https://github.com/madooroy/SmartRowBridge) `main` | `727622db3a80b2c0ddd64a4b145e5e9dbfcbc1fa` | 2026-12-14 |
| Open Rowing Monitor | [JaapvanEkris/openrowingmonitor](https://github.com/JaapvanEkris/openrowingmonitor) `main` | `502d077acaf86812051f1686f0f75dfb7685a036` | 2026-05-08 |
| Open Rowing Monitor, development | [JaapvanEkris/openrowingmonitor](https://github.com/JaapvanEkris/openrowingmonitor) `0.9.8-In-Development` | `c670e08ca42243d3eefd36271b9d38fcc5a9bbcd` | 2026-12-12 |
| qdomyos-zwift | [cagnulein/qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift) `master` | `47bdddc40b483aaccec700eb47502f04bef03cb2` | 2026-12-21 |

What to look for in new commits:

- bug fixes in code Oarlink ported (NOTICE.md lists which files);
- protocol changes: SmartRow, S4, FTMS, PM5 and CSAFE (Bluetooth and USB), ANT+, CPS/CSC;
- new rowers, apps or watches that work, or stopped working;
- coach changes in SmartRowBridge (`coach.py`, `rhythm.py`, `phases.py`, `seat.py`, `intervals.py`), and its
  Peloton tools, which Oarlink ported (`tools/peloton_auth.py`, `tools/peloton_plans.py`,
  `tools/peloton_calendar.py`, the Classes view in `web/index.html`), including changes to Peloton's API;
- Open Rowing Monitor's physics of the flywheel, which Oarlink ported (`app/engine/Flywheel.js`,
  `Rower.js`, `RowingStatistics.js`, `app/engine/utils/`, `config/rowerProfiles.js`, `recordings/`), and
  its PM5 interface (`app/peripherals/ble/pm5/`); on the development branch also whether Oarlink's pull
  requests there (#268, #269, #270) were taken in;
- qdomyos-zwift's rower drivers, which Oarlink ported (`src/devices/*rower*/`,
  `src/devices/echelonconnectsport/echelonunlock.*`, `src/devices/kettlerclassicbike/kettlerclassicprotocol.*`),
  the rower names in `src/devices/bluetooth.cpp` and `src/devices/deviceregistry.cpp`, and their tests in
  `tst/Devices/`;
- the DKN H2O AR TC174 in qdomyos-zwift: an opt-in there (setting `dkn_h2o_ar_tc174`), so not in Oarlink.
  Check each week whether it became standard: `default_dkn_h2o_ar_tc174` in `src/qzsettings.h` no longer
  `false`, or the setting gone from `src/devices/bluetooth.cpp`. If so, propose to add it
  (`src/oarlink/rowers/iconsole.py`).

Libraries Oarlink pins, and what a new release would let it drop:

| Library | Pinned | Waiting for |
|---|---|---|
| [Bumble](https://github.com/google/bumble) | 0.0.236 | a release with PR #1058 (issue #1057; merged 17 Dec 2026, not yet in a PyPI release): then a static address of its own for the device, and after a Fenix test the workaround goes; a release with PR #1061 (issue #1056; merged 22 Dec 2026, not yet in a PyPI release): then Oarlink's own handling of a vanished dongle in `ble.py` goes |
| [openant](https://github.com/Tigge/openant) | 1.3.4 | a release after 1.3.4: then the temporary workaround goes |

Oarlink's own additions to ported files, to keep apart when taking over upstream changes:

- `phases.py`: the legs' top speed in the drive and when (`peak_v`, `peak_t`), and two more stroke-log
  columns for them in `coach.py`; `rhythm.py`: `easy_pairs` split out of `session_rhythm`. These feed
  `technique.py`, which is Oarlink's own.

Findings in Oarlink that belong upstream are reported there only with the maintainer's approval.
