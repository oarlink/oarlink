# Upstream projects: what Oarlink has reviewed

Oarlink takes code and ideas from three GPL-3.0 projects (see NOTICE.md). For each, this is the
last commit whose changes have been reviewed for Oarlink. A weekly check lists the commits after
it and writes what matters for Oarlink into `docs/upstream-updates.md`, as a pull request; nothing is
taken over automatically. After a review, move the commit here forward.

| Project | Repository and branch | Reviewed up to | Date |
|---|---|---|---|
| PiRowFlo | [inonoob/pirowflo](https://github.com/inonoob/pirowflo) `master` | `0a2dec33868db2e936e23c0198eb5377c2c9ca97` | 2026-12-14 |
| PiRowFlo, the maintainer's own fixes | [Davidver1/pirowflo](https://github.com/Davidver1/pirowflo) `pi` | `f04cf0a3cb36dbed9b116f8f8e6785ee23af570f` | 2026-12-09 |
| SmartRowBridge | [madooroy/SmartRowBridge](https://github.com/madooroy/SmartRowBridge) `main` | `727622db3a80b2c0ddd64a4b145e5e9dbfcbc1fa` | 2026-12-14 |
| Open Rowing Monitor | [JaapvanEkris/openrowingmonitor](https://github.com/JaapvanEkris/openrowingmonitor) `main` | `502d077acaf86812051f1686f0f75dfb7685a036` | 2026-05-08 |

What to look for in new commits:

- bug fixes in code Oarlink ported (NOTICE.md lists which files);
- protocol changes: SmartRow, S4, FTMS, PM5, ANT+, CPS/CSC;
- new rowers, apps or watches that work, or stopped working;
- coach changes in SmartRowBridge (`coach.py`, `rhythm.py`, `phases.py`, `seat.py`, `intervals.py`).

Oarlink's own additions to ported files, to keep apart when taking over upstream changes:

- `phases.py`: the legs' top speed in the drive and when (`peak_v`, `peak_t`), and two more stroke-log
  columns for them in `coach.py`; `rhythm.py`: `easy_pairs` split out of `session_rhythm`. These feed
  `technique.py`, which is Oarlink's own.

Findings in Oarlink that belong upstream are reported there only with the maintainer's approval.
