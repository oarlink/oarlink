# Upstream updates

Weekly list of new upstream commits and what they mean for Oarlink. Nothing here is taken over automatically; the maintainer moves the commits in UPSTREAM.md after review.

## 2026-12-14

Summary: 95 new commits in total (91 in PiRowFlo master, 4 in SmartRowBridge); 6 are relevant for Oarlink. The maintainer's own PiRowFlo branch and Open Rowing Monitor have nothing new.

### PiRowFlo (inonoob/pirowflo, master)

Range checked: `e0bb8f9..origin/master` (91 commits including merges, 2026-12-09 to 2026-12-13). [Fact] Most are README text, a new web page on port 80, the OLED screen redesign, saved devices and scans, and install scripts. Oarlink does not port those (NOTICE.md lists only `src/adapters/ftms/rowerdata.py` and the ANT+ files from this project). The relevant commits:

- `1b8779c` FTMS reader: when a device has several Fitness Machine services with Rower Data (the SmartRow app has one that only sends zeros and one with real data), all are subscribed and the first one with a non-zero value is used. Oarlink file: `src/oarlink/sources/ftms_ble.py` (line 77 subscribes to one `ROWER_DATA_UUID`). Proposal: investigate. [Fact] Oarlink subscribes to a single Rower Data characteristic. [Inference] With such a device Oarlink could read only the zero stream. [Not verified] Which characteristic bleak returns first on such a device, and whether Oarlink has met one.
- `1b8779c` Rower Data that is cut off after at least one complete field now returns the fields before the cut, instead of raising an error (senders that fill a notification past 20 bytes). Oarlink file: `src/oarlink/protocols/ftms.py` (`parse_rower_data` raises ValueError when short). Proposal: take over. [Fact] The Oarlink parser rejects the whole message. [Inference] A rower with an over-long notification would give no data at all; a small change with a test.
- `13bd994` FTMS output: Average Pace and Average Power sent in a second Rower Data notification (flags 0x0051, "More Data" set) because they do not fit in 20 bytes; the input's own average is used, else time x 500 / distance and the mean power while rowing. Oarlink file: `src/oarlink/protocols/ftms.py` (lines 67, 145, 178 and 208 already encode `avg_pace`). Proposal: investigate. [Fact] Oarlink already encodes Average Pace in its Rower Data. [Not verified] Whether Oarlink's message fits in a default 20-byte notification when averages are present, and whether it sends Average Power.
- `13bd994` S4: the USB port is found by `WR` in the description or by USB id 04D8:000A; a write lock; the model and firmware (`IV` answer) is logged. Oarlink files: `src/oarlink/sources/s4_usb.py`, `protocols/s4.py`. Proposal: not needed, with one detail to investigate. [Fact] Oarlink matches `WR-S4` in the product text, or the Microchip vendor id together with `WR` in the product text; it never matches on vendor and product id alone. It already asks for the model (`MODEL_REQUEST`) and writes from one I/O thread, so no write lock is needed. [Speculation] An S4 that shows no product text would be missed by Oarlink and found by PiRowFlo.
- `34f1ef6` S4: heart rate read as one byte (the two-byte read put the high byte of the speed into bits 8 to 15), unused registers 1E0, 148 and 1A6 no longer polled, drive and recovery time from registers 142 and 143 (25 ms steps). Oarlink file: `src/oarlink/protocols/s4.py`. Proposal: not needed. [Fact] Oarlink reads `HEART_RATE` (0x1A0) as `Size.SINGLE` and already has 0x142 and 0x143 (`STROKE_AVERAGE`, `STROKE_PULL`).
- `74eb626`, `4928acc`, `415170b` SmartRow work, peak force and stroke length on the web page and OLED; saved rowers with Auto, Favourites and Manual mode for choosing a rower. Oarlink files: none directly (`src/oarlink/sources/scan.py`, `auto.py` choose devices). Proposal: not needed. [Inference] This is PiRowFlo's own web page design; Oarlink has its own scan and source selection.

### PiRowFlo, the maintainer's own fixes (Davidver1/pirowflo, pi)

Range checked: `f04cf0a..origin/pi`. [Fact] No new commits.

### SmartRowBridge (madooroy/SmartRowBridge, main)

Range checked: `759f8af..origin/main` (4 commits, 2026-12-12). [Fact] None touches `coach.py`, `rhythm.py`, `phases.py`, `seat.py`, `intervals.py`, `protocol.py` or `ftms.py`.

