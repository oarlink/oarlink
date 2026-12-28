# Troubleshooting

[Back to the documentation](README.md)

## Where to look

- **Alerts** on the live page: a button with a count in the header, when something needs you. Only "sessions are not being saved" also shows as a red bar.
- **Devices** (tap the status at the top left): what Oarlink is connected to, the signal, the batteries, and the places left for apps.
- **Settings, Oarlink and the Pi, Download a report**: one text file with what Oarlink runs on, its status, its settings and its log. Your PIN, keys and body numbers are not in it, and addresses are cut short.
- The log as it goes: `journalctl -u oarlink -f` on the Pi.

## What Oarlink does when something fails

Oarlink keeps running where it can:

- An output that won't start (a dongle in use, a radio that doesn't answer within 15 seconds) is left out, and **Alerts** says so; the rest runs.
- A dongle that is pulled out or hangs: Oarlink waits for it to come back and starts again without it, placing the apps on the radios that are left.
- A session that can't be written (an SD card full or read-only) is kept in memory and written as soon as it can; the page says it is not saved.
- A damaged settings file is kept as `settings.toml.bad`, and what still reads in it (the PIN first) is used.
- A radio named in the settings that isn't there gives way to the automatic choice.
- A background job (the strap, the uploads, the phone on the handle) that fails is started again.
- No internet: sessions are kept, and Oarlink tries the uploads again later.

## Common questions

**My app doesn't see Oarlink.**
Open **Devices**: is the device offered? If all places on the dongles are taken, turn off something you don't use, or plug in another dongle. Without a dongle, the Pi offers one device only.

**No heart rate from my Bluetooth strap.**
A watch or phone app may hold its connections (an H10 takes two). Use ANT+, or disconnect one of them.

**A Garmin watch shows no rower after a fresh installation.**
A new installation of Raspberry Pi OS gives the ANT+ rower a new number. Remove the old rower from the watch's sensor list and add the new one.

**A Garmin watch doesn't find the bike.**
Turn on Cycling Power and Speed and Cadence under **Settings, Apps and watches**; they are off by default.

**The coach says nothing.**
The coach needs a force curve: a SmartRow, a Concept2 PM or a flywheel sensor. In the warm-up it learns your Easy stroke first.

**I forgot my PIN.**
On the Pi: `sudo -u oarlink /opt/oarlink/venv/bin/python -m oarlink --set-pin`, then `sudo systemctl restart oarlink`. Every device then asks for the new PIN once.

**Oarlink picked up someone else's strap or rower.**
Under **Devices, My devices**, tap **Forget** on it, or **Only this one** on yours.

Still stuck? [Open an issue](https://github.com/oarlink/oarlink/issues/new/choose) with what you see and the file from **Download a report**. Read it through first: an issue is public.
