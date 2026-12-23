#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Installing, updating and removing Oarlink as docs/install.md says, on a new Debian trixie (arm64)
# that systemd runs: .github/workflows/install.yml starts it, with this checkout in /src and its
# wheel, as version 9.9.9, in /wheels. Changes the system it runs in: only for a container.
#
#   install.sh pypi       a new Pi, from the package; an update after that; then removed, all of it
#   install.sh upgrade    a Pi with 0.1.3 from PyPI: Settings' Install, then the one command
#   install.sh checkout   from a checkout of the repository; then removed, but not the settings
#   install.sh rebooted   after a restart of the system: does it run by itself?
set -euo pipefail
[ -n "${CI:-}" ] && [ "$(id -u)" -eq 0 ] || { echo "only in CI, as root" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
SETTINGS=/etc/oarlink/settings.toml
VENV=/opt/oarlink/venv

step() { echo; echo "=== $*"; }
die() {
    echo "FAILED: $*" >&2
    systemctl status oarlink --no-pager -l >&2 || true
    journalctl -u oarlink -u oarlink-update --no-pager -n 60 >&2 || true
    exit 1
}
as_pi() { runuser -u pi -- env HOME=/home/pi bash -c "$1"; }  # a user with sudo, as on a Pi
answers() { curl -s -o /dev/null -m 5 http://127.0.0.1/; }  # its page, or the way to its login
this_run() { journalctl -u oarlink --no-pager "_SYSTEMD_INVOCATION_ID=$(systemctl show oarlink -p InvocationID --value)"; }
installed() { runuser -u oarlink -- "$VENV/bin/python" -I -c 'import oarlink; print(oarlink.__version__)'; }

runs() {  # version: it answers as that version, and stays up
    for _ in $(seq 60); do answers && break; sleep 1; done
    answers || die "no answer from Oarlink"
    this_run | grep -F "Oarlink $1 starting" || die "another version than $1"
    before=$(systemctl show oarlink -p InvocationID --value)
    sleep 12
    [ "$(systemctl show oarlink -p InvocationID --value)" = "$before" ] || die "it started again by itself"
    [ "$(systemctl is-active oarlink)" = active ] || die "it stopped"
    [ "$(ps -o user= -p "$(systemctl show oarlink -p MainPID --value)")" = oarlink ] || die "not as its own user"
    ! this_run | grep -A12 Traceback || die "an error in its log"
    echo "Oarlink $1 runs"
}

in_place() {  # the files and rights install.sh is there for
    [ "$(stat -c '%a %U' $SETTINGS)" = "600 oarlink" ] || die "$SETTINGS: $(stat -c '%a %U' $SETTINGS)"
    [ -z "$(find $VENV ! -user oarlink -print -quit)" ] || die "not oarlink's own: $(find $VENV ! -user oarlink | head -3)"
    for unit in oarlink.service oarlink-update.path oarlink-os-updates-request.path oarlink-wifi-watchdog.timer; do
        systemctl is-enabled --quiet $unit || die "$unit is not enabled"
    done
    ! systemctl is-enabled --quiet oarlink-os-updates.timer || die "the system's updates are switched on"
    [ -z "$(systemctl --failed --no-legend --plain | grep oarlink)" ] || die "$(systemctl --failed --no-pager)"
    systemd-analyze verify /etc/systemd/system/oarlink*.{service,path,timer} 2>&1 | grep -i oarlink && die "a unit" || true
    [ "$(outdated)" = "[]" ] || die "from another version: $(outdated)"
    echo "files, rights and units in place"
}
outdated() {
    runuser -u oarlink -- "$VENV/bin/python" -I -c 'from oarlink import system_files as s; print(s.outdated())' 2>/dev/null
}

removed() {  # nothing of it left, but for what is given
    # /var/tmp/systemd-private-*: of a run before the container stopped, which systemd-tmpfiles clears
    left=$(find / -xdev \( -path '/var/tmp/systemd-private-*' -o -path /src -o -path /wheels -o -path /home -o -path /proc -o -path /tmp -o -path /var/log \
        \) -prune -o -iname '*oarlink*' -print | grep -vxF "$1" || true)
    [ -z "$left" ] || die "left behind: $left"
    ! answers || die "it still answers"
    echo "removed"
}

case "${1:-}" in
pypi)
    step "a new Pi, with the commands of docs/install.md"
    grep -q 'oarlink-setup/bin/oarlink-setup --enable' /src/docs/install.md || die "docs/install.md says something else"
    as_pi 'sudo apt-get install -y -qq python3-venv >/dev/null
        python3 -m venv ~/oarlink-setup && ~/oarlink-setup/bin/pip install -q oarlink
        sudo ~/oarlink-setup/bin/oarlink-setup --enable'
    runs 9.9.9
    in_place
    [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/api/settings)" = 401 ] || die "settings without a PIN"
    step "the tested versions of its packages"
    sed 's/#.*//; s/;.*//; s/[[:space:]]//g; /^$/d' /src/deploy/constraints.txt | tr 'A-Z_' 'a-z-' | sort >/tmp/tested
    runuser -u oarlink -- $VENV/bin/pip list --format=freeze 2>/dev/null | tr 'A-Z_' 'a-z-' | sort >/tmp/have
    other=$(comm -13 /tmp/tested /tmp/have | grep -v '^oarlink==\|^pip==' || true)
    [ -z "$other" ] || die "not the tested ones: $other"
    echo "$(wc -l </tmp/have) packages"
    step "the same command once more changes nothing"
    cp $SETTINGS /tmp/settings
    as_pi 'sudo ~/oarlink-setup/bin/oarlink-setup --enable'
    cmp $SETTINGS /tmp/settings || die "the settings changed"
    runs 9.9.9
    in_place
    ;;
rebooted)
    step "after a restart of the system"
    runs 9.9.9
    in_place
    [ "$2" = pypi ] || exit 0
    step "removed, settings too"
    as_pi 'sudo ~/oarlink-setup/bin/oarlink-setup --uninstall --purge' | tee /tmp/said
    grep -q 'saved sessions are still in /var/lib/oarlink' /tmp/said && [ -d /var/lib/oarlink ] || die "the sessions"
    removed "$(find /var/lib/oarlink -iname '*oarlink*' 2>/dev/null || true)"
    ! id oarlink 2>/dev/null || die "the user is still there"
    ;;
