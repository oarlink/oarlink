# Install and upkeep

[Back to the documentation](README.md)

## What you need

**Required**

- A **Raspberry Pi** with Bluetooth and Wi-Fi, on **Raspberry Pi OS trixie** (Python 3.11 or newer). Tested on a Raspberry Pi 3B; other models should work but have not been tried.
- A **rower** Oarlink can read: see [Rowers](rowers.md).

**Recommended**

- A **Bluetooth 5 USB dongle** (tested: TP-Link UB500). With a dongle each device Oarlink offers your apps is a device of its own, and the Pi's built-in radio is left for the rower and the strap. A dongle holds three devices for apps; the built-in radio on its own holds one. Oarlink puts each device on a dongle with room by itself.
- A **second dongle** if you use many apps at once. A dongle plugged in later is used once nobody rows.
- An **ANT+ USB stick** (Dynastream ANTUSB2 or ANTUSB-m) for Garmin watches over ANT+, ANT+ straps and an ANT+ temperature sensor.
- A **heart-rate strap**, ANT+ or Bluetooth. For heart-rate variability: a Bluetooth strap that sends beat-to-beat intervals, such as a Polar H10.

**For the coach**

- A **force curve**: a SmartRow pulley, a Concept2 PM, or a flywheel sensor. Without one, the coach stays quiet.
- Optional, a **seat sensor**: a TF-Luna lidar behind the rails, or a Quiske pod on the seat. See [Sensors](sensors.md).

## Install from the SD card image

The easy way for a new card: Raspberry Pi OS Lite (64-bit) with Oarlink already on it. No commands to type. It is for a Raspberry Pi with a 64-bit processor; tested on a Raspberry Pi 3B.

