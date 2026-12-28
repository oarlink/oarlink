# Settings and command line

[Back to the documentation](README.md)

## The Settings page

Everything can be set on the web page under **Settings**. The sections are on the left with their current state, one section at a time on the right. Choices that can't apply given the rest are hidden or greyed with the reason (a link or key that is missing, for example), and a field left empty means the setting in grey (such as "from intervals.icu"). Each change is saved as you make it. The coach's numbers and cues, the uploads, Claude's report and access for AI assistants change at once; a new FTP counts from your next session. The rower, the sensors, the radios and what apps connect to need a restart: the bar at the bottom says how many changes wait for one, with **Restart now** (about 10 seconds).

The pages are in English, Dutch or German ([another language](../CONTRIBUTING.md#languages) is one file), as the browser of each device is set. Choose another one under **Settings**, **Oarlink and the Pi**, **This device**; the login and the first setup have the same choice.

## The settings file

The settings live in `/etc/oarlink/settings.toml`; Oarlink reads them at the start. A choice that can't apply given the rest is switched off when they are read. A damaged file is kept as `settings.toml.bad`, and what still reads in it is used.

| Section | What it holds |
|---|---|
| `source` | the rower: `auto`, `smartrow`, `s4`, `pm5` (Bluetooth), `pm_usb` (USB), `ftms`, `commodule` (the same), `flywheel`, `waterrower_a1`, `fdf` (First Degree Fitness on USB), or a rower with its own protocol (`ble_rower` for any found automatically, `domyos`, `echelon`, `sportstech`, `sportsplus`, `fitplus`, `proform`, `proform_sport_rl`, `proform_750r`, `proform_pfrw48120`, `cardiofit`, `skandika`, `fitshow`, `pafers`, `iconsole`, `kettler`, `nordictrack`); one rower's address; the Kettler's RFCOMM channel |
| `flywheel` | with a flywheel sensor (the pin, edge and recording also with a WaterRower A1): the rower's profile, own values, the GPIO pin and edge, a recording of the pulses |
| `heart_rate` | the ANT+ and Bluetooth strap; one specific strap; the Bluetooth strap beside ANT+ |
| `temperature` | the ANT+ temperature sensor |
| `outputs` | FTMS, PM5, ANT+, the bike (FTMS bike, CPS, CSC) and its wheel size, the heart rate sensor, the copies for the SmartRow and Quiske apps, the name apps see |
| `radio` | which radio reads, which serves the apps, the second dongle (`auto` by default); a radio of its own for the rower, the strap or the seat pod |
| `web` | the page's port and the PIN, as a hash |
| `handle` | the phone on the handle, its https port, phyphox |
| `witmotion` | a WitMotion motion sensor, on or off; one specific sensor; needs the raw data on |
| `sessions` | saving sessions, and where; how long a pause may last before the session ends; keeping the sensors' raw data (off by default) |
| `uploads` | intervals.icu (as an activity or a note) and Strava |
| `coach` | on or off, FTP, W′, maximum heart rate and zones, body weight, cue sensitivity, the workouts folder, the seat sensor, a pod recorded beside a lidar, the technique level |
| `mqtt` | broker, port, TLS, user, topic |
| `claude` | on or off, model, effort, language (empty: the pages' language), your goal, sessions a week |
| `people` | who rows now; the names and the others' settings are in `/var/lib/oarlink/people.json` |
| `peloton` | Peloton's classes, and their skylines on the intervals.icu calendar |

## Command line

Run as the service user: `sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink ...`

| Option | What it does |
|---|---|
| `--set-pin` | choose a new PIN; every device logs in again (then restart Oarlink) |
| `--setup-intervals`, `--setup-strava` | link intervals.icu or Strava |
| `--setup-claude` | save an Anthropic API key |
| `--setup-mqtt` | save the MQTT broker's password |
| `--setup-peloton` | save your Peloton sign-in |
| `--peloton test`, `forget`, `update`, `history`, `index`, `calendar` | check or delete the Peloton sign-in; fetch new classes or your history; rebuild the list; show what the calendar would get |
| `--upload ID` | send a saved session to every linked service |
| `--fit ID OUT`, `--tcx ID OUT` | write a saved session as a FIT or TCX file |
| `--source KIND` | use this rower for this run |
| `--replay FILE --replay-kind KIND` | play back a recording (with `--speed`, `--loop`); `flywheel` for an Open Rowing Monitor recording, `waterrower_a1` for a WaterRower A1's pulses, `fdf` for a file of fdf-console-recorder |
| `--s4-capture FILE` | with the S4: also write every S4 line to a file |
| `--no-web` | run without the web page |
| `--config FILE` | another settings file |
| `-v`, `--version` | more logging; the version |