- `2ae3c23` Progress: "bests so far" (fastest 500 m, 1 km, 2 km, 5 km; best average power over 1, 5 and 20 minutes) and a steadiness score (100 minus the average stroke-to-stroke change of the force curve in Easy rowing), with new findings text and `tests/test_bests.py`. Oarlink files: `src/oarlink/session_views.py` (from `sessions.py`) and `web/coach.*`. Proposal: take over. [Fact] A search of `src/oarlink` finds no `session_bests` or `steadiness`. [Inference] Self-contained functions on the stroke log, easy to port with the test; the web part needs the progress card of `web/coach.*`.
- `727622d` Uploads: drive and recovery times in the FIT file as the coach times them (`rhythm.stroke_rhythm`: seat sensor, else SmartRow stroke time, else the pulley flag with its calibrated lag), no longer the raw flag, which leaves out about 0.35 s of the drive at 17 spm; also the session card order (power, heart rate, stroke rate, then W'bal). Oarlink files: `src/oarlink/fit.py`, `rhythm.py`. Proposal: investigate. [Fact] `fit.py` says Oarlink leaves the drive and recovery developer fields out because its session record keeps no seat or handle data, and `rhythm.stroke_rhythm` exists in Oarlink. [Not verified] Whether the Oarlink stroke log keeps the columns that `stroke_rhythm` reads, which would make writing these fields possible now.
- `e5cf63b` Page fits a phone's width again (`web/index.html`). Oarlink file: `web/coach.*`. Proposal: investigate lightly. [Not verified] Whether Oarlink's coach page has the same overflow.
- `61d9818` The video review tool lists what a side-on camera cannot measure (`tools/pose_video.py`). Oarlink file: none. Proposal: not needed.

### Open Rowing Monitor (JaapvanEkris/openrowingmonitor, main)

Range checked: `502d077..origin/main`. [Fact] No new commits on main.

## 2026-12-12

Summary: 6 new commits in total, all in SmartRowBridge; 1 is relevant for Oarlink. The other three projects have nothing new.

### PiRowFlo (inonoob/pirowflo, master)

Range checked: `e0bb8f9..origin/master`. [Fact] No new commits.

### PiRowFlo, the maintainer's own fixes (Davidver1/pirowflo, pi)

Range checked: `f04cf0a..origin/pi`. [Fact] No new commits.

### SmartRowBridge (madooroy/SmartRowBridge, main)

Range checked: `7053228..origin/main` (6 commits, 2026-12-10 to 2026-12-11). [Fact] None touches `coach.py`, `rhythm.py`, `phases.py`, `seat.py`, `intervals.py`, `protocol.py` or `ftms.py`.

- `b407af2` Bluetooth bonds kept across restarts and logged (also adds a web Update button, see below). [Fact] In `smartrow_bridge/peripheral.py`, Bumble now gets `device.config.keystore = "JsonKeyStore:/var/lib/smartrow-bridge/bluetooth-keys.json"`, and pairing and encryption events of each connection are logged (`_log_security`). The reason given: without a key file, an app that bonded with a virtual device is refused after a restart and needs "Forget This Device". Oarlink file: `src/oarlink/pulley.py` and the Bumble peripheral code it uses (ported from `peripheral.py`). Proposal: investigate. [Fact] A search of `src/oarlink` for bond or keystore finds nothing, so Oarlink keeps no keys either. [Inference] If a rower app (iOS in particular) ever bonds, Oarlink would have the same problem after a restart. [Not verified] That any app bonds with the virtual devices; SmartRowBridge says none is known to.
- `b407af2` (rest) Update button on the web page, `update.py`, `tools/update_pi.sh`, systemd path and service units. [Fact] Pi self-update with rollback if the bridge does not stay up for 25 s. Oarlink file: none directly (`src/oarlink/web`, `deploy/`). Proposal: not needed. [Inference] Oarlink has its own install and update route; the idea of a rollback check could be looked at if Oarlink adds one.
- `2db707a`, `aaad0e8` Daily copy of the Peloton class library to a private GitHub repository, with class pages. [Fact] Tools and deploy units only. Oarlink files: none; NOTICE.md says the Peloton classes view was left out. Proposal: not needed.
- `acc2abd`, `514ceeb`, `759f8af` Web page text and update-check behaviour in `web/index.html`. [Fact] The "Rowing, in a few words" card is rewritten, and the update check reruns on return to the page. Oarlink file: none (`web/coach.*` is split from the old page without these parts). Proposal: not needed.

### Open Rowing Monitor (JaapvanEkris/openrowingmonitor, main)

Range checked: `502d077..origin/main`. [Fact] No new commits on main (other branches such as 0.9.8-In-Development exist and were not checked).