Writing a card erases all that is on it. Do you already row with Oarlink? Use another card, or [take your sessions along](#a-new-sd-card-or-a-new-version-of-raspberry-pi-os) first.

1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/), version 2 or newer: an older one doesn't apply your name, user and Wi-Fi to this image.
2. Download [oarlink.rpi-imager-manifest](https://github.com/oarlink/oarlink/releases/latest/download/oarlink.rpi-imager-manifest) and open it with Imager. If it doesn't open by itself: in Imager, **App Options, Content Repository, Edit, Use custom file**, then **Apply & Restart**. Imager downloads the image itself.
3. Choose your Raspberry Pi, **Oarlink** and your card.
4. Fill in `oarlink` as the hostname (also its name when you leave that empty), a user with a password, and your Wi-Fi. Is there an Oarlink on your network already? Then give this one another name. Turn on SSH if you want to use the commands on these pages. The image has no user or password of its own.
5. Write the card, put it in the Pi and turn it on. The first start takes longer than later ones.
6. Open **http://oarlink.local/**, or the name you gave it, and go through [the first setup](#the-first-setup) right away: until there is a PIN, anyone on your network can choose it.

Don't choose the `.img.xz` file itself in Imager: it then can't fill in your name, user and Wi-Fi. Later versions of Oarlink come through [Updates](#updates); you don't need a new image for them.

## Install

For a Pi that already runs Raspberry Pi OS. From PyPI, on the Pi:

```sh
sudo apt install python3-venv
python3 -m venv ~/oarlink-setup
~/oarlink-setup/bin/pip install oarlink
sudo ~/oarlink-setup/bin/oarlink-setup --enable
```

`~/oarlink-setup` holds only the installer; Oarlink itself goes into `/opt/oarlink`.

Or from a checkout of the repository, for development:

```sh
sudo apt install git
git clone https://github.com/oarlink/oarlink.git
cd oarlink
sudo sh deploy/install.sh --enable
```

The installer (`oarlink-setup` runs the same `deploy/install.sh`):

- creates a service user `oarlink` without a login;
- installs Oarlink in its own virtual environment in `/opt/oarlink`;
- writes default settings to `/etc/oarlink/settings.toml`, and never overwrites existing ones;
- keeps sessions and workouts in `/var/lib/oarlink`;
- installs the systemd service, udev rules for the ANT+ stick and a Concept2 PM, and a polkit rule so the web page can restart and shut down the Pi;
- puts a helper for automatic security updates of the Pi's system in place, **switched off**: it installs nothing (see [Updates](#updates));
- with `--enable`, starts Oarlink now and at every boot. Without it: `sudo systemctl enable --now oarlink` later.

Stop other bridges (PiRowFlo, SmartRowBridge) before enabling Oarlink: it takes the Bluetooth dongle and the ANT+ stick for itself.

## The first setup

Open **http://\<your-pi's-name\>.local/** on a tablet or phone on the same Wi-Fi. The first visit sets Oarlink up step by step:

1. **A PIN** of 6 to 12 digits, typed on a number pad. Every device asks for it once, before it shows anything, and then stays logged in for six months after you last used it. Rowing itself, your apps and the saving of sessions go on without anyone logged in.
2. **Your rower**: "Let Oarlink find it", or a specific one.
3. **Apps and watches**: what Oarlink offers.
4. **Heart rate**: ANT+, Bluetooth, or both.
5. **The coach**: your FTP and heart-rate figures, or taken from intervals.icu.
6. **Uploads**: intervals.icu, Strava and Claude, each optional.
7. **Check**: Oarlink shows live whether it finds your rower, your strap and your apps.

Everything can be changed later under **Settings**.

## Updates

**Settings, Oarlink and the Pi**: Oarlink looks on PyPI once a day and shows a new version with what is new. **Install** puts it in, restarts and checks for half a minute that the new version keeps running; if it doesn't, the version before comes back by itself. **Back** returns to the version before when you want to. Oarlink never installs an update by itself. From a checkout instead: `git pull && sudo sh deploy/install.sh --enable`.

On Raspberry Pi OS trixie (64-bit), an update brings the versions of the packages Oarlink was tested with (`deploy/constraints.txt`).

**System files**: an update can't renew the few files Oarlink has in the Pi's system (its systemd units, the update helper, the udev rules). When a version changes one of those, Settings says so and shows the command that renews them.

Updates of Raspberry Pi OS itself are yours to install: `sudo apt update && sudo apt full-upgrade`. Or let Oarlink install the security updates: turn on **Install them automatically** under **Settings, Oarlink and the Pi, The Pi's own security updates**. It is off until you do. They come every night, never while someone rows, and the Pi never restarts by itself. The same place shows how the last night went, whether the Pi needs a restart, and how many other updates, such as a new kernel, wait for you; an alert says when they keep failing. Where the Pi already installs updates by itself, Oarlink leaves that as it is. On the command line: `sudo oarlink-os-updates on` or `off`.

## A new SD card, or a new version of Raspberry Pi OS

For a new main version of Raspberry Pi OS (a new Debian name, such as after trixie), start with a fresh card rather than upgrading the old one in place. Keep the old card until the new one works.

1. **Settings, Sessions and services, Copy of your sessions**: download the zip, with the raw data if you want to keep that. For workout files too: `sudo bash deploy/backup.sh`, from a checkout.
2. Write down the settings you changed. They don't come along, and neither do your PIN, keys and links.
3. Write the new card, [install Oarlink](#install) and go through [the first setup](#the-first-setup). Look at every step: a new Oarlink has the default settings, so a service you link again gets your next rows, even if you had it switched off before.
4. Put the zip back under **Copy of your sessions**. Sessions from before you linked a service are not uploaded to it again.
5. Connect your apps and watch once; some ask to pair again.

## Upkeep

| Task | How |
|---|---|
| See what Oarlink does | `journalctl -u oarlink -f` |
| Restart | **Settings, Oarlink and the Pi**, or `sudo systemctl restart oarlink` |
| Shut down the Pi | **Settings, Oarlink and the Pi**, before you take its power off |
| Health check (changes nothing) | `sudo bash deploy/health_check.sh` |
| Backup of sessions, workouts and settings (no keys, tokens or PIN) | `sudo bash deploy/backup.sh` |
| Hold Oarlink off without uninstalling | `sudo touch /etc/oarlink/disabled` |
| Uninstall, keeping the settings | `sudo ~/oarlink-setup/bin/oarlink-setup --uninstall` (from a checkout: `sudo sh deploy/install.sh --uninstall`) |
| Uninstall, settings too | the same with `--uninstall --purge`. Your saved sessions stay in `/var/lib/oarlink` until you delete them |

A **Wi-Fi watchdog** comes with the install (on with `--enable`): it pings the router once a minute and reconnects after two silent minutes, as a Pi can drop off a mesh network without noticing. The install also turns off the power saving of the Pi's Wi-Fi: with it, the Pi misses many of the questions who `<your-pi's-name>.local` is. If that address still fails now and then, use the Pi's IP address; your router lists it.

**A hanging Oarlink** is restarted within a minute or two by systemd, and one that has grown far too large in memory restarts itself while nobody rows. `journalctl -u oarlink` says why.

**The Pi itself**: Oarlink warns under **Alerts** when the SD card is almost full, when the Pi gets too little power or is too hot, and when it can't keep up. The current figures are under **Settings, Oarlink and the Pi, Live details**.

**Updates without sudo's password**: `sudo sh deploy/allow_user.sh <user>` lets one user restart Oarlink and install a new wheel (put in `/var/tmp/oarlink-update`, then `sudo oarlink-update`) without typing a password. It is limited to those commands; read the script's header for what it gives away. `--undo <user>` takes it back.

**WaterRower S4**: it stays on while its USB cable is in, even when Oarlink lets go of it, so its batteries run down. Pull the cable from the S4 after rowing.