upgrade)
    step "a Pi with 0.1.3"
    as_pi 'sudo apt-get install -y -qq python3-venv >/dev/null
        python3 -m venv ~/oarlink-setup && ~/oarlink-setup/bin/pip install -q oarlink==0.1.3
        sudo ~/oarlink-setup/bin/oarlink-setup --enable'
    runs 0.1.3
    systemctl stop oarlink
    sed -i '0,/^max_heart_rate_bpm *=.*/s//max_heart_rate_bpm = 187/; 0,/^ftp_w *=.*/s//ftp_w = 187/' $SETTINGS
    grep -n ' = 187' $SETTINGS || die "no setting to change"
    install -d -o oarlink -g oarlink /var/lib/oarlink/sessions
    echo '{}' >/var/lib/oarlink/sessions/2026-01-01T000000.json
    chown oarlink:oarlink /var/lib/oarlink/sessions/*.json
    systemctl start oarlink
    step "Install in Settings: 0.1.3's own helper puts the new version in"
    install -d -o oarlink -g oarlink /var/lib/oarlink/update
    install -o oarlink -g oarlink /wheels/oarlink-9.9.9-*.whl /var/lib/oarlink/update/
    runuser -u oarlink -- touch /var/lib/oarlink/update/request
    for _ in $(seq 100); do [ -e /var/lib/oarlink/update/request ] || break; sleep 2; done
    [ ! -e /var/lib/oarlink/update/request ] || die "the request was never answered"
    cat /var/lib/oarlink/update/result.json
    grep -q '"ok": true' /var/lib/oarlink/update/result.json || die "the update failed"
    runs 9.9.9
    [ "$(outdated)" != "[]" ] || die "it should say that the system files are older"
    step "the one command Settings gives then"
    command=$(runuser -u oarlink -- $VENV/bin/python -I -c 'from oarlink import system_files as s; print(s.COMMAND)')
    echo "$command"
    as_pi "$command"
    runs 9.9.9
    in_place
    [ "$(grep -c ' = 187' $SETTINGS)" -ge 1 ] || die "the settings were lost"
    [ -e /var/lib/oarlink/sessions/2026-01-01T000000.json ] || die "the session was lost"
    step "an update with the new helper"
    install -d /var/tmp/oarlink-update
    cp /wheels/oarlink-9.9.9-*.whl /var/tmp/oarlink-update/
    /usr/local/sbin/oarlink-update
    runs 9.9.9
    in_place
    ;;
checkout)
    step "from a checkout, without python3-venv, not started"
    cp -R /src /home/pi/oarlink && chown -R pi:pi /home/pi/oarlink && chmod 700 /home/pi
    as_pi 'cd ~/oarlink && sudo sh deploy/install.sh'
    ! systemctl is-active --quiet oarlink || die "it was started"
    as_pi 'sudo systemctl enable --now oarlink'
    runs "$(sed -n 's/^__version__ = "\(.*\)"/\1/p' /src/src/oarlink/__init__.py)"
    as_pi 'cd ~/oarlink && sudo sh deploy/install.sh --enable'
    runs "$(installed)"
    in_place
    step "the health check and the backup"
    as_pi 'cd ~/oarlink && sudo bash deploy/health_check.sh' | tee /tmp/health || true
    [ "$(grep 'FAIL  ' /tmp/health)" = "  FAIL  no Bluetooth radio found" ] || die "health_check.sh"  # as there is none
    as_pi 'cd ~/oarlink && sudo bash deploy/backup.sh' || die "backup.sh"
    step "removed, but not the settings"
    as_pi 'cd ~/oarlink && sudo sh deploy/install.sh --uninstall'
    [ -e $SETTINGS ] || die "the settings are gone"
    removed "$(find /etc/oarlink /var/lib/oarlink -iname '*oarlink*' 2>/dev/null || true)"
    ;;
*) echo "pypi, upgrade, checkout or rebooted" >&2; exit 2 ;;
esac
echo; echo "ALL GOOD: $1"
