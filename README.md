<p align="center"><img src="https://raw.githubusercontent.com/oarlink/oarlink/main/docs/logo.svg" alt="Oarlink logo" width="160"></p>

# Oarlink

**Your rowing machine, in every app.** Oarlink runs on a Raspberry Pi beside your rower. It reads the rower, your heart-rate strap and optional sensors, and passes the data on to training apps, watches and platforms, at the same time. A built-in coach looks at your stroke while you row, Claude can write you a report on each session, and every session is saved and uploaded for you.

Website: [oarlink.nl](https://oarlink.nl) · Code: [github.com/oarlink/oarlink](https://github.com/oarlink/oarlink) · Licence: GPL-3.0

> **Status: early releases (0.1.x), being tested.** Oarlink runs every day on the author's Raspberry Pi 3B with a WaterRower, and each part is tried at the rower with the apps and watches named below. Settings and file formats may still change between versions. Install it from PyPI (see Install); updates then come through Settings. See [Status and help wanted](#status-and-help-wanted).

## Contents

- [What it does](#what-it-does)
- [The coach](#the-coach) (with Claude's report)
- [What you need](#what-you-need)
- [Install](#install)
- [First setup](#first-setup)
- [Connecting apps and watches](#connecting-apps-and-watches)
- [A Concept2](#a-concept2)
- [Rowers with their own protocol](#rowers-with-their-own-protocol)
- [A rower without electronics](#a-rower-without-electronics)
- [Sensors](#sensors)
- [Sessions and uploads](#sessions-and-uploads)
- [The web page](#the-web-page)
- [Peloton classes](#peloton-classes-optional) (optional)
- [MQTT and Home Assistant](#mqtt-and-home-assistant)
- [Batteries](#batteries)
- [Upkeep](#upkeep)
- [When something fails](#when-something-fails)
- [Privacy and security](#privacy-and-security)
- [Settings](#settings)
- [Command line](#command-line)
- [Status and help wanted](#status-and-help-wanted)
- [Development](#development)
- [Credits](#credits)
- [Sources](#sources)
- [Licence](#licence)

## What it does

| | |
|---|---|
| **Rowers** (one at a time, found automatically or chosen) | SmartRow pulley over Bluetooth · WaterRower S4 monitor over USB · Concept2 PM5 over Bluetooth, or a PM3, PM4 or PM5 over USB (RowErg, SkiErg, BikeErg) · any FTMS rower over Bluetooth (such as the WaterRower ComModule) · rowers with their own protocol: Domyos, Echelon, Sportstech, Sports Plus, Merach, FitShow, Pafers, iConsole, ProForm and NordicTrack, Kettler Coach S · a rower without electronics, by a sensor at its flywheel on the Pi's GPIO (as [Open Rowing Monitor](https://github.com/JaapvanEkris/openrowingmonitor) reads it) |
| **Apps and watches** (several at once) | Bluetooth FTMS rower (Zwift, Kinomap, EXR and others) · Bluetooth PM5 for Concept2 apps (ErgData, ErgZone) · ANT+ FE-C and heart rate (Garmin watches) · your rowing as a bike for bike apps and watches (FTMS bike, Cycling Power, Speed and Cadence) · a copy of the SmartRow pulley for the SmartRow app · MQTT (Home Assistant) |
| **Sensors** (optional, several at once) | heart rate from an ANT+ or Bluetooth strap (with beat-to-beat intervals for HRV from a Polar H10) · room temperature from an ANT+ sensor · a seat sensor for the coach (a TF-Luna lidar or a Quiske pod) · a phone on the handle |
| **Coach** | finds your harder efforts on its own, cues during them, sums each one up, and writes findings on the whole row; with a seat sensor it also times each part of the stroke and grades your technique; optionally Claude writes a report on each session, with a suggestion for the next one |
| **Sessions** | saved on the Pi, as FIT or TCX files, uploaded to intervals.icu and Strava |
| **Web page** | live numbers, the coach and your saved sessions on any phone or tablet on your Wi-Fi; setup and settings in the browser |

Oarlink both reads a Concept2 and looks like one: it reads a PM5 over Bluetooth, or a PM3, PM4 or PM5 over USB (see [A Concept2](#a-concept2)), and to Concept2 apps it looks like a PM5 itself, whatever the rower.

## The coach

The coach works from the force curve (today: a SmartRow pulley) and is on by default; without a force curve it does nothing. It has two parts: a coach on the Pi that cues you while you row, and, if you want, Claude writing a report after each session.

### While you row

- **Efforts**: it finds harder efforts on its own, cues during them (stronger finish, earlier push, longer strokes, better transition) and between them (your Easy stroke against the one saved from your last row), and sums each one up.
- **Findings on the whole row**: rhythm, W' balance, ladders, heart rate. They go into the session and into the uploads' description.
- **Planned workouts**: FIT workout files put in `/var/lib/oarlink/workouts` are followed, with a countdown and beeps.
- **Your numbers**: FTP, W' and heart-rate zones from Settings, or from intervals.icu once linked. Without an FTP, the power zones are set from today's Easy rowing once the warm-up is over.
- **With a seat sensor**: it times each part of the stroke, and grades five technique measures per stroke (rhythm, legs rhythm, legs stopped, style, legs speed) against targets for your stroke rate, at a level you choose (easy, moderate, challenging). Live on the page and in the session's report.
- **Curve shape**: a few numbers describe it, shown and collected but not judged, because there is no ideal curve: how full it is (average force against the peak) and how soon the force comes on at the catch.

The coach on the Pi is SmartRowBridge's coach, ported, with Oarlink's own additions (the technique measures and the pod as seat sensor).

### Claude's report after each session (optional)

Off by default. After each session Claude (Anthropic's API) reads the coach's numbers and writes a short report in your language: what went well, what to watch, and a suggestion for the next session. It puts the numbers in context: your own earlier sessions (up to eight, from the last six weeks), rowing research ([Kleshnev, 2020; Warmenhoven and others, 2018](#sources)), what sets a static rower apart from a boat, and training physiology such as heart-rate drift and W'. There is no ideal force curve, so Claude describes yours and compares it with your earlier rows, without grading it. It uses only the session's numbers, never invents one, names its sources, and gives no medical advice.

- **Set up**: an Anthropic API key on the Settings page, or `python -m oarlink --setup-claude`.
- **What leaves the Pi**: the session's totals and the coach's analysis, heart rate included; no force curves, strokes or beat-to-beat intervals.
- **Cost**: about 2 cents a session (Claude Opus 5.5, default effort). If a report fails, the session is still saved and uploaded, and the report is tried again later.

## What you need

**Required**

- A Raspberry Pi with Bluetooth and Wi-Fi, running **Raspberry Pi OS trixie** (Python 3.11 or newer). Tested on a **Raspberry Pi 3B**; other models should work but have not been tried.
- A rower Oarlink can read: a SmartRow pulley, a WaterRower S4 monitor (USB cable to the Pi), a Concept2 with a PM5 (Bluetooth or USB) or a PM3 or PM4 (USB), an FTMS rower, or any rower with a reed or Hall sensor at its flywheel wired to the Pi (see [A rower without electronics](#a-rower-without-electronics)).

**Recommended**

- A **Bluetooth 5 USB dongle** (tested: TP-Link UB500). With a dongle, each Bluetooth output is a device of its own and the Pi's built-in radio is left for the rower and the strap. Without one, the Pi's radio offers one output at a time (a setting).
- A **second dongle** if you use many apps at once. A UB500 offers at most three devices to apps (measured: it refuses a fourth); Oarlink puts each device on a dongle with room: with a second one the bike, the heart rate sensor and the copies for the SmartRow and Quiske apps go there, so the first keeps its room for the rowing apps, and a full dongle passes a device on to the other. A dongle plugged in later is used once nobody rows. A dongle can also read a source instead (the rower, the strap or the seat pod; Settings, Advanced), and is then not used for apps.
- An **ANT+ USB stick** (Dynastream ANTUSB2 or ANTUSB-m) for Garmin watches over ANT+, ANT+ straps and the temperature sensor.
- A **heart-rate strap**, ANT+ or Bluetooth. For HRV: a Bluetooth strap that sends beat-to-beat intervals, such as a Polar H10.

**For the coach**

- A **force curve**: a SmartRow pulley, a Concept2 PM, or a flywheel sensor (worked out from the flywheel's speed). Without one, the coach stays quiet.
- Optional, a **seat sensor**: a TF-Luna lidar behind the rails (USB serial), or a Quiske pod (an MbientLab MetaWear board) on the seat.

## Install

On the Pi, from PyPI:

```sh
sudo apt install python3-venv
python3 -m venv ~/oarlink-setup
~/oarlink-setup/bin/pip install oarlink
sudo ~/oarlink-setup/bin/oarlink-setup --enable
```

`~/oarlink-setup` holds only the installer; Oarlink itself goes into `/opt/oarlink`. Later updates come through Settings (**Updates**).

Or from a checkout of the repository (for development):

```sh
sudo apt install git
git clone https://github.com/oarlink/oarlink.git
cd oarlink
sudo sh deploy/install.sh --enable
```

The installer (`oarlink-setup` runs the same `deploy/install.sh`, shipped in the package):

- creates a service user `oarlink` (no login, no home);
- installs Oarlink into its own virtual environment in `/opt/oarlink`;
- writes default settings to `/etc/oarlink/settings.toml` (never overwrites existing ones);
- keeps saved sessions and workouts in `/var/lib/oarlink`;
- installs the systemd service, a udev rule for the ANT+ stick and a polkit rule so the web page can restart and shut down the Pi;
- with `--enable`, starts Oarlink now and at every boot.

Without `--enable` it installs but does not start: `sudo systemctl enable --now oarlink` starts it later.

Oarlink takes the Bluetooth dongle and the ANT+ stick for itself: stop other bridges (PiRowFlo, SmartRowBridge) before enabling it.

When it runs, open **http://\<your-pi's-name\>.local/** on a phone or tablet on the same Wi-Fi.

## First setup

The first visit to the web page sets Oarlink up step by step, all in the browser:

1. **A PIN** of 6 to 12 digits. It protects the settings and the session controls. A device stays logged in for six months, also across restarts.
2. **The rower**: automatic, or a specific one.
3. **Apps and watches**: which outputs to offer.
4. **Heart rate**: ANT+, Bluetooth, or both; optionally one specific strap.
5. **The coach**: FTP, W' and heart-rate zones, or taken from intervals.icu.
6. **Links**: intervals.icu, Strava and Claude, each optional.

Everything can be changed later on the Settings page.

## Connecting apps and watches

Start rowing or just turn the rower on; then, in the app, look for the device below.

| App or device | What to pick | Notes |
|---|---|---|
| Zwift, Kinomap, EXR and other rowing apps | **Oarlink** (FTMS rower) | Oarlink takes an app's targets (distance, time, energy, heart-rate zone time, stroke rate, power, heart rate, pace) and shows them on the live page. Resistance and inclination are declined. |
| ErgData, ErgZone and other Concept2 apps | **PM5 \<serial\> Row** | Just Row and workouts these apps program: distance, time, calories, intervals with rests, splits. A heart-rate strap the app passes on reaches Oarlink too. |
| Garmin watch with ANT+ FE-C | the rower in the watch's sensor list (ANT+) | Heart rate goes over ANT+ as well. |
| Bike apps, bike computers, watches without FTMS or FE-C (Garmin Venu, Vivoactive, Instinct) | **Oarlink Bike** | Off by default: turn on the FTMS bike, Cycling Power (CPS) and/or Speed and Cadence (CSC) in Settings. Speed comes from your pace, cadence is your stroke rate. Set the watch's wheel size to the one in Settings (2096 mm by default). |
| SmartRow app | the pulley's own name (the copy) | Needs a dongle. The app keeps working while Oarlink reads the pulley. |
| Apps that take heart rate only from a sensor of their own | **Oarlink HR** | Off by default: turn it on in Settings. Oarlink's heart rate (from any strap) as a Bluetooth heart rate sensor. Most rowing apps don't need it: they read the heart rate from Oarlink or Oarlink Bike. |
| Garmin watch with a Connect IQ rowing app | in the app: the pulley's copy, or **Oarlink** | Tried with Rower.IQ on a Fenix: pace, stroke rate, distance, work per stroke and force came through; it picks the pulley's copy for the force curve. In Garmin Connect the activity came without its distance (Rower.IQ fills its own fields). |
| Quiske app | **\<pod's name\> Oarlink** | With the pod as seat sensor and a dongle. The pod takes one app at a time; through the copy, the app's commands reach the pod and its data reach the app untouched, while Oarlink reads along. |

## A Concept2

Oarlink reads a **PM5** over Bluetooth: a RowErg, SkiErg or BikeErg. Choose **Concept2 PM5** as the rower, or leave it on automatic: a PM5 is found by its advertisement. Oarlink reads the PM5's own numbers (time, distance, strokes, pace, power, calories, heart rate from the strap paired with the PM5) and the force curve after each drive, so the coach works on it. Nothing is written to the PM5 but its status rate: workouts are set on the PM5 or by an app.

Whether a PM5 lets an app on a phone stay connected while Oarlink reads it is not known yet. Concept2 apps can take their data from Oarlink's own PM5 instead; they then see two PM5s, the real one and Oarlink's.

A **PM3, PM4 or PM5 on a USB cable** works too: plug the PM's USB cable into the Pi and choose **Concept2 PM3, PM4 or PM5 (USB cable)**, or leave it on automatic. Oarlink asks the PM ten times a second for the same numbers and the force curve (CSAFE, as Concept2 describes it for the PM3, PM4 and PM5). The installer adds a udev rule that lets Oarlink use the PM; after installing, plug the PM in again if it was already in.

Neither has been tried on a real PM yet: the PM5 over Bluetooth was tried against Oarlink's own PM5, the USB route against the examples in Concept2's definition. See [Status and help wanted](#status-and-help-wanted).

## Rowers with their own protocol

Many rowers don't speak FTMS but a protocol of their maker's. Oarlink reads the ones [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift) reads, ported from it:

| Rower | Recognised by | Chosen how |
|---|---|---|
| FTMS rowers that don't say so in their advertisement (KingSmith, Yosuda, Merach, Yesoul, Kayakpro, Sportstech PROwer and others) | their names | automatically, as an FTMS rower |
| Domyos (older consoles; newer Decathlon rowers are FTMS) | `DOMYOS-ROW`, `DOMYOS-WR` | automatically |
| Echelon | `ECH-ROW`, `ROWSPORT`, `ROW-7S-`, `ROW-S` | automatically |
| Sportstech | `EW-ST-` | automatically |
| Sports Plus | `CARE...`, `VMAX...` | automatically |
| Merach R28, R02 (FitPlus) | `MRK-R28-`, `MRK-R02-`, `XWROW-` | automatically |
| ProForm and NordicTrack on iFit Bluetooth | `I_RW` | automatically (the usual model); the Sport RL, 750R and Sport RL PFRW48120 in Settings |
| FitShow | `FS-` (shared with bikes and treadmills) | in Settings |
| Pafers | `PAFERS_` (shared with treadmills) | in Settings |
| iConsole and Merach NovaRow R50 | `I-CONSOLE+`, `MRK-R11S-` | in Settings (automatically, the R50 is read as FTMS) |
| Kettler Coach S (classic Bluetooth) | its address | in Settings: pair it with the Pi once (`bluetoothctl`: pair, trust), put its address under Rower address |
| NordicTrack with an iFit tablet in the console | iFit's log | in Settings: the tablet's IP address with ADB debugging on (needs `sudo apt install adb`), or the QZ Companion app on the tablet sending to the Pi |

These rowers send fewer numbers than a SmartRow or a Concept2: where a rower leaves out distance, strokes or calories, Oarlink counts them from speed, stroke rate and power over time, and works out power from pace (or pace from power) the way Concept2 does, as qdomyos-zwift does. Oarlink never changes a rower's resistance. Newer Echelon rowers ask for an answer to a challenge before they send anything; Oarlink answers it as qdomyos-zwift does (the method was found by Christian Emerson).

None of these has been tried by Oarlink on a real rower yet; the decoding is checked against qdomyos-zwift's own tests and captures where it has them. See [Status and help wanted](#status-and-help-wanted).

## A rower without electronics

Any rower with a flywheel can join with a sensor that gives a pulse each time a magnet on the flywheel passes: a reed switch or a Hall sensor, wired as for [Open Rowing Monitor](https://github.com/JaapvanEkris/openrowingmonitor) (its `docs/hardware_setup_*.md`): between **GPIO 17** (pin 11) and **ground** (pin 9), with the Pi's own pull-up. Oarlink works the pulses out with Open Rowing Monitor's physics, ported to Python: strokes, distance, pace, power, the drag factor and the force curve, so the coach works on it too.

In Settings, choose **Sensor at the flywheel** as the rower. Then say which rower it is in `/etc/oarlink/settings.toml`:

```toml
[flywheel]
profile = "Sportstech_WRX700"
# rower_settings = "flywheelInertia=0.72, dragFactor=32000"   # own values, with ORM's names
# gpio_pin = 17
# flank = "rising"        # rising, falling or both
# debounce_us = 50
# capture = "/var/lib/oarlink/flywheel.csv"   # keep every pulse, to replay or share
```

The profiles are Open Rowing Monitor's: `Concept2_Model_C`, `Concept2_RowErg`, `DKN_R320`, `ForceUSA_R3`, `Generic_Air_Rower`, `KayakFirst_Blue`, `Merach_R50`, `NordicTrack_RX800`, `Oartec_Slider`, `Schwinn_Windrigger`, `Sportstech_WRX700`, `Topiom_V2`, `virtufit`, and `DEFAULT`. For another rower, start from the closest one and find its values as Open Rowing Monitor's `docs/rower_settings.md` explains; values set in Open Rowing Monitor's `config.js` carry over with the same names. Restart Oarlink after a change.

A recording replays without a sensor, Open Rowing Monitor's own included: `--source replay --replay FILE --replay-kind flywheel`, with `[flywheel] profile` set to that rower.

Notes:

- It reads the pin through the kernel (libgpiod), which stamps each pulse, so a busy Pi doesn't change the measured times. The `gpiod` package comes with the install on 64-bit Raspberry Pi OS; on 32-bit, install it in Oarlink's venv yourself.
- The physics take some of the Pi's time: on a Pi 3B, a rower with 6 magnets (a Concept2) takes about a third of it while rowing; rowers with 1 or 2 magnets take very little.
- Tested against Open Rowing Monitor's recordings of 13 rowers (the same strokes, distances and power), not yet on a real rower wired to a Pi. See [Status and help wanted](#status-and-help-wanted).

## Sensors

### Heart rate

- **ANT+ strap**: any number of devices can listen; no limit on connections.
- **Bluetooth strap**: gives beat-to-beat intervals (HRV) when the strap sends them, such as a Polar H10. The strap needs a free Bluetooth connection: an H10 takes two, so a watch and a phone app already on it leave none for Oarlink.
- Oarlink takes a Bluetooth strap it used before at any signal, and a new one only close by (-80 dBm or stronger), so it won't pick up a passer-by's watch. A strap named in Settings is the only one it takes.
- While an ANT+ strap gives the heart rate, Oarlink leaves the Bluetooth strap alone: the Pi's own radio also carries the rower and the seat pod, and a strap on it as well caused gaps in the rower's data. A setting keeps it connected, for HRV.
- Heart rate can also come from a Concept2 app (passed on to the PM5) or from the rower's monitor (an S4, or an FTMS rower that sends it).

### Room temperature

An ANT+ temperature sensor beside the rower (such as a Garmin Tempe). The temperature goes into the session, the FIT file and the coach's report.

### Seat sensor

For the coach's stroke timing and technique measures:

- a **TF-Luna lidar** behind the rails, on a USB serial adapter;
- a **Quiske pod** (an MbientLab MetaWear board) on the seat. Tried live: a few metres from the Pi its signal is weak. The gaps in its seat positions when rowing on without a pause at the back were in Oarlink's tracking, and are fixed. The technique measures also need the drive's timing, which a SmartRow without its V3 records does not send; this is being worked on.

The seat positions are saved beside each session as `<id>.seat.csv`; with the pod also its accelerometer samples as `<id>.pod.csv` (the newest 30), so a session's positions can be worked out again. The log says per session how many strokes the pod's tracking worked out and why any were lost.

### Phone on the handle

For rowers without a SmartRow: a phone strapped to the handle sends its motion, which Oarlink puts on its own clock and saves with the session. In the web page's menu, **Phone on handle** shows a QR code; the phone opens the page over https (Oarlink's own certificate, accepted once) and taps Start. The free phyphox app works too (setting `handle.phyphox`). Timing the stroke from the phone comes after a recording of real rowing with it.

## Sessions and uploads

Every session is saved on the Pi. A running session is written every minute.

- **Files**: FIT (the coach's efforts as laps, the Rowing Data Standard's per-stroke fields such as force curve, drive length and work, and beat-to-beat intervals from a strap that sends them) or TCX: `python -m oarlink --fit ID OUT`, `--tcx ID OUT`.
- **intervals.icu**: as an activity with the coach's efforts as its intervals; or, when the row reaches intervals.icu from Strava, as a note in the calendar. Link it on the Settings page with your API key, or `python -m oarlink --setup-intervals`.
- **Strava**: with your own Strava API application, whose callback domain is the Pi's address. Link it on the Settings page, or `python -m oarlink --setup-strava`.
- **TrainingPeaks**: no direct upload (TrainingPeaks only takes uploads from approved partners), but FitnessSyncer can pass activities on from intervals.icu. Tested with a free account: distance, time, pace, calories, power, heart rate, stroke rate (as cadence), temperature and laps arrived.
- **Concept2 Logbook**: not possible; it only accepts results rowed on Concept2 machines.
- **Drills**: mark the session being rowed as drills, and it is saved and uploaded without the coach's analysis. You can also discard it, or finish it so it is uploaded at once.

## The web page

Port 80, on any phone or tablet on the same Wi-Fi. SmartRowBridge's page, ported, with Oarlink's additions (technique tiles, an app's targets, Claude's report and the Settings page).

- **Live**: one layout for the whole row. A banner says what you row now (warming up, Easy, interval 2, recovery, or a workout's step with its target); watts, rate, pace and time stay in their places; a table lists the intervals (time, watts, pace, rate, heart rate, shape). Power and heart-rate zones, and with the coach the force curve over your Easy shape, the cue and each effort's summary.
- **Saved sessions**: the session over time (watts and heart rate, the efforts shaded), intervals and rests as a table, what the coach saw, pictures for Strava.
- **Progress**: over weeks, with bests so far (fastest 500 m to 5 km, best 1-, 5- and 20-minute power, anywhere inside a row) and a steadiness score for Easy rowing.
- **Settings** (behind the PIN): every setting, restarting Oarlink and shutting down the Pi. Bluetooth radios shows, before you save, what goes on which radio with the choices on the page and what has no place (three devices for apps per dongle, one on the Pi's own radio without a dongle). Under Details, each Bluetooth device per dongle and what it does now: connected, offered, waiting, or no place.
- **Classes** (optional): Peloton's row classes, ranked by their class plans; see [Peloton classes](#peloton-classes-optional).
- **Alerts**: what needs you (a radio missing, a card full, a device with no place on the dongle) shows in a red bar until it is solved.

## Peloton classes (optional)

Off by default, and not tried by us: the Peloton app isn't available in the Netherlands, where Oarlink is made. Ported from [SmartRowBridge](https://github.com/madooroy/SmartRowBridge). See [Status and help wanted](#status-and-help-wanted).

With your own Peloton membership, the coach page gets a Classes view: Peloton's row classes ranked by their class plans.

- **Per class**: its skyline (the plan from start to finish, each block's height and colour its pace level, drills shaded), the time at each level, the longest hard block, Max sprints, the stroke rates it asks for, an intensity worked out from the plan (each minute weighted by its level, as cycling's intensity factor) and the load.
- **Finding one**: by length, instructor, class type, the part of the stroke a drill class works on, a Stroke Rate Row's rate, how much is Challenging or Max; classes you took (linked to Oarlink's own session of that row) or bookmarked; the classes most like one you liked; and two classes that add up to a longer row.
- **intervals.icu**: a planned row on its calendar whose description links a Peloton class gets that class's skyline as steps (`[peloton] calendar`). For planning only: Oarlink follows a planned workout from a FIT file in the workouts folder, never from the calendar.

To set it up:

1. Run `sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --setup-peloton` and follow what it says: sign in at members.onepeloton.com in a private browser window, paste one line into the browser's console, and paste what it prints. Oarlink checks it with Peloton and keeps it in `/etc/oarlink/peloton-auth.json`, readable only by Oarlink. Your password never reaches Oarlink.
2. Set `[peloton] enabled = true` on the Settings page or in the settings file, and restart Oarlink.
3. Fetch the classes once: `... --peloton update` (one request a second, one per class, so this takes a while). After that Oarlink keeps them current: your history within half an hour after a row, new classes early on Sunday, the calendar every morning.

Oarlink uses Peloton's unofficial members API, gently (one request a second, waiting when Peloton is busy) and only with your own sign-in. Keep the classes and their plans for yourself: they are Peloton's. When Peloton no longer accepts the sign-in, the Classes view says so: run step 1 again. `--peloton forget` deletes the saved sign-in.

## MQTT and Home Assistant

Off by default. Oarlink publishes `<topic>/metrics`, `<topic>/status` (with a last will) and `<topic>/batteries` (retained) to your broker, `oarlink` as topic by default. Set the broker in Settings; save its password with `python -m oarlink --setup-mqtt`. TLS is supported.

## Batteries

The heart-rate strap, the seat pod and the ANT+ temperature sensor report their battery. Settings lists them; the page shows a bar for a low one (20 % or less) before and after rowing, and while rowing only for a nearly empty one (10 % or less); the session's findings name the low ones. The pod is read at the start of each session. An ANT+ strap is listed with its device number. A sensor not heard for two days is shown as not seen and gives no warning; after a week it leaves the list.

**WaterRower S4**: it reports no battery and stays on while its USB cable is in, even after Oarlink lets go of it, so its batteries run down. Pull the USB cable from the S4 after rowing, and put it back before the next session.

## Upkeep

| Task | Command |
|---|---|
| Logs | `journalctl -u oarlink -f` |
| Restart | `sudo systemctl restart oarlink` (or Settings on the page) |
| Health check (changes nothing) | `sudo bash deploy/health_check.sh` |
| Backup of sessions, workouts and settings (no keys, tokens or PIN hash) | `sudo bash deploy/backup.sh` |
| Update | Settings, **Updates**: Oarlink looks on PyPI once a day and shows a new version with what's new; **Install** puts it in and restarts, **Back to** returns to the version before. From a checkout instead: `git pull && sudo sh deploy/install.sh` |
| Wi-Fi watchdog (installed with Oarlink, on with `--enable`) | pings the router once a minute and reconnects Wi-Fi after two silent minutes: a Pi can drop off a mesh network without noticing |
| Hold it off without uninstalling | `sudo touch /etc/oarlink/disabled` |
| Uninstall (keeps settings) | `sudo ~/oarlink-setup/bin/oarlink-setup --uninstall` (from a checkout: `sudo sh deploy/install.sh --uninstall`) |
| Uninstall everything | the same with `--uninstall --purge` |

**Updates without sudo's password**: `sudo sh deploy/allow_user.sh <user>` lets one user restart Oarlink and install a new wheel (put in `/var/tmp/oarlink-update`, then `sudo oarlink-update`) without typing a password. It is limited to those commands; read the script's header for what it gives away. `--undo <user>` takes it back.

## When something fails

Oarlink keeps running where it can:

- An output that won't start (a dongle in use) is left out; the rest runs.
- A session that can't be written (SD card full or read-only) is kept in memory and written as soon as it can; the page says it is not saved. Each write is on the card before it replaces the last.
- A damaged settings file is kept as `settings.toml.bad`, and what still reads in it (the PIN first) is used.
- A radio named in the settings that isn't there gives way to the automatic choice.
- A background job (the strap, the uploads, the phone on the handle) that fails is started again; a refused Bluetooth scan is tried again.

**Common questions**

- *The app doesn't see Oarlink.* Check the page's red bar and `journalctl -u oarlink`. With many apps the dongles may be full (the red bar names what has no place): add a dongle or turn off outputs you don't use.
- *No heart rate from my Bluetooth strap.* A watch or phone app may hold its connections. Use ANT+, or disconnect one of them.
- *A Garmin watch doesn't find the bike.* Turn on CPS and CSC in Settings; they are off by default.

## Privacy and security

- Everything stays on the Pi unless you link a service. Uploads go only to intervals.icu, Strava and Anthropic (Claude's report), each only once you set it up.
- Keys and tokens are stored in `/etc/oarlink`, readable only by the service user. The PIN is stored as a scrypt hash.
- The service runs as its own user, with only the capabilities it needs (Bluetooth radios and port 80) and a read-only system.
- Updates from Settings only install a release from PyPI, after checking the download against the SHA-256 PyPI lists for it, and only when someone with the PIN asks; Oarlink never installs one by itself. The service can't change its own installation: a small systemd unit (`oarlink-update.path`) installs the checked file into Oarlink's venv as the service user and restarts it.
- The web page is plain http on your own network; the phone-on-handle page uses https with Oarlink's own certificate (browsers only give motion sensors to secure pages).

## Settings

All settings live in `/etc/oarlink/settings.toml` and can be changed on the Settings page. The sections:

| Section | What it holds |
|---|---|
| `source` | the rower: `auto`, `smartrow`, `s4`, `pm5` (Bluetooth), `pm_usb` (PM3, PM4 or PM5 on USB), `ftms`, `flywheel`, or one of the [rowers with their own protocol](#rowers-with-their-own-protocol) (`ble_rower` for any found automatically, `domyos`, `echelon`, `sportstech`, `sportsplus`, `fitplus`, `proform`, `proform_sport_rl`, `proform_750r`, `proform_pfrw48120`, `fitshow`, `pafers`, `iconsole`, `kettler`, `nordictrack`); optionally one rower's address; the Kettler's RFCOMM channel |
| `flywheel` | with a flywheel sensor: the rower's profile, own values, the GPIO pin and edge, a recording of the pulses |
| `heart_rate` | ANT+ and Bluetooth strap on or off; one specific strap |
| `temperature` | the ANT+ temperature sensor |
| `outputs` | FTMS, PM5, ANT+, bike (FTMS bike, CPS, CSC), wheel size, the SmartRow and pod copies, the device name |
| `radio` | which radio is for the rower and strap, which for the apps, and the second dongle (`auto` by default); a radio of its own for the rower, the strap or the seat pod (`rower`, `strap`, `seat_pod`: a MAC address) |
| `web` | the page's port and the PIN hash |
| `handle` | the phone on the handle, its https port, phyphox |
| `sessions` | saving sessions and where |
| `uploads` | intervals.icu (as activity or note) and Strava |
| `coach` | on or off, FTP, W', heart-rate zones, cue sensitivity, workouts folder, seat sensor, technique level |
| `mqtt` | broker, port, TLS, user, topic |
| `claude` | on or off, model, effort, language |
| `peloton` | Peloton's classes on the coach page, off by default; their skylines on the intervals.icu calendar |

## Command line

Run as the service user, for example `sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink ...`:

| Option | What it does |
|---|---|
| `--set-pin` | choose the web page PIN |
| `--setup-intervals`, `--setup-strava` | link intervals.icu or Strava |
| `--setup-claude` | save an Anthropic API key |
| `--setup-mqtt` | save the MQTT broker's password |
| `--setup-peloton` | save your Peloton sign-in (see [Peloton classes](#peloton-classes-optional)) |
| `--peloton test`, `forget`, `update`, `history`, `index`, `calendar` | check or delete the Peloton sign-in; fetch new classes, your history, or rebuild the Classes view's list; show the skylines the calendar would get |
| `--upload ID` | send a saved session to every linked service |
| `--fit ID OUT`, `--tcx ID OUT` | write a saved session as a FIT or TCX file |
| `--source KIND` | use this rower for this run |
| `--replay FILE --replay-kind KIND` | play back a capture (with `--speed`, `--loop`); `flywheel` for an Open Rowing Monitor recording |
| `--s4-capture FILE` | with the S4: also write every S4 line to a file |
| `--no-web` | run without the web page |
| `--config FILE` | another settings file |
| `-v`, `--version` | more logging; the version |

## Status and help wanted

Oarlink is being tested on one setup: a Raspberry Pi 3B with a WaterRower, read by a SmartRow pulley, the S4 monitor or the ComModule. It is meant for everyone, and some setups aren't in the author's home. If you have one of these, a short report in an issue helps a lot (what you used, what worked, and the log from `journalctl -u oarlink`):

- **MQTT with a real broker** (Home Assistant's Mosquitto add-on, Node-RED). Tried only against a test broker.
- **Other Raspberry Pi models** than the 3B, and Bluetooth dongles other than the TP-Link UB500.
- **Other rowers**: FTMS rowers other than the WaterRower ComModule, and S4 monitors that show no "WR" product text over USB.
- **A Concept2 PM5** (RowErg, SkiErg or BikeErg). Oarlink reads a PM5 over Bluetooth, force curve included (see [A Concept2](#a-concept2)), built on Concept2's interface definition and tried only against Oarlink's own PM5. A PM3, PM4 or PM5 on a USB cable is read too, tried only against Concept2's examples. Tell us how it went on a real one, with the PM's model and firmware version (Oarlink logs them). For the PM5, a recording also helps a lot: open [pm5-dump](https://ergarcade.github.io/pm5-dump) in Chrome on a computer, connect it to your PM5, select all messages (the force curve too), row a few minutes with some harder strokes, and attach the JSON file and the PM5's firmware version to an issue.
- **A rower with a flywheel sensor** (a reed or Hall sensor with a magnet on the flywheel, as [Open Rowing Monitor](https://github.com/JaapvanEkris/openrowingmonitor) uses: Concept2 Model B to E, NordicTrack RX800, Schwinn Windrigger, Merach R50, Sportstech WRX700 and others). Oarlink reads it on the Pi's GPIO (see [A rower without electronics](#a-rower-without-electronics)), tested so far only with Open Rowing Monitor's recordings. If you have one wired up, tell us how it went, with your rower's make and model and a recording of the pulses (`[flywheel] capture`).
- **Rowers with their own protocol** (Domyos, Echelon, Sportstech, Sports Plus, Merach, FitShow, Pafers, iConsole, ProForm and NordicTrack, Kettler Coach S; see [Rowers with their own protocol](#rowers-with-their-own-protocol)): read as qdomyos-zwift reads them, not yet tried on a real one. Tell us how it went, with the make and model and the log from `journalctl -u oarlink`.
- **Peloton classes** (see [Peloton classes](#peloton-classes-optional)): ported from SmartRowBridge, not tried with Oarlink, as the Peloton app isn't available in the Netherlands. With a membership, tell us how it went: the setup, the Classes view, and the log from `journalctl -u oarlink`.
- **Watches**: Garmins without ANT+ FE-C (Venu, Vivoactive, Instinct) on Oarlink Bike, and watches of other brands.
- **Bike apps and bike computers** on Oarlink Bike: TrainerRoad, Rouvy, MyWhoosh, Garmin Edge, Wahoo. Does yours take FTMS, CPS and CSC together, or only one?

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e .[dev]
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
```

Optional extras: `ble`, `ant`, `s4`, `web`, `claude` (the installer takes all of them).

**Layout**

```
src/oarlink/
  metrics.py          shared data model: Sample, StrokeEvent, Metrics, Capabilities
  session.py          session manager: totals, reset, rollover, standstill, heart rate
  coach.py            interval coach: efforts, live cues, summaries from the force curve
  coach_history.py    what the coach learns from saved rows (Easy stroke, usual finish)
  coach_report.py     the coach's report as text, for the uploads
  rhythm.py, phases.py, steps.py, seat.py, workout.py
                      rhythm, stroke parts, ladders and W' balance, seat sensor, planned workouts
  technique.py        the technique measures per stroke
  seat_pod.py         the pod on the seat as seat sensor
  handle.py           a phone on the handle
  claude_report.py    Claude's report
  recording.py        saved sessions
  session_views.py    saved sessions as the web page reads them
  fit.py, tcxfile.py, activity.py
                      FIT and TCX files, and the laps they share
  uploads.py          intervals.icu and Strava
  sources/            the rowers and sensors
  protocols/          pure encoders and decoders, no radio or USB (FTMS, PM5, cycling, MQTT, SmartRow, S4)
  outputs/            the apps' radio and each output (FTMS, PM5, bike, CPS/CSC, heart rate sensor, MQTT, coach, copies)
  web/                the web pages
deploy/               installer, service, udev and polkit rules, upkeep scripts
tests/                unit and replay tests
```

Pull requests are welcome. Please run the tests and checks above first; the CI runs the same.

## Credits

Oarlink stands on the work of others, ported or rewritten with thanks:

- [SmartRowBridge](https://github.com/madooroy/SmartRowBridge): the SmartRow protocol, the coach and the web page.
- [PiRowFlo](https://github.com/inonoob/pirowflo): the FTMS rower input and the ANT+ outputs (after [FortiusANT](https://github.com/WouterJD/FortiusANT)).
- [Open Rowing Monitor](https://github.com/JaapvanEkris/openrowingmonitor): the physics of a flywheel and the rower profiles, the PM5 interface, cycling profiles, MQTT and session ideas.
- [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift): SmartRow identifiers, and the protocols of the rowers with their own (Domyos, Echelon, Sportstech, Sports Plus, Merach, FitShow, Pafers, iConsole, ProForm, NordicTrack, Kettler); Christian Emerson for Echelon's challenge.
- [PyRow](https://github.com/wemakewaves/PyRow) and [Py3Row](https://github.com/droogmic/Py3Row): reading a Concept2 PM over USB.
- Libraries: [Bumble](https://github.com/google/bumble), [bleak](https://github.com/hbldh/bleak), [openant](https://github.com/Tigge/openant), [aiohttp](https://github.com/aio-libs/aiohttp), [segno](https://github.com/heuer/segno), [pyserial](https://github.com/pyserial/pyserial), [libgpiod](https://git.kernel.org/pub/scm/libs/libgpiod/libgpiod.git), [anthropic](https://github.com/anthropics/anthropic-sdk-python).

[`NOTICE.md`](https://github.com/oarlink/oarlink/blob/main/NOTICE.md) lists where each part comes from, file by file.

## Sources

The coach and Claude's report draw on:

- Kleshnev, V. (2020). *The Biomechanics of Rowing* (2nd edition). The Crowood Press. [Amazon](https://www.amazon.com/dp/1785007777)
- Warmenhoven, J., Cobley, S., Draper, C. and Smith, R. (2018). Over 50 years of researching force profiles in rowing: what do we know? *Sports Medicine*, 48, 2703-2714. [doi:10.1007/s40279-018-0992-3](https://doi.org/10.1007/s40279-018-0992-3)

## Licence

GPL-3.0-only. See [`LICENSE`](https://github.com/oarlink/oarlink/blob/main/LICENSE) and [`NOTICE.md`](https://github.com/oarlink/oarlink/blob/main/NOTICE.md).
