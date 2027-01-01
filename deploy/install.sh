#!/bin/sh
# Install Oarlink on Raspberry Pi OS (trixie). From PyPI, through oarlink-setup (setup_pi.py),
# which runs this script from the installed package with OARLINK_VERSION set:
#
#   sudo ~/oarlink-setup/bin/oarlink-setup --enable
#
# or from a checkout of the repository:
#
#   sudo sh deploy/install.sh            install or update; the service is not started
#   sudo sh deploy/install.sh --enable   ... and start it now and at every boot
#   sudo sh deploy/install.sh --uninstall [--purge]
#
# Never overwrites /etc/oarlink/settings.toml. The web page asks for a PIN on the first visit.
# Oarlink takes the Bluetooth dongle and the ANT+ stick: stop PiRowFlo and SmartRowBridge
# before enabling it.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"  # this script's folder: the service files are beside it
PREFIX=/opt/oarlink
CONF=/etc/oarlink
UNIT=/etc/systemd/system/oarlink.service
UDEV=/etc/udev/rules.d/70-oarlink.rules
POLKIT=/etc/polkit-1/rules.d/50-oarlink.rules
WATCHDOG=/usr/local/sbin/oarlink-wifi-watchdog
WATCHDOG_UNITS="/etc/systemd/system/oarlink-wifi-watchdog.service /etc/systemd/system/oarlink-wifi-watchdog.timer"
UPDATER=/usr/local/sbin/oarlink-update
WIFI_CONF=/etc/NetworkManager/conf.d/oarlink-wifi.conf
UPDATE_UNITS="/etc/systemd/system/oarlink-update.path /etc/systemd/system/oarlink-update.service"
OS_UPDATER=/usr/local/sbin/oarlink-os-updates
HEALTH=/usr/local/sbin/oarlink-health
OS_UNITS="oarlink-os-updates.service oarlink-os-updates.timer oarlink-os-updates-request.path oarlink-os-updates-request.service"

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
# SYSTEMD_OFFLINE: this system doesn't run now (an SD card image is being made)
switch_on() { if [ -n "${SYSTEMD_OFFLINE:-}" ]; then systemctl enable "$@"; else systemctl enable --now "$@"; fi; }

[ "$(id -u)" -eq 0 ] || die "run with sudo"

ENABLE=0; UNINSTALL=0; PURGE=0
for arg in "$@"; do
    case "$arg" in
        --enable) ENABLE=1 ;;
        --uninstall) UNINSTALL=1 ;;
        --purge) PURGE=1 ;;
        *) die "unknown option $arg" ;;
    esac
done

if [ "$UNINSTALL" -eq 1 ]; then
    systemctl disable --now oarlink.service oarlink-wifi-watchdog.timer oarlink-update.path \
        oarlink-os-updates-request.path 2>/dev/null || true
    [ ! -x "$OS_UPDATER" ] || "$OS_UPDATER" off || true  # it finishes a package it is installing
    for unit in $OS_UNITS; do rm -f "/etc/systemd/system/$unit"; done
    rm -f "$OS_UPDATER"
    rm -rf /var/lib/oarlink-os-updates
    rm -f "$UNIT" "$UDEV" "$POLKIT" "$WATCHDOG" $WATCHDOG_UNITS "$UPDATER" $UPDATE_UNITS "$WIFI_CONF" "$HEALTH"
    systemctl daemon-reload
    udevadm control --reload
    rm -rf "$PREFIX"
    if [ "$PURGE" -eq 1 ]; then
        rm -rf "$CONF"
        userdel oarlink 2>/dev/null || true
        say "Oarlink removed, settings and user too."
    else
        say "Oarlink removed; settings kept in $CONF (--purge removes them)."
    fi
    [ ! -d /var/lib/oarlink ] || say "Your saved sessions are still in /var/lib/oarlink. To delete them for good: sudo rm -r /var/lib/oarlink"
    exit 0
fi

. /etc/os-release 2>/dev/null || true
[ "${VERSION_CODENAME:-}" = "trixie" ] || say "Note: tested on Raspberry Pi OS trixie, this is ${VERSION_CODENAME:-unknown}."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "Python 3.11 or newer needed"
python3 -c 'import venv, ensurepip' 2>/dev/null || { say "Installing python3-venv"; apt-get install -y python3-venv; }

if ! id oarlink >/dev/null 2>&1; then
    say "Creating the service user oarlink"
    useradd --system --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin oarlink
fi
usermod -a -G dialout,plugdev oarlink
# a flywheel sensor: /dev/gpiochip* belongs to the group gpio on Raspberry Pi OS
! getent group gpio >/dev/null || usermod -a -G gpio oarlink

say "Installing Oarlink into $PREFIX"
[ -d "$PREFIX/venv" ] || python3 -m venv "$PREFIX/venv"
# The venv is the service user's own: oarlink-update installs updates into it as oarlink. So root
# doesn't run anything from it either.
chown -R oarlink:oarlink "$PREFIX/venv"
cd /
in_venv() { program=$1; shift; runuser -u oarlink -- "$PREFIX/venv/bin/$program" "$@"; }
in_venv pip install --no-cache-dir --quiet --upgrade pip
EXTRAS=ble,ant,s4,web,claude  # claude: optional reports, off until set up
PINS=/dev/null
LOCK=
case "$(uname -m)" in
    aarch64 | x86_64)
        # flywheel: gpiod for a sensor on a GPIO pin; PyPI has its wheels for 64-bit systems only.
        EXTRAS="$EXTRAS,flywheel"
        # The tested package versions, on the Python they were tested on: not all exist for another
        ! in_venv python -I -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))' || { PINS=$HERE/constraints.txt; LOCK=$HERE/requirements.lock; }
        ;;
