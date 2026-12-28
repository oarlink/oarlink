# Sensors

[Back to the documentation](README.md)

All sensors are optional. **Devices** on the live page shows each one: its state, its signal when Oarlink last connected to it, and its battery.

## Heart rate

- **ANT+ strap**: any number of devices can listen to it at the same time.
- **Bluetooth strap**: gives beat-to-beat intervals for heart-rate variability when the strap sends them, such as a Polar H10. It needs a free Bluetooth connection: an H10 takes two, so a watch and a phone app already on it leave none for Oarlink.
- While an ANT+ strap gives the heart rate, Oarlink leaves the Bluetooth strap alone: the Pi's built-in radio also reads the rower and the seat pod. A setting keeps it connected, for heart-rate variability.
- Heart rate can also come from a Concept2 app (through Oarlink's PM5) or from the rower's monitor.

## My devices

Oarlink remembers the rower, straps and seat pods it used, under **Devices, My devices**. One it knows goes before a new one: a new strap only close by (so not a passer-by's watch), a new rower or pod after 30 seconds without a known one. A device whose address stays the same is known by its address; one whose address changes (a phone or tablet passing a rower or heart rate on) by its name.

- **Only this one**: Oarlink uses only that device, for a gym or a house with more of them.
- **Forget**: for a device you no longer have.

## Room temperature

An ANT+ temperature sensor beside the rower, such as a Garmin Tempe. The temperature goes into the session, the FIT file and Claude's report.

## Seat sensor

For the coach's stroke timing and technique (the coach must be on):

- a **TF-Luna lidar** behind the rails, on a USB serial adapter;
- a **Quiske pod** (an MbientLab MetaWear board) on the seat. It is always on; Oarlink connects it at your first stroke and lets go after two minutes without one, to spare its battery. A few metres from the Pi its signal is weak.

## Phone on the handle

Many rowers send no more than power, rate and distance. A phone strapped to the handle adds the timing of your stroke: how long the drive and the recovery take, and their ratio. The live page shows it as the rhythm bar, with the aim for your stroke rate, and the session gets a line with its figures. A rower that times its own strokes (a SmartRow) and a seat sensor go before the phone.

Turn it on under **Settings, Sensors on the rower**. Then, on the live page, **Options, Phone on handle** shows a QR code: open it on the phone, accept Oarlink's own certificate once (browsers give the motion sensors only over https) and tap **Start**. Strap the phone firmly to the handle, any way round, and leave its screen on with the page open. **Start** also fills the whole screen; the button beside **Stop** gives the browser's bars back (an iPhone's browser has no full screen). While you row, its screen draws your last stroke from catch to catch: how fast the handle goes and, with a [seat sensor](#seat-sensor), the seat. The drive is above the line, the way back below it. At the start of the drive the two lines belong together; when the seat's line runs ahead, the seat shoots away without the handle. The thin lines are your own Easy stroke, once the coach has seen a few. What goes wrong takes over the screen in large words. If the Wi-Fi drops, the phone keeps up to a quarter of an hour and sends it later; the live page says so when the phone stopped.

What to expect: a stroke shows one stroke later, as the next drive has to come first. The first strokes of a session, the first after a pause and the last are therefore not timed. In four sessions of one rower the phone timed 342 of some 350 strokes, and found the end of the drive at the same moment as a SmartRow, give or take 0.05 s. A single stroke's length is not shown: it can be 10 cm out.

With a [seat sensor](#seat-sensor) as well, the session also gets Kleshnev's **rowing style factor**: how far the seat goes while the handle goes the first fifth of the stroke. About 90 % is his aim on the water. Well over 100 % the seat runs ahead of the handle, under 80 % the back opens early. It is one figure per session, to compare your own rows with.

### With the phyphox app instead

The free app [phyphox](https://phyphox.org/) can measure in place of Oarlink's own page. It times your strokes just the same; only the drawing of each stroke is not there.

1. In Oarlink, under **Settings, Sensors on the rower**, turn on **A phone on the handle times my strokes** and set **The phyphox app on that phone** to **Find it on the network**. Save, and restart when Oarlink asks.
2. Put the phone on the same Wi-Fi as the Pi.
3. In phyphox, open **Acceleration (without g)**, under Raw Sensors. The other one, Acceleration with g, does not do: it measures gravity too.
4. Open the menu at the top right, choose **Allow remote access** and accept the warning. An address appears at the bottom of the screen.
5. Strap the phone to the handle, with phyphox open and the screen on. Oarlink finds the phone and starts the measurement by itself.

Not found? Set **The phyphox app on that phone** to **At a fixed address** and fill in the address phyphox shows, such as `192.168.1.20:8080`. Remote access goes off when you leave the experiment: turn it on again each time.

## WitMotion motion sensor

A WitMotion WT9011DCL-BT50 on the handle or on your body (for example taped to the outside of your heart-rate strap, so the electrodes keep their contact). This is for development: nothing is worked out from it yet. Turn it on under **Settings, Sensors on the rower**, below [the raw data](#raw-data). Oarlink connects it on the built-in radio, sets it to 50 Hz and keeps everything it sends with the session. **Devices** shows whether it is connected and its battery.

## Batteries

The heart-rate strap, the seat pod, the temperature sensor and the WitMotion report their battery. **Devices** lists them, one line per strap even when it is heard over both ANT+ and Bluetooth. A low battery (20 % or less) shows under **Alerts** before and after rowing, and while rowing only a nearly empty one (10 % or less); the session's findings name the low ones. A sensor not heard for two days gives no more warnings, and after a week it leaves the list.

## Raw data

Off by default: it is for developing and testing Oarlink, and nothing you see while rowing or afterwards needs it. Turn on **Keep the sensors' raw data with each session** under **Settings, Sensors on the rower**, and restart. Each session then has these files beside it, all with the same time (seconds from the first stroke):

| File | What |
|---|---|
| `<id>.smartrow.csv` | every message of the SmartRow pulley |
| `<id>.seat.csv` | the seat positions |
| `<id>.pod.csv`, `<id>.podraw.csv` | the pod's acceleration as the seat tracking used it, and every message it sent |
| `<id>.podseat.csv` | with a lidar as seat sensor: the seat positions of a pod recorded beside it |
| `<id>.handle.csv` | the acceleration from the phone on the handle |
| `<id>.witmotion.csv` | the WitMotion |
| `<id>.pulleywrites.csv` | what apps on the pulley's copy wrote to the pulley (handle and bytes) |

The newest 30 of each kind are kept, in `/var/lib/oarlink/sessions`. Turning it off leaves the files that are there.
