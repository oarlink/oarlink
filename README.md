<p align="center"><img src="https://raw.githubusercontent.com/oarlink/oarlink/main/docs/logo.svg" alt="" width="140"></p>

<h1 align="center">Oarlink</h1>

<p align="center"><b>Your rowing machine, in every app.</b><br>
A Raspberry Pi beside your rower that reads it, coaches you, and passes everything on to your apps and watches at the same time.</p>

<p align="center">
<a href="https://github.com/oarlink/oarlink/actions/workflows/ci.yml"><img src="https://github.com/oarlink/oarlink/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
<a href="https://pypi.org/project/oarlink/"><img src="https://img.shields.io/pypi/v/oarlink" alt="PyPI version"></a>
<img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11 or newer">
<a href="https://github.com/oarlink/oarlink/blob/main/LICENSE"><img src="https://img.shields.io/badge/licence-GPL--3.0-blue" alt="Licence: GPL-3.0"></a>
</p>

<p align="center"><a href="https://oarlink.nl">oarlink.nl</a> · <a href="#quick-start">Quick start</a> · <a href="https://github.com/oarlink/oarlink/blob/main/docs/README.md">Documentation</a> · <a href="#help-wanted">Help wanted</a></p>

<p align="center"><img src="https://raw.githubusercontent.com/oarlink/oarlink/main/docs/screenshots/live.png" alt="The live screen on a tablet during a hard effort: watts, stroke rate, pace and time in large figures, the power zone, the coach's verdict Looks good, the force curve of the last stroke, the rhythm of drive and recovery, the heart rate, and a list of the intervals so far." width="800"></p>