esac
# A copy that oarlink can read: a home folder may be closed to other users
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cp "$PINS" "$WORK/constraints.txt"
if [ -n "${OARLINK_VERSION:-}" ]; then
    case "$OARLINK_VERSION" in *[!0-9.]*) die "unexpected version $OARLINK_VERSION" ;; esac
    FROM="oarlink[$EXTRAS]==$OARLINK_VERSION"  # from PyPI
else  # the checkout
    mkdir "$WORK/oarlink"
    (cd "$HERE/.." && cp -R pyproject.toml README.md LICENSE NOTICE.md src deploy "$WORK/oarlink/")
    FROM="$WORK/oarlink[$EXTRAS]"
fi
chown -R oarlink:oarlink "$WORK"
if [ -n "$LOCK" ]; then
    # Only files that fit the hashes this Oarlink came with, and from PyPI itself: Raspberry Pi OS also
    # looks on piwheels.org, whose packages are built anew and so differ
    cp "$LOCK" "$WORK/requirements.lock"
    chown oarlink:oarlink "$WORK/requirements.lock"
    runuser -u oarlink -- env PIP_CONFIG_FILE=/dev/null "$PREFIX/venv/bin/pip" install --no-cache-dir --quiet --no-deps \
        --require-hashes -r "$WORK/requirements.lock"
fi
in_venv pip install --no-cache-dir --quiet -c "$WORK/constraints.txt" "$FROM"

install -d -m 0750 -o oarlink -g oarlink "$CONF"
# Planned workouts for the coach: FIT workout files put here (sudo install -o oarlink W.fit ...)
install -d -m 0755 -o oarlink -g oarlink /var/lib/oarlink /var/lib/oarlink/workouts
if [ ! -f "$CONF/settings.toml" ]; then
    say "Writing default settings to $CONF/settings.toml"
    in_venv python -c "from pathlib import Path; from oarlink import settings as s; s.save(s.Settings(), Path('$CONF/settings.toml'))"
fi
chown oarlink:oarlink "$CONF/settings.toml"
chmod 0600 "$CONF/settings.toml"

install -m 0644 "$HERE/70-oarlink.rules" "$UDEV"
install -m 0644 "$HERE/50-oarlink.rules" "$POLKIT"
install -m 0644 "$HERE/oarlink.service" "$UNIT"
# The Wi-Fi watchdog (wifi_watchdog.sh): reconnects Wi-Fi when the router stops answering
install -m 0755 "$HERE/wifi_watchdog.sh" "$WATCHDOG"
for unit in oarlink-wifi-watchdog.service oarlink-wifi-watchdog.timer; do
    install -m 0644 "$HERE/$unit" "/etc/systemd/system/$unit"
done
# Wi-Fi without power saving, so <name>.local keeps answering: now, and at every connection after this
install -D -m 0644 "$HERE/oarlink-wifi.conf" "$WIFI_CONF"
nmcli general reload conf >/dev/null 2>&1 || true
for net in /sys/class/net/*/wireless; do
    [ ! -d "$net" ] || iw dev "$(basename "$(dirname "$net")")" set power_save off 2>/dev/null || true
done
# Updates from Settings (selfupdate.py): the helper, and the unit that runs it when asked
install -m 0755 -o root -g root "$HERE/oarlink-update" "$UPDATER"
for unit in oarlink-update.path oarlink-update.service; do
    install -m 0644 "$HERE/$unit" "/etc/systemd/system/$unit"
done
# Security updates of the system itself (os_updates.py): off until someone turns them on
install -m 0755 -o root -g root "$HERE/os_updates.py" "$OS_UPDATER"
for unit in $OS_UNITS; do
    install -m 0644 "$HERE/$unit" "/etc/systemd/system/$unit"
done
# A look at everything, for a person to run: sudo oarlink-health
install -m 0755 -o root -g root "$HERE/health_check.sh" "$HEALTH"
udevadm control --reload || true  # nothing to reload while an SD card image is made
udevadm trigger --subsystem-match=usb --attr-match=idVendor=0fcf || true
udevadm trigger --subsystem-match=hidraw || true  # a Concept2 PM already plugged in
systemctl daemon-reload
# These wait for a request from Settings; they do nothing until then
switch_on oarlink-update.path oarlink-os-updates-request.path

if [ "$ENABLE" -eq 1 ]; then
    systemctl enable oarlink.service
    switch_on oarlink-wifi-watchdog.timer
    systemctl restart oarlink.service
    say "Oarlink is running: http://$(hostname).local/  (logs: journalctl -u oarlink -f)"
    # No PIN asked here: with one, the web page skips its step-by-step setup (until 25 Dec 2026 it did)
    if ! grep -q '^pin_hash = "scrypt' "$CONF/settings.toml"; then
        say "Now open that address on a phone or tablet on the same Wi-Fi. It sets Oarlink up step by step, starting with a PIN."
        say "Do it right away: until there is a PIN, anyone on your network can choose it."
    fi
else
    say "Installed, not started. Start with:  sudo systemctl enable --now oarlink"
fi
