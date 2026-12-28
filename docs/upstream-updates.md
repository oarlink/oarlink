# Upstream updates

Weekly list of new upstream commits and what they mean for Oarlink. Nothing here is taken over automatically; the maintainer moves the commits in UPSTREAM.md after review.

## 2026-12-28

Summary: new commits in PiRowFlo (7, 3 of them merges), SmartRowBridge (28), Open Rowing Monitor's development branch (1), xesync (12), skandika-venn-app (2) and qdomyos-zwift (284 on the branch, 13 without merges in the paths of interest); none in the other projects. [Inference] Nothing has to be taken over: what matters in PiRowFlo and SmartRowBridge is already in Oarlink (often it came from Oarlink), and the one rower fix in qdomyos-zwift is in a driver Oarlink doesn't use. Two points to look at: the 100 m split times in the SmartRow `a` record, and how the totals of the FTMS copy carry on when the pulley starts over. The list of new projects is four days old (see below). No library has a newer release than the pinned one.

### PiRowFlo (inonoob/pirowflo, master)

Range checked: `fee5d01..9444a85` (7 commits: 4 without merges).

- `db535d1` (PR #149, by Davidver1): a reset during a session no longer adds metres on a watch; the distance, time and strokes carry on after a reset. Oarlink file: `src/oarlink/protocols/antplus.py` (`RunningTotals`). Not needed: [Fact] Oarlink has this already.
- `088811b` Race, pull and recovery, small screen, maintenance times, a `stroke_ends` list in `s4/wrtobleant.py` (the S4's own start of pull and recovery, also for movements it doesn't count). Oarlink file: `src/oarlink/protocols/s4.py`. Not needed for now. [Inference] The drive and recovery times of an S4 stroke could come from this; compare when the S4 gets a force curve (see Rowbox, 24 Dec).
- `e3b34de` Trainer (tips from the force curve), marathon distances; rowers found by name when they leave FTMS out of the advertisement (`ftms/rowernames.py`), a start command for a rower that is silent for 5 s, and the SmartRow handle (`SmartRowFTMS`) read as an FTMS rower. Oarlink file: `src/oarlink/sources/ftms_ble.py`. Not needed: [Fact] the name list is that of Oarlink and qdomyos-zwift (its own comment says so), and `FTMS_ROWER_NAMES` has the same names; Oarlink's start command (Request control, Start or Resume, after 5 s) is the same. [Fact] PiRowFlo's list has no names Oarlink lacks, except "SMARTROWFTMS" at the start; [Not verified] whether `is_smartrow` in `auto.py` leaves the handle (`SmartRowFTMS 01`) alone, as the 24 Dec report asked.
- `231718e` README pictures. Not needed.

### SmartRowBridge (madooroy/SmartRowBridge, main)

Range checked: `4cd6b20..b539ad2` (28 commits). [Fact] PRs #4 and #5 are by Davidver1, and `adfdde7` says its banner is made after Oarlink's live page. Most of the rest is the bridge's own Pi, web and update tooling, which Oarlink doesn't have.

Checked against `src/oarlink`; [Fact] already in Oarlink: the phases for a pulley without the drive flag (`FINISH_BEFORE_X_S`, `look_from`, `MISSED`, `DRIVE_AT_MOST_S`), the seat's top speed in the drive (`peak_v`, `peak_t`), the faster `_speed` with `bisect`, the seat sensor's stall handling, the pacing line on a fade (`OVER_PACING_PCT`, `_eased_by_plan`), the Kleshnev points (`force_points`), the 30 s pause after a stray pull (`LEAD_GAP_S`), and the drift of heart rate against power only over a long steady stretch.

- `b970a6d` The `a` record has a variant with `,hh` at [11:14] at every 100 m: the elapsed time to 1/100 s when that 100 m was reached (`a0020000058,17` = 200 m at 0:58.17). Oarlink file: `src/oarlink/protocols/smartrow.py` (the `a` branch reads [6:11] only). Proposal: investigate. [Fact] Oarlink's parser takes minutes and seconds from [6:11] and ignores the rest. [Not verified] Whether this changes what Oarlink does with such a record (the distance is a 100 m mark then), and whether 100 m splits are of use (the SmartRow app's own).
- `390baa2`, `ad12495` The FTMS copy for a fitness app: a Reset zeroes what the app is sent, totals carry on field by field when the pulley starts over (no doubling), a Reset ends when the app leaves, each virtual device shows only its own services. Oarlink files: `src/oarlink/outputs/ftms_ble.py`, `pulley_copy.py`, `gatt_views.py`. Proposal: investigate. [Not verified] Whether Oarlink's FTMS output carries distance, strokes and time on when the pulley restarts, as it does for ANT+; its reset handling is described in `outputs/ftms_ble.py` (the first app's reset counts).
- `390baa2`, `ad12495`, `83d69f0` The pulley is scanned in windows of 10 s so that the heart rate strap can scan, kept while the SmartRow app is attached, and let go after an hour idle. Oarlink file: `src/oarlink/outputs/pulley_copy.py`, `radio.py`. Proposal: investigate, only if the strap and pulley share a scan in Oarlink.
- `65958c6`, `5629e9d`, `e82bb37`, `adfdde7` Coach findings and screens (late pushes, stalls, uneven efforts counted in the note title; an FTP from intervals.icu that arrives mid-row waits for the next session; the effort's average power and pace). Oarlink file: `src/oarlink/coach.py`, `activity.py`. Not needed: [Fact] the findings exist in Oarlink; [Not verified] the rule that a new FTP arriving mid-row waits for the next session (`set_ftp`): Oarlink has no `_pending_ftp`. Proposal: investigate if Oarlink reads an FTP from intervals.icu while rowing.
- `415a95e`, `d4633a4`, `7084679`, `6681c05`, `d96e09a` Drive sequence from the seat and the pulley (`sequence.py`), pose measures from video, form targets. Not needed: [Fact] `sequence.py` is not in NOTICE.md's list; Oarlink's `technique.py` is its own.
- `44e1f42`, `2db135f`, `b1364aa`, `3dfac0c` Session ids unique within a minute, Discard kept 7 days, web buttons for Done, Drills and Discard. Not needed: bridge-specific.
- No change in the Peloton tools (`tools/peloton_*.py`).

### Open Rowing Monitor (main)

Range checked: `502d077..main`. No new commits.

### Open Rowing Monitor, development (0.9.8-In-Development)

Range checked: `c670e08..fbdabbb` (1 commit). `fbdabbb` Throttling and cooling in the performance guide (#276), documentation only. Not needed. [Fact] Oarlink's pull requests #268, #269 and #270 were not taken in: no commit of the branch's log names them. [Not verified] Their state on GitHub.

### qdomyos-zwift (cagnulein/qdomyos-zwift, master)

Range checked in the paths of UPSTREAM.md: `794e065..fbe326d` (the branch has 284 new commits; 13 without merges touch those paths).

- `fbe326d` SkiErg: the distance read 1674 km after 3.28 km, as a byte of the packet is a signed char on iOS, macOS and Windows. Oarlink file: none (`concept2skierg` is not ported; Oarlink reads a PM5 over its standard service, in Python). Not needed.
- `b520017d3` fake rower numbers, `8c0762048` Watt/Kg after a stop, `f372e86d4` a question about an FTMS machine QZ doesn't know (and a rowing FAQ), `31ad7620d` three KingSmith FTMS treadmills, `08fea9006`, `feb82afa9`, `fc767e6dc`, `bfda8c9bc`, `a3384a78b`, `9b11832f5`, `df4c99e46`, `e3a34ee62`: tiles, treadmills, DirCon, Windows and toasts. Not needed.
- [Fact] The DKN H2O AR TC174 is still opt-in (`default_dkn_h2o_ar_tc174 = false` in `src/qzsettings.h`, the setting is still in `bluetooth.cpp`). Nothing to add.
- [Fact] No change in the rower names of `bluetooth.cpp` and `deviceregistry.cpp`, and none in the other rower drivers or in `tst/Devices/` for rowers.

### Rowing Data Standard, WaterRower A1 logger, splits, fdf-console-monitor, fdf-console-recorder, Rudero, rad-rower, FortiusANT, PyRow, Py3Row, SmartRow-Monitor, pm5-force-logger, Rowbox, skillrow

No new commits.

### xesync (INTARYNX/xesync, main)

Range checked: `3a7c61e..68b259f` (12 commits). [Fact] Only the home page, the sceneries and the build number (19, for a 3.0 test release); nothing in the Bluetooth code and nothing about the Xebex's distance or names. Not needed.

### skandika-venn-app (pickle-dev-fr/skandika-venn-app, main)

Range checked: `eebb072..293319e` (2 commits). [Fact] Only the text of the update note in `page.html`; `Protocole.kt` is unchanged. Not needed.

### New projects

[Fact] `new-projects` was fetched, but its title is 2026-12-24, four days old: the workflow did not make a newer list on Monday (the 24 Dec run said GitHub did not answer for its four code searches, so those four are not covered either). I used what is there: 51 repositories that neither UPSTREAM.md nor this file named. Six were cloned (depth 1, nothing run) and read.

To follow: none.

Worth knowing, not followed:

- [EdibleTuber/smart_rower_server](https://github.com/EdibleTuber/smart_rower_server) (MIT): an **Ergatta** rower, which talks to a cloud API, not to Bluetooth. [Fact, from that project] It stands in for `api.ergatta.com` with a mitmproxy addon (login, profile, workouts, results into SQLite); the endpoints are in `docs/API_ENDPOINTS.md`. [Fact] Oarlink doesn't name Ergatta. [Inference] Nothing for `src/oarlink/rowers`, as there is no local protocol; [Not verified] whether an Ergatta rower also advertises FTMS or anything else on Bluetooth. Proposal: not needed, unless someone with an Ergatta wants it.
- [MaximumTrainer/MaximumTrainer_Redux](https://github.com/MaximumTrainer/MaximumTrainer_Redux) (GPL-3.0): a cycling trainer with a "Rowing mode (Beta)" for an FTMS rower or a PM5 (`src/btle/ftms_rower_data.h`, `btle_hub.cpp`). [Fact] A standard Rower Data decoder. Proposal: not needed.
- [stanirol/KinoStan](https://github.com/stanirol/KinoStan) (no licence): an iPhone app for a Domyos rower and bike over FTMS (`FTMSRowerParser.swift`). [Fact] Standard FTMS; Oarlink has `rowers/domyos.py`. Proposal: not needed.
- [FusisCaesar/Open-Row-Coach](https://github.com/FusisCaesar/Open-Row-Coach) (no licence): an on-water rowing monitor on an ESP32-P4 (accelerometer and GPS). Not an indoor rower or a protocol. Proposal: not needed.
- [Hale-MTU/OpenWatch](https://github.com/Hale-MTU/OpenWatch) (AGPL-3.0): an Android app for watches (Huawei, among others) with a workout type for rowing. [Fact] Mentioned for watches only. [Not verified] Whether it knows anything about what a watch accepts from a rower. Proposal: not needed.
- [demaisonmathieu/mad-personal-trainer](https://github.com/demaisonmathieu/mad-personal-trainer) (no licence): a strength and Strava coach; rowing only in exercise lists. Not needed.

Seen, not followed (judged by the description or README only): alidroid123/simTrack_MockGPS, kennethnilssen/ha-concept2-workouts, RubenVlieger/garmin-rowing-nijmegen, shenghaoc/rowplay, William-De71/gladys-concept2-logbook, charliejgallo/ESP32S3_AmoledOS, zipferlacke/wmap, neednotapply/KARR-Key, charliejgallo/P4OS, piemmm/tairix, chrsep/ergstats, cmcs/coachmydata, fbois5555-commits/Projet_Smilewatch, mathieuruellan/concept2-influxdb-exporter, ShimmerResearch/log-and-stream-common, sooriya-moorthy-0107/Ponnangai-POS, achimwinter/ruder-trainer, andreaskuttruff-git/ErgoWattControl, ArdhimasIzzanRafif/pantau, Bert22AI/Ruderboys, bettinabach-a11y/fitcoach, ChaoticOrb/ha-c2-stats, CodeFux94/EnduroOne, damlex/damlex, dtn47nv4jr-hash/vo2max, eliaskinzigeri-blip/prepa-basket-ios, HungryJackey/rowing-water-map, Ironship/insync-rower, Kaz229/repfuel-android, KiHauke/Trainingsbuch, lenasmiler/gipfelform, LesAubepines/M1etrone_Rameur, LesAubepines/metronome-rameur, liberatedbread/liberatedbread-mobile, Lyxumia/visible-ai, MAXimator70/daumbridge, MAXimator70/maxbike-download, MAXimator70/maxup-download, mvantig/ORK-julegame, palestra50/Palestra50app2, Reghen-Git/Rameur, SimonFischer1/navtool, SimonFischer1/try, skircheis-dot/Trainingsplan, woliver13/ha-concept2-logbook, Xiting0815/Physiotraining-.

### Libraries

- [Fact] Bumble: PyPI newest is 0.0.236, the pinned version. The git tags v0.0.237 and v0.0.238 (11 Dec 2026) exist but are not on PyPI, and neither contains PR #1058 or #1061 (merged 17 and 22 Dec). Nothing to drop.
- [Fact] openant: PyPI newest is 1.3.4, the pinned version; master has 10 commits after v1.3.4 (latest `2838953`, 15 Dec), among them `f5fb6cf` (a closed channel is unassigned after EVENT_CHANNEL_CLOSED). No release. [Not verified] Whether that fixes what the temporary workaround covers.
- [Fact] `deploy/constraints.txt` against PyPI, newer: annotated-types 0.8.0 (0.9.0), anthropic 2.23.0 (2.25.0), httpcore2 2.18.1 (2.18.2), httpx2 2.18.1 (2.18.2), libusb-package 1.0.26.4 (1.0.30.1), pyee 16.1.1 (16.1.2).

Review (maintainer, 28 Dec 2026); nothing to take over:

- `b970a6d`, the `,hh` record: 18 recordings of a V2.00 pulley, which sends it too, went through Oarlink's decoder and session. The time and the distance in it fit the records around it, so nothing jumps. The hundredths are not used.
- `390baa2`, `ad12495`, totals when the pulley starts over: already in Oarlink, for every output and not only FTMS (`CounterTracker` in `session.py`). In a session of 24 December the pulley started over and distance and time went on from where they were.
- `65958c6`, an FTP that arrives mid-row: already in Oarlink. It waits for the next session (`_pending_ftp` in `outputs/coach.py`).
- The list of new projects was old because GitHub starts scheduled runs up to 8 hours late, after the upstream check. The search now runs on Sunday.

## 2026-12-24

Before release 0.2.0: the projects of UPSTREAM.md again, and for the first time a search for new ones.

Summary: new commits in PiRowFlo (3 and 3 merges) and qdomyos-zwift (26); none in the other projects. Nothing in them has to be in 0.2.0. The search found two projects to follow; one of them shows how the SmartRow Power Handle works.

### PiRowFlo (inonoob/pirowflo, master)

Range checked: `e70e9c2..fee5d01`.

- `41a7216`, `f7364a5`, `bb9db7e` New web page, comparing trainings, FIT developer fields, workouts. Not needed: Oarlink has its own.
- In `bb9db7e`, `src/adapters/ant/antfe.py`: the last distance goes out three times before the state FINISHED, because a Garmin watch stops counting metres once it hears FINISHED. Oarlink file: `src/oarlink/protocols/antplus.py` (`FeState`). Proposal: investigate, after the release. [Fact] Oarlink sends FINISHED after a pause of two minutes, so long after the last metre, or at once on a reset. [Inference] Only ending a session within half a second of the last metre could cost a metre or two on the watch.
- In `f7364a5`, a SmartRow and an S4 count nothing until the user taps Ready, and a workout programmed on the S4 is left alone. Not needed: [Fact] Oarlink starts at the first stroke and doesn't reset an S4 when it connects.

### qdomyos-zwift (cagnulein/qdomyos-zwift, master)

Range checked: `814a87b..794e065`. [Fact] Continuing a workout after a crash, settings texts, the Tacx NEO 2T's name; in the rower drivers only the counters for continued workouts. Not needed. The DKN H2O AR TC174 is still off by default.

### No new commits

SmartRowBridge, Open Rowing Monitor (both branches), Rowing Data Standard, WaterRower A1 logger, FortiusANT, PyRow, Py3Row.

### New projects

To follow (rows added in UPSTREAM.md):

- [lsantome/SmartRow-Monitor](https://github.com/lsantome/SmartRow-Monitor) (MIT): the **SmartRow Power Handle**, with its protocol and a capture of 137 s. [Fact, from that project] It is called `SmartRowFTMS 01`, offers FTMS (Rower Data, about ten a second, no elapsed time) and the pulley's service 0x1234 beside it. That service answers `SR-HANDLE V8.05` and sends no records after the handshake Oarlink knows. FTMS carries no force curve, and its field "MET" isn't one. [Fact] The handle does measure one: [SmartRow](https://smartrow.fit/smartrow-power-handle/) sells it with "the most accurate force curve", and [SR Companion](https://apps.apple.com/app/id6758279717), an app by someone else, shows it live for the pulley and the handle. [Inference] So it comes over 0x1234, after a start that project didn't find. [Fact] Oarlink's FTMS decoder reads the whole capture: 32 strokes, 313 m, the power of each stroke. [Not verified] Whether the handle advertises 0x1234 as well: then **Find it myself** (`is_smartrow` in `auto.py`) takes it for a pulley, and no data comes. Proposal: not in 0.2.0. Find out first how the force curve is read, from an owner's capture; reading the handle over FTMS only would leave out what it is bought for.
- [jonstraveladventures/pm5-force-logger](https://github.com/jonstraveladventures/pm5-force-logger) (MIT): what a real PM5 sends. [Fact, from that project] A newer force curve on 0x0043, one point per reading and against distance; the documented one on 0x003D is sampled in time, with readings repeated and zeros at the start; the first-generation PM5 sends neither. Oarlink file: `src/oarlink/protocols/pm5_reader.py`, which read 0x003D only. Taken over on 25 December 2026: Oarlink uses 0x0043 when the PM5 sends it, else 0x003D. [Not verified] On a real PM5.

Useful for one thing, not followed: [john-occasionally-blogs/VirtualPM5](https://github.com/john-occasionally-blogs/VirtualPM5) (Apache-2.0), a PM5 emulator made from captures, to compare Oarlink's PM5 with; [WouterStemgee/rowbridge](https://github.com/WouterStemgee/rowbridge) (GPL-3.0), a Domyos 500B, whose console gives very low watts; [lanrat/rowlink](https://github.com/lanrat/rowlink) (GPL-3.0), a Yosuda, whose pace and power jump by a factor of two; [speedycars/skandika-ble2ftms-gateway](https://github.com/speedycars/skandika-ble2ftms-gateway) (MIT), a Skandika Nemo III with the TC174 module.

Seen, not followed (judged by the description or README only): andreaseger/rowing-bridge, urruck/linux-smartrow-waterrower, phbaer/waterrower-local-ble, tbressler/waterrower-core (named for the S4 and S5, only tested on an S4), kjaebker/BuoyCast, rockcat/rower-ftms, dustin-gamble/wake, orange1fruit/ftms2ant, hubwerk/smartfitness-bridge, tijmenvangulik/ErgometerJS, rupertgermann/rowing-tracker.

### New projects, first run of the weekly search

The search of UPSTREAM.md now runs by itself every week, with more terms, also in READMEs. Its first list had 76 projects. [Fact] Three know a rower that Oarlink didn't find or read. All three are in 0.2.0, without a try on the rower itself.

- [stefanjenkner/fdf-console-recorder](https://github.com/stefanjenkner/fdf-console-recorder) (MIT): **First Degree Fitness** water rowers over USB (NEON plus, the basic console). [Fact, from that project] Serial, 9600 baud: `C` starts, `D` stops, and each line `A8...` carries time, distance, pace, stroke rate, watts, calories an hour and level; two recorded rows are in `samples/`. Added on 24 Dec 2026 (`src/oarlink/sources/fdf_usb.py`), with the protocol as [dgloeckner/splits](https://github.com/dgloeckner/splits) (Apache-2.0) and [fdf-console-monitor](https://github.com/stefanjenkner/fdf-console-monitor) (MIT) describe it, and tested with one of those rows. Also looked at: avilleret/fdf-ftms-esp32, whose README expects another format and which was not tried on hardware, and unrzn0/fdf, which reads the paddle's sensor instead.
- [sr258/rudero](https://github.com/sr258/rudero) (EUPL-1.2 with an additional permission): **SportPlus** rowers with a Cardiofit console, with the protocol written down (`docs/cardiofit-protocol.md`) and captures. [Inference] It looks like the protocol of `src/oarlink/rowers/sportsplus.py`: the same service, start frame and 12-byte record. [Fact] That console is called `Cardiofit`, a name Oarlink doesn't look for; its records alternate between stroke rate (`20 30`) and strokes (`20 20`), while Oarlink takes a rate only from `10`; and they carry distance and calories, which Oarlink estimates. Taken over on 24 Dec 2026 as a protocol of its own (`src/oarlink/rowers/cardiofit.py`), from the description only; its recordings were played through it.
- [INTARYNX/xesync](https://github.com/INTARYNX/xesync) (MIT): **Xebex** air rowers. [Fact, from that project] They speak FTMS but advertise only their name, `XEBEX`. [Fact] That name is not in `FTMS_ROWER_NAMES` in `src/oarlink/sources/ftms_ble.py`, so Oarlink doesn't find them. The project reads two-byte numbers as high * 255 + low, which is not FTMS. [Not verified] Whether the rower really sends that. The name was added on 24 Dec 2026; an owner still has to check a distance above 255 m.

Standard FTMS, so they should work already ([Not verified] on the rower itself): gainaixiaobing/mobi-row-health-bridge and MichS1405/mobi-rower-monitor (Mobi rowers, `MB-MRH-...`), calmarc/baltic-rower-live (cardiostrong Baltic Rower Pro, `ICONSOLE+...`), jodzi/rower_tracker (Pooboo Dual Scull, Rower Data in two parts). Useful for one thing: thegoobersofgoofy/pm5-csafe, a page that shows and records what a PM5 sends; emmamau/rower2backend, with a Garmin Connect IQ app for FTMS rowers.

Seen, not followed (judged by the description or README only): abcchen2/keep-going-fitness, ad-belikov/aurespo-beta-releases, antomanc/TrainerBridge, CabdullahiAbdu/MJ_Plattforms, chippy-hub/ErgPulse, claes/styrman, cob94440/ha-domyos-ftms, craigloftus/poly-rower, designer2k2/awesome-indoor-cycling-hacks, didierduval/momentum-bike, dioguini/perennia, docdru/rowerdisplay, doudar/Watt-Studio, doulos0/Rower-Metronome-2, dsh971/Nord4x4, early-chan/active-trainer-ios, ergarcade/pm5-base, falkue/RowCoach, GeorgeH82/Rowerlive, GodOfPolenta/liftTracker, hartenbergerma/wattvibe-tasmota, isc/web-erg, IvarBrewer/OnlyWatts, j-pape/roei-coach, JohnBendfeldt/just-believe-fitness, Joseph-Bond-GitHub/BridgnorthRC-Booking, juggernaut5k/row-wars, luc4s/workout, MartinPELCAT/ftms, maximeshr/ergy-app, maximum-trainer/virtualrow, mbga9pgf/Scull3D, mhsu2112/sweep, mikepugh/NordicFTMS, mosswild/mosswild.github.io, muye20140808-bit/home-kitchen-fitness-clearance-benchmarks, MVDHaeze/FCC2, nagyrenato/AnythingToGarmin, nbraithw/rower, nishanthulwan47/ergflow, paulrigger/coach, pgee70/2garmin, pszalawinski/just_rower, raydeoliveira/ergctl, raydeoliveira/homebrew-tap, schuster-thomas/storyrower, sevdayildiz/connected-rower-test-plan, shahram7/coxswain-ng, shenghaoc/rowplay-qt, Sigfreid74/Rowing-Simulator, skrajny/tacx-probe, slnwnsr/webgatta, smpldsgn/rooo-site, softsrv/pixelpace, srzkptrsk/indoor-ride, stampede79/pirowflo-control-api, stampede79/pirowflo-control-app, stefanjenkner/stefanjenkner, svendsen1/s4log, tijmenvangulik/Ergometerspace, tkvogt/waterRower, tomoyo519/rowing, TrackMyIndoorWorkout/TrackMyIndoorWorkout, trainerday/openfitnessprotocol, turchinc/SyncRow, vitrum/esp32-fs3000-project, WouterJN/TreadmillBridge, ysoldak/hr-zone-coach.

### New projects, a wide search once

The weekly search looks at what was pushed to in the last 15 days, by words in names, descriptions and READMEs. So on 24 Dec 2026 a search without that limit, in more languages and in the code itself (GitHub's code search). [Fact] 1743 repositories by words and 825 by code were not named here before; most only mention rowing. The ones below were picked by description and file names, and their READMEs or code read. Nothing was tried on a rower. [Fact] The words of the weekly search, even without the 15 days, would have missed 15 of the 35 useful ones, so its terms were changed the same day, and it now searches code too. GitLab gave nothing new; Codeberg's search was overloaded and is not covered.

To follow (rows added in UPSTREAM.md):

- [intecsys/rowbox](https://github.com/intecsys/rowbox) (GPL-3.0-or-later): a **force curve from the WaterRower S4**. [Fact, from that project] The S4 reports its paddle pulses per 25 ms (`Pxx`); the force follows from the acceleration plus a drag term learned in the recovery (`rowstroke.py`, `docs/s4-notes.md`). It is a shape from 0 to 100 % of the stroke's own peak, not newtons. [Fact] Oarlink only counts these pulses (`src/oarlink/protocols/s4.py`), and docs/rowers.md says the S4 has no force curve. Proposal: investigate after 0.2.0, and compare it with a SmartRow's curve of the same strokes.
- [tigerstrake/skillrow](https://github.com/tigerstrake/skillrow) (no licence, so facts only): the **Technogym SkillRow**. [Fact, from that project] FTMS, and beside it a service of its own (`6e40244a-...`) with the force curve (`6e408f0b-...`) and the end of each stroke (`6e403e57-...`). [Inference] Oarlink reads it over FTMS, without the curve. Proposal: investigate after 0.2.0, with an owner.
- [pickle-dev-fr/skandika-venn-app](https://github.com/pickle-dev-fr/skandika-venn-app) (no licence, so facts only; made on 24 Dec 2026, found by the new terms): the **Skandika Venn** (SF-265x), read on a real one. [Fact, from that project] It is called `Rower(XXXX)` and doesn't speak FTMS: service FFF0, one characteristic FFF6 to write and to listen to; a greeting, a code to answer, then a question every second for strokes, distance in tens of metres, calories and stroke rate. FFF5 must not be read, as that asks for a PIN. [Fact] No protocol in `src/oarlink/rowers/` was like it. Added the same day (`src/oarlink/rowers/skandika.py`), from the description.

Worth knowing, not followed:

- **A start command for FTMS rowers.** [Fact] qdomyos-zwift (`src/devices/ftmsrower/ftmsrower.cpp`) writes Start or Resume (0x07) to the control point of every FTMS rower, for some after Request Control (0x00); [aldoushx/domyos_rower](https://github.com/aldoushx/domyos_rower) (no licence) notes that it starts the data. [Fact] Oarlink wrote nothing there. [Not verified] Whether any rower stays silent without it. Since the same day Oarlink sends it (`src/oarlink/sources/ftms_ble.py`), only to a rower that sends no Rower Data in the first 5 seconds, so that one that sends by itself notices nothing.
- [marcoco27/coulisse](https://github.com/marcoco27/coulisse) (MIT): a recording of a Domyos Woodrower (8604435), which speaks FTMS. [Fact] Oarlink's decoder reads all 472 records of it: 824 m, 128 strokes, 291 s.
- [dylanbeme/fellwater](https://github.com/dylanbeme/fellwater) (no licence): the Tunturi R60 and R80 (`i-Console+0082`). [Fact] Its records, `F0 B2 01 E7`, start as those of `src/oarlink/rowers/iconsole.py`, on the same service, with stroke rate and power in the same places. [Inference] What it takes for a stroke counter is the calories there, and the distance it calls missing is in the record. [Fact] It sends a start command (`F0 B0 01 01`) that Oarlink doesn't. [Not verified] Whether the Tunturi needs it.
- [andreaseger/rowing-bridge](https://github.com/andreaseger/rowing-bridge) (MIT, named on this page before by its description): its description of the SmartRow protocol agrees with `src/oarlink/protocols/smartrow.py`, which knows more (the unit of the force curve, the drive flag). [phbaer/waterrower-local-ble](https://github.com/phbaer/waterrower-local-ble) (no licence) controls WaterRower's LightRing, also by SmartRow's power.
- [shchegol/rowing-bridge](https://github.com/shchegol/rowing-bridge) (MIT): a Neeze TG002B, which sends its calories in hundredths over FTMS.
- [kold92/fluid_rower_usb_monitor](https://github.com/kold92/fluid_rower_usb_monitor): a First Degree Fitness rower with 16 levels, whose lines start with `A5` instead of `A8`. [Fact] `src/oarlink/protocols/fdf.py` accepts both.

Standard FTMS, so they should work already ([Not verified] on the rower itself): [finopenclaw/rowing](https://github.com/finopenclaw/rowing) (HAMMER Pro Force SmartTurn), [ngodin76-stack/rameur_r28](https://github.com/ngodin76-stack/rameur_r28) (named for a Merach R28), [michaellaurio-oss/cardio-app](https://github.com/michaellaurio-oss/cardio-app) (Rogue Echo Rower, `ROGUE CONSOLE`), [milesboy/rowing-overlay](https://github.com/milesboy/rowing-overlay) (names that start with `MRK`).

Looked at, nothing Oarlink needs: abasz/ESPRowingMonitor, agrabbs/ha-fitness-equipment, arnimeberle/skandika-peleton-rower-bridge, atomberg/ftms-rower-display, avilleret/fdf-ftms-esp32, cbaum228/openrow, chowchin/novarow-r50, chrblabla/waterrower, easonzhu1997/aiui-sports-agents, erikmuttersbach/smartrow, ff-fab/concept2mqtt, fphenix/merachq1s_pc_app, gburlingame/smartrow-app, gibruga/pennach, googlechromelabs/rowing-monitor, hheibel/smartrow_garmin_sync, ianchi/ifit, jvergeldedios/ergometerjs, kvanry/openoar, laberning/openrowingmonitor, lancew/webservice-smartrow, langerdennis/waterrower-tracker, liohtml/rogue_garmin_bridge, louiskl/upcycle-source, macrophage87/strongrow, manuelkamp/ftms-rower, mikepugh/nordicrower, mojoone1/waterrower-esp, mybesttools/rowing_display, nickbits1024/waterrowerlinkplus, osresearch/rowblue, philippdangelmaier/wrx1000---sportstech-garmin-connect-iq-app, pinball3d/avironrower, q1ngyang/open-mobifitness, quinntynebrown/gattsby, ricou07/rameur, sebegerritsen/skirow-ble-mqtt, slavayssiere/rower-app, ste86-sudo/smartrowerpro, svenmeier/coxswain, venture-hound/rowbot, waterrower-uk/waterrowerdata-android, waterrower-uk/waterrowerdata-ios, welshmike/echelon-ftms-bridge, adrianwafi11-debug/velorow, zhangxuan-opus/mobi-rower-dashboard.

### Libraries

[Fact] Bumble and openant: no release newer than the pinned one. Newer versions of other packages: anthropic 2.25.0, httpcore2 and httpx2 2.18.2, pyee 16.1.2, libusb-package 1.0.30.1. [Fact] api.osv.dev knows no vulnerability in any of the 45 pinned versions, so 0.2.0 keeps the versions tested on the Pi.

## 2026-12-23

Summary: new commits in PiRowFlo (4), SmartRowBridge (6), the Rowing Data Standard (5) and qdomyos-zwift (about 40 in the paths of interest); none in Open Rowing Monitor (both branches), the WaterRower A1 logger, FortiusANT, PyRow and Py3Row. Relevant for Oarlink: 1 in PiRowFlo, 5 in SmartRowBridge (one feature), 4 in the Rowing Data Standard, 1 in qdomyos-zwift. No library has a PyPI release newer than the pinned one. Two sources could not be read (see below).

Review (maintainer, 23 Dec 2026); nothing here has to wait for, or be in, release 0.2.0:

- PiRowFlo `dee3efc` not needed: Oarlink takes each Rower Data message by itself, and a heart rate counts for 5 seconds (`HEART_RATE_STALE_S` in `session.py`), so it can't freeze.
- SmartRowBridge `1c9cfd3` to `4cd6b20` (the start of a long row against its last 15 minutes): after the release, to decide then.
- qdomyos-zwift `df907cf5f`: taken over on 23 Dec 2026. The six Dyaco rowers (Sole, Spirit, Xterra) are also found by their whole name (`DYACO_ROWER` in `ftms_ble.py`) when they don't advertise the FTMS service.
- Rowing Data Standard 1.0: taken over on 23 Dec 2026 (`fit.py`): the scale and unit of `PeakForcePositionNorm`, `TimestampMs`, and all figures of a record from one stroke cycle. A SmartRow's power goes from finish to finish; its force curve was written with the stroke after it. The files of four real rows read without errors in the standard's own reader.
- PM5 firmware: 178.067 is Concept2's newest for this PM5 (read on 23 Dec 2026). `.github/workflows/versions.yml` compares it from now on.

### PiRowFlo (inonoob/pirowflo, master)

Range checked: `d09632c..origin/master` (4 commits including 2 merges, 2026-12-21 to 2026-12-22; head `e70e9c2`). [Fact] Oarlink ports `src/adapters/ftms/rowerdata.py`, `ftmsreader.py` and the ANT+ files from here.

- `dee3efc` Heart rate source choice (auto, rower, ant; order: the rower's Heart Rate service, then the heart rate in Rower Data, then ANT+), FTMS heart rate freeze fix (a rower that stops sending the heart rate in Rower Data, such as the SmartRow app's rebroadcast, no longer leaves the last value frozen: it counts as stale after 5 s), ANT+ stick read before the first stroke so a strap pairs early, scan fallback, rfkill. Oarlink files: `src/oarlink/sources/` (FTMS rower input) and `src/oarlink/protocols/antplus.py`. Proposal: investigate. [Fact] The freeze fix is in code derived from `ftmsreader.py`/`rowerdata.py`. [Not verified] Whether Oarlink's FTMS input keeps a stale heart rate from Rower Data when the rower stops sending it, and whether Oarlink reads its ANT+ stick before the first stroke. The rfkill and BlueZ parts: not needed ([Inference] Oarlink drives the dongle through Bumble).
- `e70e9c2`, `e3be75a`, `8b33930`, `f037414`: test tidy-up, merges, README. Not needed.

### SmartRowBridge (madooroy/SmartRowBridge, main)

Range checked: `727622d..origin/main` (6 commits, all 2026-12-21; head `4cd6b20`). [Fact] Oarlink ports `coach.py` and the web card.

- `1c9cfd3`, `acb6527`, `006a6c9`, `1eed679`, `4cd6b20` New in `coach.py`: `early_late()`, `judge_early_late()`, `early_late_findings()` and constants (`EARLY_LATE_*`, `FADE_*`): the row's minutes 3 to 18 against its last 15 minutes at matched power (peak force, rate, work per stroke, stall share, heart rate per watt, finish, length), for rows of 28 minutes or more, with a card in `web/index.html`, `tests/test_early_late.py`, `tools/early_late_check.py` and `tools/coach_replay.py`. Oarlink files: `src/oarlink/coach.py` (has `easy_drift` at line 1782, no `early_late`), `src/oarlink/web/coach.js`. Proposal: take over (mind Oarlink's own additions to ported files, see UPSTREAM.md). [Fact] Oarlink has no `early_late`. [Inference] It fits Oarlink's coach as it does upstream; the fix `acb6527` (compare against the Easy power, not the median) and the review fixes `006a6c9` should come with it, not the first commit alone.
- `7a18bf2` `docs/form-targets.md`: one line on drive order (body opens as the legs are nearly straight). Oarlink file: none ported. Proposal: not needed, unless Oarlink copies the form targets ([Not verified]).

### Open Rowing Monitor, main

Range checked: `502d077..origin/main`. [Fact] No new commits (head `502d077`).

### Open Rowing Monitor, development (0.9.8-In-Development)

Range checked: `c670e08..origin/0.9.8-In-Development`. [Fact] No new commits (head `c670e08`). Oarlink's pull requests #268, #269 and #270 were not taken in: [Fact] the branch head is unchanged. [Not verified] Their state on GitHub (the GitHub API was not reachable for them in this run).

### qdomyos-zwift (cagnulein/qdomyos-zwift, master)

Range checked: `47bdddc..origin/master`, limited to the paths of UPSTREAM.md (about 40 commits, most merges of one branch). [Fact] No rower driver (`src/devices/*rower*/`), `echelonconnectsport` or `kettlerclassicbike` file changed. Changes in `bluetooth.cpp`, `deviceregistry.cpp` and `tst/Devices/`:

- `df907cf5f` (2026-12-22) Detect more Sole/Spirit/Xterra (Dyaco) FTMS models, shared in `devices/dyacomodels.h`; for rowers `dyacoFtmsRowers()` matches the model name exactly or "MODEL - XXXX" (XXXX: 4 hex digits), registered in `deviceregistry.cpp` for the FTMS rower driver. Oarlink file: none specific; Oarlink's FTMS rower input is by service. Proposal: investigate. [Not verified] Whether Oarlink's name list or FTMS service scan already finds these Dyaco rowers (the rower list in `dyacomodels.h` was not read in full).
- Kettler Racer S bike (`e2d34082c` to `e30b25965`, a long branch; `kettlerracersbike`, BLE alias found by the Kettler GATT service `638af000-7bde-3e25-ffc5-9de9b2a0197a`, CSC speed fix), FitPro treadmill/bike protocol (`88041a046`, `6d01575d6`, `bec474902`, `58c702af1`), Merach S29C (`b69c3ae01`), virtual FTMS treadmill Stop/Pause, treadmill tiles and target zone steps. Proposal: not needed (not rowers, and not the Kettler classic protocol Oarlink ported; [Inference] the Racer S is a separate driver).
- DKN H2O AR TC174: [Fact] `default_dkn_h2o_ar_tc174` is still `false` in `src/qzsettings.h` and the setting is still used in `src/devices/bluetooth.cpp` (line 1379). Not standard yet; nothing to propose.

### Rowing Data Standard (main)

Range checked: `c16e66b..origin/main` (5 commits, 2026-11-16 to 2026-12-09; head `ec38f74`). [Fact] Version 1.0 was adopted on 8 December 2026; Oarlink follows 1.0-RC (`src/oarlink/fit.py` line 89 names v1.0-RC). Changes, with Oarlink's `RECORD_FIELDS`/`SESSION_FIELDS` as the reference:

- `d599173` PeakForcePositionNorm (field 17): scale 100, unit %, raw still 0 to 10000. [Fact] Oarlink writes scale 1, unit "" (`fit.py` line 102). Proposal: take over (change scale to 100 and unit to "%"; the raw values stay the same). [Inference] Without it a reader applying the new definition shows 0 to 10000 instead of 0 to 100 %.
- `d9cf2db` TimestampMs, record field 97 (UINT16, ms, 0 to 999, truncated, never rounded up), proposal 0002. [Fact] Oarlink has no field 97. Proposal: investigate. [Not verified] Whether Oarlink records stroke times better than a second (it writes one record per stroke).
- `19ecd53` native `power` is the average over the whole stroke cycle (catch to catch or finish to finish), all stroke metrics over the same cycle; `cycle_length16` likewise. Oarlink file: `fit.py` (`power=row["power_w"]`, line 475). Proposal: investigate. [Not verified] Which cycle `power_w` covers in Oarlink and whether it matches the other stroke fields.
- `ec38f74` Release 1.0 (text). Proposal: take over the version mention in `fit.py` and NOTICE after the maintainer's review. `a622540`: not needed.

### WaterRower A1 logger, FortiusANT, PyRow, Py3Row

[Fact] No new commits in any of them (heads `2c63159`, `0eee910`, `69dd5ad`, `3d614c9`).

### Libraries

- [Fact] Bumble: PyPI newest is still 0.0.236 (the pinned one). Git tags v0.0.237 (2026-11-10) and v0.0.238 (2026-12-11) exist, but are not on PyPI; neither contains PR #1058 (merged 17 Dec 2026, `4abdc35`) or PR #1061 (merged 22 Dec 2026, `5020365`). So still waiting for both. The GitHub API for the pull requests was refused by the network; the merge state is from the git log of the repository.
- [Fact] openant: PyPI newest is 1.3.4 (the pinned one). The master branch has 4 commits after tag v1.3.4 (latest `2838953`, 2026-12-15, among them `f5fb6cf` Node.remove_channel: unassign a closed channel). [Not verified] Whether these concern Oarlink's temporary workaround. No release yet.
- Constraints against PyPI, newer versions: anthropic 2.23.0 → 2.25.0; libusb-package 1.0.26.4 → 1.0.30.1. [Not verified] Vulnerabilities: api.osv.dev was refused by the network (403, no rule allows the host), so none are marked. All other packages in `deploy/constraints.txt` are at the newest PyPI version.

### Copied version numbers

- Firmware of a Concept2 PM5 (`FIRMWARE_REVISION`, now 178.067): [Not verified] The page https://www.concept2.com/support/monitors/pm5/firmware-timeline could not be read: the network refused the connection (agent proxy: HTTP 403, host not allowed). Not reported as unchanged. The maintainer should look at the "RowErgs" rows from 150.

## 2026-12-21

Summary: 75 new commits in PiRowFlo master, 16 in qdomyos-zwift (paths of interest), none in SmartRowBridge and Open Rowing Monitor; 5 are relevant for Oarlink. No library has a newer release than the pinned one.

### PiRowFlo (inonoob/pirowflo, master)

Range checked: `0a2dec3..origin/master` (75 commits including merges, 2026-12-13 to 2026-12-21). [Fact] Most are web page work (Trainings, Maintenance, athlete settings, zone bars, buttons), README and install scripts; Oarlink ports only `src/adapters/ftms/rowerdata.py` and the ANT+ files from this project. The relevant commits:

- `a88fa18` ANT+ FE state: READY (2) before the first stroke, IN_USE (3) while rowing, FINISHED (4) after the session is saved; before it sent IN_USE from the start, so a display could not see the change to IN_USE. Oarlink file: `src/oarlink/protocols/antplus.py` (line 33 `PAGE16_CAPABILITIES_STATE = 0x34`, fixed IN USE). Proposal: investigate. [Fact] Oarlink sends the FE state IN USE only. [Not verified] Whether Oarlink also sends FINISHED, and how watches react to READY (PiRowFlo's README reports a Forerunner 970 test result in `791ec5d`).
- `1f8e73c` FIT file: manufacturer of the real rower in `file_id` (WaterRower 118, Concept2 40, else Development 255), from the rower type or the Bluetooth name. Oarlink file: `src/oarlink/fit.py` (line 409 uses `MANUFACTURER_DEVELOPMENT`). Proposal: investigate. [Fact] Oarlink always writes Development. [Speculation] Garmin Connect might show a nicer source for a known rower; whether it matters for a third-party FIT writer is not known.
- `dc65cfa`, `a758733`, `5e9e7a5` Bluetooth adapter: switch it on before searching and retry a failed search; lift an rfkill soft block; with two USB dongles, one for the apps and one for the rower. Oarlink files: `src/oarlink/sources/ble_backend.py`, `ble_link.py` (Bumble on its own dongle). Proposal: not needed. [Inference] Oarlink drives the dongle through Bumble, not BlueZ, so the BlueZ and rfkill fixes do not apply. [Not verified] That the two-dongle split has no counterpart Oarlink needs.
- `ff73636` Devices: tablets and phones are found by name, not by their changing (random) address. Oarlink file: `src/oarlink/sources/scan.py`. Proposal: investigate. [Not verified] Whether Oarlink stores saved devices by address only.
- `2c93695`, `5a98b89` Trainings: jumps in the totals ignored, sessions under 30 s skipped, baseline from the rower's first real totals (not placeholder zeros). Oarlink file: `src/oarlink/session_views.py`, `fit.py`. Proposal: investigate. [Inference] Same class of problem (a first message with zero totals) could affect Oarlink's session start; [Not verified] whether it does.

Review (maintainer, 21 Dec 2026):

- `a88fa18` taken over in `3d554ef`: READY before the first stroke, IN USE while rowing, FINISHED after a reset or a two-minute pause.
- `1f8e73c` taken over in `3d554ef`: Concept2 or WaterRower in file_id when the source name shows it.
- `2c93695`, `5a98b89` not needed: Oarlink's sources report only the fields a rower sent (no placeholder zeros), the recording counts from the totals just before the first stroke, and a lasting jump is checked by `CounterTracker`.
- `ff73636` not needed: Oarlink stores addresses only for the strap, the seat pod and the Kettler, which keep a fixed address; rowers are found by service or name.
- `dc65cfa`, `a758733`, `5e9e7a5` not needed, as proposed.
- qdomyos-zwift PR #6128 (DKN H2O AR TC174): parked until someone with this rower asks.
- Bumble: PR #1058 was merged on 17 Dec 2026 but is not in a PyPI release yet (PyPI 0.0.236); PR #1061 is still open.

### SmartRowBridge (madooroy/SmartRowBridge, main)

Range checked: `727622d..origin/main`. [Fact] No new commits.

### Open Rowing Monitor, main

Range checked: `502d077..origin/main`. [Fact] No new commits.

### Open Rowing Monitor, development (0.9.8-In-Development)

Range checked: `c670e08..origin/0.9.8-In-Development`. [Fact] No new commits. [Fact] The branch head is still `c670e08` (Retile mode ts #237), so Oarlink's pull requests #268, #269 and #270 were not taken in (a log search of the branch for those numbers also finds nothing). [Not verified] Their state on GitHub (open, closed, or merged into another branch).

### qdomyos-zwift (cagnulein/qdomyos-zwift, master)

Range checked: `1c7c3bf..origin/master`, limited to the paths in UPSTREAM.md (16 commits, 2026-11-15 to 2026-12-21). Twelve of them are the T.Zone (target zone) hold on bikes and are not about rowers. The relevant ones:

- `be2714c`, `41762a4`, `0f89470`, `04d9d26`, merged in `47bdddc` (PR #6128): opt-in DKN H2O AR TC174 rower profile in `trxappgateusbrower` (new setting `dkn_h2o_ar_tc174`; `bluetooth.cpp` picks the rower driver for a "TC174" name when the setting is on, no FTMS service 0x1826 is present and the FTMS bike and rower settings are at default). Read-only: it answers the handshake, reads pace, cadence, distance and heart rate, estimates watts from pace and stroke totals from cadence and distance; ISSC service characteristics are checked before any write; tests in `tst/Devices/TestTrxAppGateUsRowerParser.cpp`. Oarlink file: `src/oarlink/rowers/iconsole.py` (ported from the same driver; no mention of DKN TC174, `profiles.py` has a `DKN_R320` flywheel profile only). Proposal: investigate. [Fact] Oarlink has no TC174 handling. [Inference] A DKN H2O AR rower named "TC174" would not be recognised by Oarlink, and it would clash with legacy "TC" bikes, which is why upstream gates it behind a setting. [Not verified] Whether Oarlink's name list takes a "TC" name as a bike, and whether anyone with this rower uses Oarlink.
- `bluetooth.cpp` otherwise only the above; no change to the other rower names. [Fact] No commit touched the other rower drivers, `echelonunlock.*` or `kettlerclassicprotocol.*`.

### Libraries

- Bumble: [Fact] PyPI newest 0.0.236, the pinned version; no newer release. [Not verified] State of pull requests #1058 and #1061: the GitHub API and web page were not reachable from this environment (access to google/bumble denied). Without a release it does not change the pin anyway.
- openant: [Fact] PyPI newest 1.3.4, the pinned version; nothing to drop.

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