> **Tried on one setup.** Oarlink is in daily use on a Raspberry Pi 3B with a WaterRower. Support for other rowers is built from their makers' or other projects' descriptions, and waits for someone to try it: see [Help wanted](#help-wanted).

## Why Oarlink

Most rowing machines talk to one app at a time, and each app wants its own connection. Oarlink sits in between: it reads your rower, your heart-rate strap and any sensors once, and offers them to everything you use at the same time. Zwift on the tablet, your Garmin on your wrist, ErgData on your phone, and your sessions saved and uploaded to intervals.icu and Strava when you stop.

- **One rower, many apps.** Your rower shows up as a Concept2 PM5 (ErgData, ErgZone), as a Bluetooth rower (Zwift, Kinomap, EXR), over ANT+ for Garmin watches, and as a bike for bike apps and watches that don't know rowing.
- **A coach that watches your stroke.** It finds your harder efforts by itself, cues you during them, and sums up each session. With a seat sensor or a phone on the handle it also times the parts of the stroke.
- **Every session kept.** Saved on the Pi as FIT and TCX, uploaded to intervals.icu and Strava, with progress over weeks on the web page. Download them all as one file, and put them back on another Pi.
- **For everyone at home.** Does more than one person row? Tap your tile before you row: everyone has their own sessions, progress, coach and links.
- **Set up in the browser.** Open the Pi's page on your tablet: a short setup, then a live screen to row with. No app to install. In English, Dutch or German, as your browser is set; [another language](https://github.com/oarlink/oarlink/blob/main/CONTRIBUTING.md#languages) is one file to translate.
- **Yours.** Everything stays on the Pi unless you link a service. Open source, GPL-3.0.

<p align="center">
<img src="https://raw.githubusercontent.com/oarlink/oarlink/main/docs/screenshots/session.png" alt="A saved session: a chart of power and heart rate with four shaded efforts, and a table with each interval's time, watts, distance, pace, stroke rate, heart rate and shape." width="560">
<img src="https://raw.githubusercontent.com/oarlink/oarlink/main/docs/screenshots/setup.png" alt="The setup on a phone, at the step Apps: switches for ErgData and ErgZone, Zwift, Kinomap, EXR and CityRow, and a Garmin or other ANT+ watch are on; the SmartRow app is off." width="169">
</p>

<p align="center"><sub>A session afterwards, and the setup on a phone. The pictures show an invented training.</sub></p>

## What it works with

| Kind | What works |
|---|---|
| **Rowers** | WaterRower S4 monitor (USB), A1 monitor (its sensor cable) and ComModule · SmartRow pulley · Concept2 PM5 (Bluetooth) and PM3, PM4 or PM5 (USB) · Domyos, Echelon, First Degree Fitness, FitShow, iConsole, Kettler, Merach, NordicTrack, Pafers, ProForm, Skandika Venn, SportPlus, Sportstech, Technogym SkillRow · any other Bluetooth rower (FTMS) · a rower without electronics, with a sensor at its flywheel. [Details](https://github.com/oarlink/oarlink/blob/main/docs/rowers.md) |
| **Apps and watches** | ErgData, ErgZone and other apps for a Concept2 · Zwift, Kinomap, EXR and other apps for a Bluetooth rower · Garmin over ANT+ · bike apps and watches (FTMS bike, Cycling Power, Speed and Cadence) · the SmartRow and Quiske apps beside Oarlink · Home Assistant over MQTT. [Details](https://github.com/oarlink/oarlink/blob/main/docs/apps.md) |
| **Sensors** (optional) | heart rate from an ANT+ or Bluetooth strap, with HRV · room temperature · a seat sensor (lidar or Quiske pod) · a phone on the handle, which times your strokes and draws them while you row. [Details](https://github.com/oarlink/oarlink/blob/main/docs/sensors.md) |
| **Services** (optional) | intervals.icu · Strava · Claude's report on each session · your sessions for an AI assistant (MCP) · Peloton's row classes. [Details](https://github.com/oarlink/oarlink/blob/main/docs/sessions.md) |

## Quick start

**You need** a Raspberry Pi with Bluetooth and Wi-Fi on Raspberry Pi OS (trixie, Python 3.11 or newer) and a rower from the list above. A **Bluetooth 5 USB dongle** (tested: TP-Link UB500) is strongly recommended: without one, apps can see only one device of Oarlink's at a time. An **ANT+ USB stick** adds Garmin watches over ANT+. [More on hardware](https://github.com/oarlink/oarlink/blob/main/docs/install.md#what-you-need)

**The easy way:** open the [Oarlink SD card image](https://github.com/oarlink/oarlink/releases/latest/download/oarlink.rpi-imager-manifest) in Raspberry Pi Imager 2, fill in the name `oarlink`, a user and your Wi-Fi, and write the card. [How it works](https://github.com/oarlink/oarlink/blob/main/docs/install.md#install-from-the-sd-card-image)

Or on a Pi that already runs Raspberry Pi OS:

```sh
sudo apt install python3-venv
python3 -m venv ~/oarlink-setup
~/oarlink-setup/bin/pip install oarlink
sudo ~/oarlink-setup/bin/oarlink-setup --enable
```

Then open **http://\<your-pi's-name\>.local/** on a tablet or phone on the same Wi-Fi. The first visit walks you through a PIN, your rower, the apps you use, heart rate, the coach and your uploads, and ends with a check that Oarlink finds what you chose.

Stop other bridges first (PiRowFlo, SmartRowBridge): Oarlink takes the Bluetooth dongle and the ANT+ stick for itself. Updates come later through **Settings, Oarlink and the Pi**, where you can also let the Pi install its own security updates at night. [Full install guide](https://github.com/oarlink/oarlink/blob/main/docs/install.md)

## Rowing with Oarlink

1. **Open the live page** on the tablet on your rower, and tap **Full screen**: the page is made to be read from the seat, without the browser's bars. The bar at the top (on a phone: at the bottom) leads to your **Sessions**, your **Progress**, **Devices** and **Settings**, from every page. **Devices** shows what Oarlink is connected to, the signal, the batteries, and what it offers your apps.
2. **Connect your apps**: pick **Oarlink** in a rowing app, **PM5** in a Concept2 app, the rower in your Garmin's sensor list. [Which device in which app](https://github.com/oarlink/oarlink/blob/main/docs/apps.md)
3. **Row.** The live page shows watts, stroke rate, pace and time, the power zones, your force curve over your usual Easy stroke, and the coach's cue. The coach can also say its cues out loud.
4. **Stop**, and tap **Done**, then **Finish?** (or wait two minutes). The session is saved, uploaded to the services you linked, and summed up: your efforts, what the coach saw, and if you want, Claude's report with a next workout you can put ready for your next row.

## The coach

The coach works from the force curve: a SmartRow pulley, a Concept2 PM, or a flywheel sensor. It learns your Easy stroke, finds your harder efforts by itself and compares each with it, and cues you during the effort (stronger finish, earlier push, longer strokes, better transition). After the row it sums up the session: rhythm, heart-rate drift, W′ balance, whether your stroke held to the end of a long row, and a few figures after Valery Kleshnev's *The Biomechanics of Rowing*, each given beside his values from rowing on the water. With a seat sensor it also times each part of the stroke and grades your technique against targets for your stroke rate.

No force curve on your rower? A **phone on the handle** times the drive, the recovery and the rhythm on any rower. While you row, its screen draws how fast the handle goes, and the seat too with a seat sensor. [How to set it up](https://github.com/oarlink/oarlink/blob/main/docs/sensors.md#phone-on-the-handle)

Optionally, **Claude** (Anthropic's API) writes a short report on each session in the language of your pages, with your earlier sessions, your goal and your training load in mind, and suggests the next session as steps Oarlink can put ready. Off by default; about 2 cents a session. [More on the coach](https://github.com/oarlink/oarlink/blob/main/docs/coach.md)

## Documentation

| Page | What is in it |
|---|---|
| [Install and upkeep](https://github.com/oarlink/oarlink/blob/main/docs/install.md) | hardware, installing, the first setup, updates, backups, uninstalling |
| [Rowers](https://github.com/oarlink/oarlink/blob/main/docs/rowers.md) | each rower, how it is found, and a rower without electronics |
| [Apps and watches](https://github.com/oarlink/oarlink/blob/main/docs/apps.md) | which device to pick in which app, and Bluetooth dongles |
| [Sensors](https://github.com/oarlink/oarlink/blob/main/docs/sensors.md) | heart rate, temperature, seat sensors, the phone on the handle, the WitMotion, batteries |
| [The coach](https://github.com/oarlink/oarlink/blob/main/docs/coach.md) | cues, efforts, technique, Kleshnev's figures, Claude's report, planned workouts |
| [Sessions and services](https://github.com/oarlink/oarlink/blob/main/docs/sessions.md) | saved files, intervals.icu, Strava, Peloton, MQTT, progress |
| [Settings and command line](https://github.com/oarlink/oarlink/blob/main/docs/settings.md) | every setting and command |
| [Troubleshooting](https://github.com/oarlink/oarlink/blob/main/docs/troubleshooting.md) | what Oarlink does when something fails, and common questions |
| [Privacy and security](https://github.com/oarlink/oarlink/blob/main/docs/privacy.md) | what leaves the Pi, and how it is protected |

## Help wanted

Oarlink is meant for every rower, but it is tested on one setup: a Raspberry Pi 3B with a WaterRower, read by a SmartRow pulley, the S4 monitor or the ComModule. Everything else is built from descriptions, other projects and recordings. If you have any of these, a short report helps a lot: a **Bluetooth FTMS rower** other than the ComModule, a **WaterRower A1 or S5**, a **SmartRow Power Handle** or **PowerPulley**, **Concept2 PM3, PM4 or PM5**, a **rower with a flywheel sensor**, a **rower with its own protocol** (Domyos, Echelon, Sportstech and others), a **Peloton membership**, other **Raspberry Pi models** or **Bluetooth dongles**, **watches** without ANT+ FE-C, **bike apps** on Oarlink Bike, a **phone on the handle** of another make of rower, or **MQTT** with a real broker. Do you write another language? [Translating the pages](https://github.com/oarlink/oarlink/blob/main/CONTRIBUTING.md#languages) helps too.

[Open a hardware report](https://github.com/oarlink/oarlink/issues/new?template=hardware-report.yml): what you used, what worked, and the file from **Settings, Oarlink and the Pi, Download a report**. [What helps most, per rower](https://github.com/oarlink/oarlink/blob/main/docs/rowers.md#tried-and-untried)

Oarlink can't read the SmartRow Power Handle yet, and nobody has tried the PowerPulley with it: how they send their numbers is not published. If you own one, [a recording of its Bluetooth messages](https://github.com/oarlink/oarlink/blob/main/docs/rowers.md#record-the-bluetooth-messages) is what it takes to find out.

## Contributing

Bug reports, hardware reports and pull requests are welcome. See [CONTRIBUTING.md](https://github.com/oarlink/oarlink/blob/main/CONTRIBUTING.md) for how to run the tests and what a pull request needs, and [SECURITY.md](https://github.com/oarlink/oarlink/blob/main/SECURITY.md) to report a security problem privately.

## Credits

Oarlink stands on the work of others, with thanks.

Ported or rewritten from:

- [SmartRowBridge](https://github.com/madooroy/SmartRowBridge): the SmartRow protocol, the coach, the web page and the Peloton classes
- [PiRowFlo](https://github.com/inonoob/pirowflo): the FTMS input and the ANT+ outputs, after [FortiusANT](https://github.com/WouterJD/FortiusANT)
- [Open Rowing Monitor](https://github.com/JaapvanEkris/openrowingmonitor): the flywheel physics, the rower profiles and the PM5 interface
- [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift): most rowers with a protocol of their own

Written new from what these projects found out:

- [PyRow](https://github.com/wemakewaves/PyRow) and [Py3Row](https://github.com/droogmic/Py3Row): a Concept2 PM over USB
- [pm5-force-logger](https://github.com/jonstraveladventures/pm5-force-logger): the PM5's force curve by distance
- [splits](https://github.com/dgloeckner/splits), [fdf-console-monitor](https://github.com/stefanjenkner/fdf-console-monitor) and [fdf-console-recorder](https://github.com/stefanjenkner/fdf-console-recorder): First Degree Fitness monitors
- [Rudero](https://github.com/sr258/rudero): SportPlus rowers with a Cardiofit console
- [skandika-venn-app](https://github.com/pickle-dev-fr/skandika-venn-app): what a Skandika Venn sends
- [skillrow](https://github.com/tigerstrake/skillrow): how a Technogym SkillRow sends its force curve
- [rad-rower](https://github.com/fmairesse/rad-rower): how a ProForm Sport RL counts and pauses
- [waterrower-a1-logger](https://github.com/andresol/waterrower-a1-logger): the figures for a WaterRower A1
- [xesync](https://github.com/INTARYNX/xesync): how to recognise a Xebex
- the [Rowing Data Standard](https://github.com/Rowing-Industry-Trade-Association/rowing-data-standard): the rowing fields in FIT files

Libraries: [Bumble](https://github.com/google/bumble), [bleak](https://github.com/hbldh/bleak), [openant](https://github.com/Tigge/openant), [aiohttp](https://github.com/aio-libs/aiohttp), [segno](https://github.com/heuer/segno), [pyserial](https://github.com/pyserial/pyserial), [libgpiod](https://git.kernel.org/pub/scm/libs/libgpiod/libgpiod.git) and [anthropic](https://github.com/anthropics/anthropic-sdk-python).

[NOTICE.md](https://github.com/oarlink/oarlink/blob/main/NOTICE.md) lists where each part comes from, file by file.

## Sources

The coach and Claude's report draw on:

- Boillet, A., Haas, B., Samozino, P., Morel, B., Bowen, M., Cohen, C. and Messonnier, L. A. (2022). Is the most commonly used strategy for the first 1,500 m of a 2,000 m rowing ergometer race the most appropriate? *Frontiers in Physiology*, 13, 827875. [doi:10.3389/fphys.2022.827875](https://doi.org/10.3389/fphys.2022.827875)
- Garland, S. W. (2005). An analysis of the pacing strategy adopted by elite competitors in 2000 m rowing. *British Journal of Sports Medicine*, 39(1), 39-42. [PMC1725010](https://pmc.ncbi.nlm.nih.gov/articles/PMC1725010)
- Kleshnev, V. (2020). *The Biomechanics of Rowing* (2nd edition). The Crowood Press. [Amazon](https://www.amazon.com/dp/1785007777)
- Seiler, K. S. and Kjerland, G. Ø. (2006). Quantifying training intensity distribution in elite endurance athletes: is there evidence for an "optimal" distribution? *Scandinavian Journal of Medicine and Science in Sports*, 16(1), 49-56. [doi:10.1111/j.1600-0838.2004.00418.x](https://doi.org/10.1111/j.1600-0838.2004.00418.x)
- Warmenhoven, J., Cobley, S., Draper, C. and Smith, R. (2018). Over 50 years of researching force profiles in rowing: what do we know? *Sports Medicine*, 48, 2703-2714. [doi:10.1007/s40279-018-0992-3](https://doi.org/10.1007/s40279-018-0992-3)

## Licence

[GPL-3.0-only](https://github.com/oarlink/oarlink/blob/main/LICENSE).
