# Sessions and services

[Back to the documentation](README.md)

## Saved sessions

Every session is saved on the Pi, in `/var/lib/oarlink/sessions`; a running one is written every minute. A session starts with your first stroke and ends two minutes after your last, or when you tap **Done**. While rowing you can also mark it as **Drills** (saved and uploaded without the coach's analysis) or **Discard** it.

On the live page, **Menu, Sessions** shows each saved session: the row over time, the efforts as a table, what the coach saw, Claude's report, and pictures for Strava. **Progress** shows the weeks.

**Files**: FIT (the coach's efforts as laps, per-stroke fields of the Rowing Data Standard such as the force curve, drive length and work, and beat-to-beat intervals from a strap that sends them) or TCX:

```sh
sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --fit ID OUT
sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --tcx ID OUT
```

The raw data of the sensors is kept beside each session: see [Sensors](sensors.md#raw-data).

## intervals.icu

Each session as an activity, with the coach's efforts as its intervals; or, when your rows reach intervals.icu from Strava, as a note in the calendar instead. Your FTP, W′ and heart-rate zones come from there too, and Claude's report uses your fitness, fatigue and form. Link it under **Settings, Sessions and uploads** with your API key (intervals.icu: Settings, Developer settings), or with `--setup-intervals`.

## Strava

With your own Strava API application (strava.com/settings/api), whose callback domain is the Pi's address. Link it under **Settings, Sessions and uploads**, or with `--setup-strava`.

## Other platforms

- **TrainingPeaks**: no direct upload (it only takes uploads from approved partners), but FitnessSyncer can pass activities on from intervals.icu. Tried with a free account: distance, time, pace, calories, power, heart rate, stroke rate, temperature and laps arrived.
- **Concept2 Logbook**: not possible; it only takes results rowed on Concept2 machines.

Without internet, sessions are kept and Oarlink tries the uploads again later.

## Peloton classes

Off by default, and not tried by us: the Peloton app isn't available in the Netherlands, where Oarlink is made. Ported from [SmartRowBridge](https://github.com/madooroy/SmartRowBridge).

With your own Peloton membership, the live page gets **Classes**: Peloton's row classes ranked by their class plans. Per class its skyline (each block's pace level, drills shaded), the time at each level, the longest hard block, the stroke rates it asks for, and an intensity worked out from the plan. Find one by length, instructor, type, a drill's focus or how hard it is; see the classes you took, linked to Oarlink's own session of that row. A planned row on the intervals.icu calendar whose description links a class gets its skyline as steps (`[peloton] calendar`).

To set it up:

1. `sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --setup-peloton`, and follow what it says: you sign in at members.onepeloton.com in a private browser window, paste one line into the browser's console, and paste what it prints. Oarlink checks it with Peloton and keeps it in `/etc/oarlink`, readable only by Oarlink. Your password never reaches Oarlink.
2. Turn on **Peloton** under Settings.
3. Fetch the classes once: `... --peloton update` (one request a second, so this takes a while). After that Oarlink keeps them current.

Oarlink uses Peloton's unofficial members API, gently and only with your own sign-in. Keep the classes and their plans for yourself: they are Peloton's. When Peloton no longer accepts the sign-in, Classes says so: run step 1 again. `--peloton forget` deletes the saved sign-in.

## MQTT and Home Assistant

Off by default. Oarlink publishes `<topic>/metrics`, `<topic>/status` (with a last will) and `<topic>/batteries` (retained) to your broker, with `oarlink` as the topic by default. Set the broker under **Settings, Home Assistant**, and save its password with `--setup-mqtt`. TLS is supported.
