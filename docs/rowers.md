# Rowers

[Back to the documentation](README.md)

Oarlink reads one rower at a time. Choose it under **Settings, Rower**: first the kind, then the model when there is more than one. Or leave it on **Let Oarlink find it**: Oarlink looks for a SmartRow, then a WaterRower S4/S5 or Concept2 on USB, then a Bluetooth rower, and takes one it knows before a new one.

| Rower | How it connects | Force curve (for the coach) |
|---|---|---|
| [WaterRower S4/S5 monitor](#waterrower-s4) | USB cable | no |
| [WaterRower ComModule](#waterrower-commodule) | Bluetooth | no |
| [WaterRower A1 monitor](#waterrower-a1) | its sensor cable, on the Pi's GPIO | no |
| [SmartRow pulley](#smartrow) | Bluetooth | yes |
| [Concept2 PM5](#concept2) | Bluetooth | yes |
| [Concept2 PM3, PM4 or PM5](#concept2) | USB cable | yes |
| [Other brands](#other-brands): Domyos, Echelon, First Degree Fitness, FitShow, iConsole, Kettler, Merach, NordicTrack, Pafers, ProForm, Skandika Venn, SportPlus, Sportstech, Technogym SkillRow | most over Bluetooth | only the SkillRow, without newtons |
| [Any other Bluetooth rower](#any-other-bluetooth-rower) (FTMS) | Bluetooth | no |
| [A rower without electronics](#a-rower-without-electronics) | a sensor at the flywheel, on the Pi's GPIO | yes |

## WaterRower S4

The S4 monitor on a USB cable to the Pi. It reports no battery and stays on while its cable is in: pull the cable from the S4 after rowing.

An **S5** should work the same way: WaterRower's USB protocol covers both, and Oarlink recognises it on the cable. Not tried yet: that document lists only the S4's memory addresses, so check the numbers against the monitor. Choose **WaterRower S4/S5 monitor**, or **Let Oarlink find it**.

## WaterRower ComModule

WaterRower's Bluetooth module on the monitor. It is an [FTMS rower](#any-other-bluetooth-rower), so it is also found with **Let Oarlink find it**.

## WaterRower A1

**Not tried on an A1 yet.** The A1 has no USB or Bluetooth, but its paddle sensor can be read beside the monitor, as [waterrower-a1-logger](https://github.com/andresol/waterrower-a1-logger) does with a splitter on the sensor's cable. Oarlink works out distance, pace, power, stroke rate and strokes from the pulses, one for every 20.81 cm. There are too few of them for a force curve, so the coach stays quiet.

1. **Measure first.** A Pi's pin takes at most 3.3 V. With the monitor on, measure the voltage between the two wires of the sensor's cable while you turn the paddle slowly. If it goes above 3.3 V, don't connect it to the Pi. Oarlink can't check this, and the project above doesn't say what it is.
2. Turn the Pi off. Split the sensor's cable: one branch stays on the A1, the other goes to **GPIO 17** (pin 11) and **ground** (pin 9). Not GPIO 4, which that project uses, unless you set `gpio_pin = 4`.
3. Turn the Pi on and choose **WaterRower A1 monitor** under **Settings, Rower**.

The pin, the edge and the debounce are those of [a flywheel sensor](#a-rower-without-electronics), under `[flywheel]` in `/etc/oarlink/settings.toml`; so is `capture`, which keeps every pulse. Such a recording replays with `--source replay --replay FILE --replay-kind waterrower_a1`. On a 32-bit Raspberry Pi OS, first [install `gpiod`](#gpiod-on-a-32-bit-raspberry-pi-os).

## SmartRow

The SmartRow pulley on a WaterRower, over Bluetooth. Oarlink reads its force curve, stroke length, power and stroke rate, and keeps every message it sends with the session. With a dongle it also offers a **copy of the pulley**, so the SmartRow app keeps working beside Oarlink.

### SmartRow Power Handle

Not supported yet. The Power Handle has the same Bluetooth service as the pulley, but it starts in another way, and how it sends its force curve is not known. When Oarlink finds one, an alert says so and Oarlink looks on for another rower. Do you have one? [Record its messages](#record-the-bluetooth-messages) while the SmartRow app (6.0 or later) uses it: row about ten strokes, stop, then press each button once, a few seconds apart, and note the order. Its buttons send something too, and nobody has described that yet.

### PowerPulley

The newer pulley of the WaterRower Performance Ergometer, which shows up over Bluetooth as `WR-TFP-` and four more characters. Nobody has tried it with Oarlink, and how it sends its numbers is not published. Do you have one? These help, in this order:

1. Whether it is found with **Let Oarlink find it**, and what it then shows while you row.
2. What it tells about itself: with the free app nRF Connect on a phone, scan, open the pulley, and take screenshots of the scan result and of the list of services.
3. Its firmware version, as its app shows it.
4. [A recording of its messages](#record-the-bluetooth-messages) while its app uses it.

### Record the Bluetooth messages

This takes an Android phone with the maker's app, and about ten minutes.

1. Turn on the developer options: in the phone's settings, under About phone, tap **Build number** seven times.
2. In the developer options, turn on **Enable Bluetooth HCI snoop log**. Then turn Bluetooth off and on.
3. Leave other Bluetooth devices, such as a watch or earphones, off or out of reach: the recording holds the messages of all of them.
4. Connect the maker's app and row about two minutes: ten easy strokes, ten hard ones, a pause, ten easy ones. Write down what the app shows at the end: distance, strokes, power.
5. In the developer options, choose **Take bug report**, and look in the zip it makes for the file `btsnoop_hci.log`. Some phones put it elsewhere or leave it out.
6. Turn the snoop log off again.

**Keep the bug report itself to yourself**: it holds a lot about your phone. The recording holds the names and addresses of the Bluetooth devices around you, and what was sent to and from those the phone used. A hardware report on GitHub is public, so open one without the recording, and say there that you have it; then we agree on a way to send it.

## Concept2

**PM5 over Bluetooth** (RowErg, SkiErg, BikeErg): Oarlink reads the PM5's own numbers (time, distance, strokes, pace, power, calories, the heart rate of a strap paired with the PM5) and the force curve after each drive. A PM5 with firmware from March 2026 or later also measures that curve by the handle's distance, as a SmartRow does; Oarlink then uses that one, so keep the PM5 up to date with ErgData. Concept2 fixed a monitor that froze while sending force curves in May 2026. Nothing is written to the PM5 but how often it reports: workouts are set on the PM5 or by an app. Whether a PM5 lets an app on a phone stay connected while Oarlink reads it is not known yet; Concept2 apps can take their data from Oarlink's own PM5 instead.

**PM3, PM4 or PM5 on its USB cable**: Oarlink asks the PM ten times a second for the same numbers and the force curve (CSAFE, as Concept2 describes it). The installer adds a udev rule for it; plug the PM in again after installing if it was already in.

## Other brands

These speak a protocol of their maker's; the SkillRow does so only for its force curve. In Settings, choose **Another brand** and then yours. With **Find it for me**, Oarlink looks for the ones that say *automatically* here:

| Rower | How it connects | Recognised by | Chosen how |
|---|---|---|---|
| Domyos (older consoles; newer Decathlon rowers are FTMS) | Bluetooth | `DOMYOS-ROW`, `DOMYOS-WR` | automatically |
| Echelon | Bluetooth | `ECH-ROW`, `ROWSPORT`, `ROW-7S-`, `ROW-S` | automatically |
| [First Degree Fitness](#first-degree-fitness), and the Life Fitness Row GX | USB cable | | in Settings |
| FitShow | Bluetooth | `FS-` (shared with bikes and treadmills) | in Settings |
| iConsole and Merach NovaRow R50 | Bluetooth | `I-CONSOLE+`, `MRK-R11S-` | in Settings |
| Kettler Coach S | classic Bluetooth | its address | in Settings: pair it with the Pi once (`bluetoothctl`: pair, trust), and put its address under Advanced |
| Merach R28, R02 (FitPlus) | Bluetooth | `MRK-R28-`, `MRK-R02-`, `XWROW-` | automatically |
| NordicTrack with an iFit tablet | its tablet, over your network | iFit's log | in Settings: the tablet's IP address with ADB debugging on (`sudo apt install adb`), or the QZ Companion app on the tablet |
| Pafers | Bluetooth | `PAFERS_` (shared with treadmills) | in Settings |
| ProForm and NordicTrack on iFit Bluetooth | Bluetooth | `I_RW` | automatically (the usual model); the Sport RL, 750R and Sport RL PFRW48120 in Settings |
| Skandika Venn (SF-265x) | Bluetooth | `Rower(...)` | automatically |
| SportPlus | Bluetooth | `CARE...`, `VMAX...` | automatically |
| SportPlus with a Cardiofit console, as the SP-MR-009 | Bluetooth | `Cardiofit` (shared with bikes and treadmills) | in Settings |
| Sportstech | Bluetooth | `EW-ST-` | automatically |
| [Technogym SkillRow](#technogym-skillrow) | Bluetooth | it is an FTMS rower | as [any other Bluetooth rower](#any-other-bluetooth-rower) |

Oarlink reads them as [qdomyos-zwift](https://github.com/cagnulein/qdomyos-zwift) does, ported from it. The Cardiofit console follows [Rudero](https://github.com/sr258/rudero)'s description, the Skandika Venn that of [skandika-venn-app](https://github.com/pickle-dev-fr/skandika-venn-app), and First Degree Fitness those of [splits](https://github.com/dgloeckner/splits) and [fdf-console-monitor](https://github.com/stefanjenkner/fdf-console-monitor).

These rowers send fewer numbers than a SmartRow or a Concept2. Where one leaves out distance, strokes or calories, Oarlink counts them from speed, stroke rate and power, and works out power from pace (or pace from power) the way Concept2 does. Oarlink sets no resistance, with one exception: a SportPlus with a Cardiofit console and a motor for its resistance is told a level with every message, so it starts at level 9 and then keeps to the level you choose on the console. Newer Echelon rowers ask for the answer to a challenge before they send anything; Oarlink answers it as qdomyos-zwift does (found by Christian Emerson).

### First Degree Fitness

**Not tried on a real monitor yet.** For the water rowers whose monitor has a USB cable, such as the NEON plus, and for the Life Fitness Row GX, which has the same monitor. The newer monitors have Bluetooth instead: choose **Any other Bluetooth rower** for those.

1. Plug the monitor's USB cable into the Pi and choose **Another brand** and then First Degree Fitness under **Settings, Rower**. Oarlink doesn't find this one by itself, as its cable doesn't say what is on it.
2. Turn the monitor on. Oarlink asks for it every five seconds, so the order doesn't matter.
3. Pull the cable from the Pi after rowing. The monitor runs on batteries, and it is not known whether Oarlink's asking keeps it awake.

The monitor sends one message per stroke: distance, pace, stroke rate and power. Oarlink counts the strokes, keeps the time, and works out the calories with the formula the monitor uses too. The coach stays quiet, as there is no force curve. A heart rate strap on the monitor is not read: connect it to Oarlink instead.

### Technogym SkillRow

**Not tried on a SkillRow yet.** It is an [FTMS rower](#any-other-bluetooth-rower), so choose **Any other Bluetooth rower**, or leave it on **Let Oarlink find it**. It also sends the force of each stroke, in a form [skillrow](https://github.com/tigerstrake/skillrow) describes. What those numbers are in newtons isn't known, so Oarlink shows the curve without a unit: the coach judges its shape and compares your strokes, but there is no peak force, no force per kg, no force in the FIT file and no curve on the PM5 that apps see. The SkillRow gives no stroke length, so the coach says nothing about that. If you have one, [tell us](https://github.com/oarlink/oarlink/issues/new?template=hardware-report.yml) what you see.

## Any other Bluetooth rower

Any rower that apps see as a Bluetooth "FTMS rower", such as the WaterRower ComModule. Some FTMS rowers don't say so in their advertisement (KingSmith, Yosuda, Merach, Yesoul, Kayakpro, Sportstech PROwer, Xebex, some from Sole, Spirit and Xterra, and others): Oarlink knows them by name.

## A rower without electronics

Any rower with a flywheel can join with a sensor that gives a pulse each time a magnet on the flywheel passes: a reed switch or a Hall sensor, wired as for [Open Rowing Monitor](https://github.com/JaapvanEkris/openrowingmonitor) (its `docs/hardware_setup_*.md`), between **GPIO 17** (pin 11) and **ground** (pin 9), with the Pi's own pull-up. Oarlink works the pulses out with Open Rowing Monitor's physics, ported to Python: strokes, distance, pace, power, the drag factor and the force curve, so the coach works on it too.

Choose **A sensor at the flywheel** as the rower, then say which rower it is in `/etc/oarlink/settings.toml`:

```toml
[flywheel]
profile = "Sportstech_WRX700"
# rower_settings = "flywheelInertia=0.72, dragFactor=32000"   # own values, with ORM's names
# gpio_pin = 17
# flank = "rising"        # rising, falling or both
# debounce_us = 50
# capture = "/var/lib/oarlink/flywheel.csv"   # keep every pulse, to replay or share
```

The profiles are Open Rowing Monitor's: `Concept2_Model_C`, `Concept2_RowErg`, `DKN_R320`, `ForceUSA_R3`, `Generic_Air_Rower`, `KayakFirst_Blue`, `Merach_R50`, `NordicTrack_RX800`, `Oartec_Slider`, `Schwinn_Windrigger`, `Sportstech_WRX700`, `Topiom_V2`, `virtufit` and `DEFAULT`. For another rower, start from the closest one and find its values as Open Rowing Monitor's `docs/rower_settings.md` explains; values from Open Rowing Monitor's `config.js` carry over with the same names. Restart Oarlink after a change.

A recording replays without a sensor, Open Rowing Monitor's own included: `--source replay --replay FILE --replay-kind flywheel`.

- Oarlink reads the pin through the kernel (libgpiod), which stamps each pulse, so a busy Pi doesn't change the measured times. It uses the `gpiod` package, which comes with the install on a 64-bit Raspberry Pi OS; on 32-bit, [install it yourself](#gpiod-on-a-32-bit-raspberry-pi-os).
- On a Pi 3B, a rower with 6 magnets (a Concept2) takes about a third of the Pi's time while rowing; rowers with 1 or 2 magnets take very little.

### gpiod on a 32-bit Raspberry Pi OS

Only for a WaterRower A1 or a flywheel sensor. `getconf LONG_BIT` on the Pi says 32 or 64. If it says 32, run this once:

```sh
cd / && sudo -u oarlink /opt/oarlink/venv/bin/pip install --no-cache-dir gpiod
sudo systemctl restart oarlink
```

## Tried and untried

| Rower | State | What helps most |
|---|---|---|
| WaterRower S4 and ComModule, SmartRow | rowed on a real WaterRower | |
| WaterRower S5 | built on WaterRower's protocol, tried with an imitated S5 | whether distance, pace and power match the monitor, and the log with its firmware |
| WaterRower A1 | tried with pulses made from a WaterRower S4's recording | the voltage on the sensor's cable, and whether distance and strokes match the A1's own; with a recording of the pulses (`[flywheel] capture`) |
| Concept2 PM5 over Bluetooth | built on Concept2's definition, tried against Oarlink's own PM5 | a report with the PM5's firmware version (Oarlink logs it), and a recording: open [pm5-dump](https://ergarcade.github.io/pm5-dump) in Chrome, connect it to your PM5, select all messages, row a few minutes with some harder strokes, and attach the JSON file |
| Concept2 PM3, PM4, PM5 on USB | tried against Concept2's examples | a report with the PM's model and firmware |
| SmartRow Power Handle | not supported yet; recognised, so it isn't taken for the pulley | [a recording of its messages](#record-the-bluetooth-messages) |
| PowerPulley | not tried; how it sends its numbers is not known | [whether Oarlink finds it, what it tells about itself, and a recording](#powerpulley) |
| The other brands | checked against qdomyos-zwift's tests and captures | a report with the make and model |
| First Degree Fitness on USB | built on [splits](https://github.com/dgloeckner/splits)' description, checked against a recorded row of a NEON plus | a report with the model, whether it connects again after the monitor was off, and the log: run Oarlink with `-v` for every message |
| SportPlus with a Cardiofit console | built on [Rudero](https://github.com/sr258/rudero)'s description, checked against its recordings | a report, and whether the level stays as you set it on the console |
| Skandika Venn | built on [skandika-venn-app](https://github.com/pickle-dev-fr/skandika-venn-app)'s description, checked against its recorded messages | a report, and whether distance and strokes match the console's |
| Technogym SkillRow's force curve | built on [skillrow](https://github.com/tigerstrake/skillrow)'s description | a report with a session file |
| Any other Bluetooth FTMS rower, also those known by name | built on the FTMS standard, which the ComModule follows; most names come from qdomyos-zwift | a report with the make and model, and whether Oarlink found it by itself |
| Xebex | known by name, after [xesync](https://github.com/INTARYNX/xesync) | whether the distance matches the monitor's beyond 255 m |
| A rower with a flywheel sensor | tested with Open Rowing Monitor's recordings of 13 rowers | a report, and a recording of the pulses (`[flywheel] capture`) |

[Open a hardware report](https://github.com/oarlink/oarlink/issues/new?template=hardware-report.yml) with the file from **Settings, Oarlink and the Pi, Download a report**.
