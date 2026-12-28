# Sessions and services

[Back to the documentation](README.md)

## Saved sessions

Every session is saved on the Pi, in `/var/lib/oarlink/sessions`; a running one is written every minute. A session starts with your first stroke and ends ten minutes after your last, or when you tap **Done**. So rest between intervals stays within one session; the ten minutes can be 2 to 20 under **Settings, Sessions and services**. Under **Options** you can also mark it as a **Drills session** (saved and uploaded without the coach's analysis) or **Discard** it.

To remove a session later, open it and choose **Delete session** at the bottom. It then leaves Sessions and Progress. For 30 days it stays under **Recently deleted**, at the end of the list of sessions (tap the date at the top of Sessions): put it back, or delete it for good. A session you discard while rowing goes there too. What was already sent to Strava or intervals.icu stays there: delete it there too.

**A copy of all sessions**: the Pi's SD card is the only place they are, until you download them. **Settings, Sessions and uploads, Download all sessions** gives one zip file, with what was uploaded where and Claude's reports, so nothing is sent twice. **Put sessions back** reads such a file on this Pi or a new one; a session that is there already is left as it is. Settings, keys and the PIN are not in it.

Oarlink deletes no sessions by itself. Under **Alerts** it warns when the SD card is almost full.

**Sessions**, in the bar on every page, shows each saved session: the row over time, the efforts as a table, what the coach saw, Claude's report, and pictures for Strava. **Progress** shows the weeks.

With a rower that sends the force curve, a session also shows **your stroke, quarter by quarter**: the average curve of the first and the last quarter of your Easy rowing, and the force at one place in the drive, stroke by stroke. It shows where in the stroke you lose force as you tire. Efforts, the 35 seconds after them and the first two minutes are left out, so that like is compared with like; a change is only named when it is 5% or more and larger than the strokes' own variation. It needs 40 such strokes; a short row without efforts is taken whole, if it has 40 in all. Drills are left out.

**Files**: FIT (the coach's efforts as laps, per-stroke fields of the Rowing Data Standard such as the force curve, drive length and work, and beat-to-beat intervals from a strap that sends them) or TCX:

```sh
sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --fit ID OUT
sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --tcx ID OUT
```

For developing and testing, Oarlink can also keep the raw data of the sensors: see [Sensors](sensors.md#raw-data).

## More than one person

Does someone else row on this rower too? Add them under **Settings, People**. From then on the live page asks **Who is rowing?**, with a tile for each and one for guests. Everyone has their own sessions, progress, coach (FTP, heart-rate zones, weight, cues), Claude goal and links to intervals.icu and Strava, so the coach compares your stroke with your own strokes only.

- The round button at the top shows who rows. Tap it to change that, also while rowing: a session you began under the wrong name can still go to the right one.
- Sessions and Progress show those of who rows now.
- A guest's sessions are kept apart and go nowhere.
- The PIN is the same for everyone: this keeps your rows apart, not secret.
- An AI assistant (MCP) reads the sessions of whose key it has: choose yourself on Live, then make your key in Settings. Peloton's classes belong to the first person.

With one person nothing of this shows.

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

1. In **Settings, Peloton**, turn on the switch and follow the steps shown under it: you sign in at members.onepeloton.com in a private browser window, paste one line into the browser's console, and paste the two values it copies into the page. Oarlink checks them with Peloton and keeps them in `/etc/oarlink`, readable only by Oarlink. Your password never reaches Oarlink. (In a terminal: `sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --setup-peloton`.)
2. Press **Restart now** in the bar at the bottom.
3. Fetch the classes once: `... --peloton update` (one request a second, so this takes a while). After that Oarlink keeps them current.

Oarlink uses Peloton's unofficial members API, gently and only with your own sign-in. Keep the classes and their plans for yourself: they are Peloton's. When Peloton no longer accepts the sign-in, Classes says so: run step 1 again. `--peloton forget` deletes the saved sign-in.

## AI assistants (MCP)

Oarlink can let an AI assistant such as Claude read your saved sessions, over the Model Context Protocol (MCP). It is read only and off by default.

1. In **Settings, AI assistants**, turn on the switch, then **Make a key**.
2. The page shows the key once, in a line for Claude Code:
   ```
   claude mcp add --transport http oarlink http://<the Pi's address>/mcp --header "Authorization: Bearer <the key>"
   ```
   Paste it into a terminal on a computer in the same home network. Another assistant that speaks MCP over HTTP gets the same address and header.
3. Ask, for example: "How did my steady power change this month?" or "Where in the stroke did my force fade in yesterday's row?"

The assistant can:

| Tool | What it gives |
|---|---|
| `search_sessions` | sessions by date, distance, length, with or without efforts |
| `get_session` | one session with the coach's analysis and Claude's report |
| `force_at_position` | the force at one place in the drive, stroke by stroke, and its mean per quarter of the session |
| `curves_by_quarter` | four mean force curves, one per quarter of the session or of its Easy rowing, in newton |
| `weekly_trends` | sessions, distance, time and time per zone per week, best efforts, and the coach's sentences |

It answers only from the home network (a private address) and only with the key. A new key stops the old one; Oarlink keeps only the key's SHA-256. The assistant itself may send what it reads to its maker, as any question you ask it.

Claude's apps on claude.ai, the desktop and the phone reach connectors from Anthropic's servers, not from your home network, so they can't reach the Pi. Claude Code, running on your own computer, can.

For the search and the stroke questions Oarlink keeps an index beside the sessions, `index.sqlite`. It is rebuilt from the session files whenever it is missing or out of date: deleting it loses nothing.

## MQTT and Home Assistant

Off by default. Oarlink publishes `<topic>/metrics`, `<topic>/status` (with a last will) and `<topic>/batteries` (retained) to your broker, with `oarlink` as the topic by default. Set the broker under **Settings, Home Assistant**, with its password on the same page (or `--setup-mqtt` in a terminal). TLS is supported.
