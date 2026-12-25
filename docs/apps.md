# Apps and watches

[Back to the documentation](README.md)

Oarlink offers your rowing to several apps and watches at the same time. Choose what it offers under **Settings, Apps and watches**; **Devices** on the live page shows what is offered now and whether an app is connected.

## Which device to pick

Turn the rower on or start rowing, then look for the device below in your app.

| App or device | Pick | Notes |
|---|---|---|
| ErgData, ErgZone and other apps for a Concept2 | **PM5 \<serial\>** | Just Row and the workouts these apps set: distance, time, calories, intervals with rests, splits. A strap the app passes on reaches Oarlink too. |
| Zwift, Kinomap, EXR, CityRow and other apps for a Bluetooth rower | **Oarlink** (FTMS rower) | Oarlink takes an app's targets (distance, time, energy, stroke rate, power, heart rate, pace) and shows them on the live page. It never changes your rower's resistance. |
| A Garmin watch with ANT+ FE-C | the rower, in the watch's sensor list | Needs the ANT+ stick. Heart rate goes over ANT+ as well. |
| Bike apps, bike computers, watches without rowing (Garmin Venu, Vivoactive, Instinct) | **Oarlink Bike** | Off by default: turn on the bike, Cycling Power and/or Speed and Cadence in Settings. Speed comes from your pace, cadence is your stroke rate. Set the watch's wheel size to the one in Settings (2096 mm by default). |
| The SmartRow app | the pulley's own name (Oarlink's copy) | With a SmartRow and a dongle. The app keeps working while Oarlink reads the pulley. |
| The Quiske app | **\<pod's name\> Oarlink** | With the Quiske pod as seat sensor and a dongle. The pod takes one app at a time; through the copy, the app drives the pod while Oarlink reads along. |
| Apps that take heart rate only from a sensor of their own (such as CityRow) | **Oarlink HR** | Off by default. It works on its own, whatever else you turn on, and passes on the heart rate of your strap or your rower. Most rowing apps don't need it: they read heart rate from Oarlink. |
| A Garmin watch with a Connect IQ rowing app | in the app: the pulley's copy, or **Oarlink** | Tried with Rower.IQ on a Fenix: pace, stroke rate, distance, work per stroke and force came through. Rower.IQ also comes as a data field for Garmin's own Row Indoor app; tried on the pulley's copy for 45 minutes without a hitch. In that row, with pauses, the distance and strokes the field saved came out too high (9,932 m for 8,805 m rowed), as if it counted on in the pauses; the numbers Garmin takes over ANT+ were right. |
| Home Assistant | MQTT | See [Sessions and services](sessions.md#mqtt-and-home-assistant). |

## Bluetooth dongles and places

Each device Oarlink offers your apps over Bluetooth takes a place on a radio: a TP-Link UB500 dongle holds three (it refuses a fourth), the Pi's built-in radio on its own holds one. You only choose what Oarlink offers; it puts each device on a dongle with room, and moves them when a dongle comes or goes. **Settings, Bluetooth radios** and **Devices** show how many places are in use. When they are all taken, Oarlink says what it can't offer: turn off something you don't use, or plug in another dongle.

**Two apps on the same device**, such as Zwift and Kinomap both on **Oarlink**, works while that dongle has a place left: an app takes one, and so does each other device still on offer. If the second app doesn't find Oarlink, turn off a device you don't use. Both get the same numbers. Only the app that came first can reset the session, so opening another one halfway doesn't cut your row in two.

Without a dongle, the built-in radio offers one device (Settings: "Without a Bluetooth dongle, offer only") and reads the rower and the strap at the same time.

The rower, the strap and the seat pod are read by the built-in radio by default. Under **Settings, Advanced**, each can get a radio of its own; a dongle that reads a source is then not used for apps.
