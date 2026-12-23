#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# deploy/os_updates.py with real packages: in a new Debian trixie (arm64) with Raspberry Pi's archive
# beside Debian's, as on a Pi. Changes the system it runs in: only for a container
# (.github/workflows/os-updates.yml). systemctl is a stand-in, as a container has no systemd.
set -euo pipefail
[ -n "${CI:-}" ] && [ "$(id -u)" -eq 0 ] || { echo "only in CI, as root" >&2; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
KEYS=https://archive.raspberrypi.com/debian/pool/main/r/raspberrypi-archive-keyring/raspberrypi-archive-keyring_2025.1+rpt1_all.deb
KEYS_SHA256=2e727149d7acb8cc7f604e66d0049161039c8aa1eaf1175e54f9e69d963d60e4
STATUS=/var/lib/oarlink-os-updates/status.json

step() { echo; echo "=== $*"; }
die() { echo "FAILED: $*" >&2; exit 1; }
version() { dpkg-query -W -f='${Version}' "$1"; }
field() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2]))' "$STATUS" "$1"; }

step "a Pi with packages that are behind"
apt-get update -qq
# Debian's own release before Raspberry Pi's archive is known: Wi-Fi's package, of which that has a newer
apt-get install -y -qq --no-install-recommends python3 python3-apt ca-certificates curl wpasupplicant >/dev/null
# Something Debian's security archive has a fix for, put back to the version before it
cat >/tmp/behind.py <<'E'
import apt
found = []
for package in apt.Cache():
    of = {}
    for version in package.versions:
        for origin in version.origins:
            of.setdefault(origin.label, []).append(version)
    if not of.get("Debian") or not of.get("Debian-Security") or package.architecture() != "arm64":
        continue
    old, new = max(of["Debian"]), max(of["Debian-Security"])
    if old < new and package.name in ("libssl3t64", "libxml2", "libsqlite3-0", "libexpat1", "libgnutls30t64", "sudo"):
        found.append(f"{package.name}={old.version}")
print(" ".join(found))
E
BEHIND=$(python3 /tmp/behind.py)
echo "behind: ${BEHIND:-none}"
[ -z "$BEHIND" ] || apt-get install -y -qq --no-install-recommends --allow-downgrades $BEHIND >/dev/null
# Its key comes in a package, as on a Pi; checked here, as nothing vouches for it yet
curl -sSf --retry 3 -o /tmp/key.deb "$KEYS"
echo "$KEYS_SHA256  /tmp/key.deb" | sha256sum -c - >/dev/null || die "another key package than expected"
dpkg -i /tmp/key.deb >/dev/null
echo "deb [signed-by=/usr/share/keyrings/raspberrypi-archive-keyring.pgp] https://archive.raspberrypi.com/debian trixie main" >/etc/apt/sources.list.d/raspi.list
echo 'Acquire::Retries "3";' >/etc/apt/apt.conf.d/80mine
apt-get update -qq

cat >/usr/local/bin/systemctl <<'E'
#!/bin/sh
echo "$*" >>/tmp/systemctl
E
chmod 755 /usr/local/bin/systemctl
install -m 0755 "$HERE/../../deploy/os_updates.py" /usr/local/sbin/oarlink-os-updates
mkdir -p /run/lock /run/oarlink
apt-cache policy libc6 libssl3t64 openssl wpasupplicant | grep -E "^[a-z]|Installed|Candidate"

step "the units"
apt-get install -y -qq --no-install-recommends systemd >/dev/null
install -m 0644 "$HERE"/../../deploy/oarlink-os-updates* /etc/systemd/system/
systemd-analyze verify /etc/systemd/system/oarlink-os-updates* 2>&1 | grep oarlink && die "the units" || true
systemd-analyze calendar --iterations=1 "$(sed -n 's/^OnCalendar=//p' /etc/systemd/system/oarlink-os-updates.timer)"

step "a Pi that updates itself is left alone"
echo 'APT::Periodic::Unattended-Upgrade "1";' >/etc/apt/apt.conf.d/20auto-upgrades
! oarlink-os-updates on || die "switched on beside the owner's own"
! command -v unattended-upgrade || die "installed something"
rm /etc/apt/apt.conf.d/20auto-upgrades

step "on"
oarlink-os-updates on
grep -q "enable --now oarlink-os-updates.timer" /tmp/systemctl || die "no timer"
command -v unattended-upgrade
apt-config dump APT::Periodic::Unattended-Upgrade | grep -q '"1"' && die "Debian's own nightly run is on too" || true

step "while someone rows"
dpkg -l >/tmp/before
echo "{\"time\": $(date +%s), \"metrics\": {\"state\": \"rowing\"}}" >/run/oarlink/status.json
oarlink-os-updates run
dpkg -l | cmp - /tmp/before || die "installed while someone rows"
rm /run/oarlink/status.json

step "try: says it, changes nothing"
oarlink-os-updates try >/tmp/try 2>&1 || { cat /tmp/try; die "try"; }
grep -iE "would|packages that|allowed origins|whitelist" /tmp/try | cut -c1-400 || true
dpkg -l | cmp - /tmp/before || die "try installed something"

WIFI=$(version wpasupplicant)
rowing() { while :; do echo "{\"time\": $(date +%s), \"metrics\": {\"state\": \"rowing\"}}" >/run/oarlink/new; mv /run/oarlink/new /run/oarlink/status.json; sleep 1; done; }

step "someone starts to row before the first package, and after it"
for moment in before after; do
    oarlink-os-updates run >/tmp/run 2>&1 &
    RUN=$!
    if [ $moment = before ]; then
        sleep 1
    else
        for _ in $(seq 600); do
            ! kill -0 $RUN 2>/dev/null || dpkg -l | cmp -s - /tmp/before || break
            kill -0 $RUN 2>/dev/null || break
            sleep 0.1
        done
    fi
    rowing &
    ROWING=$!
    wait $RUN || { cat /tmp/run; die "stopped with an error"; }
    kill $ROWING; wait $ROWING 2>/dev/null || true
    rm -f /run/oarlink/status.json
    echo "$moment: $(grep oarlink-os-updates /tmp/run | tr '\n' ' ')"
    [ -z "$(dpkg --audit)" ] || die "a package was left half installed"
    [ $moment = after ] || dpkg -l | cmp - /tmp/before || die "installed while someone rows"
done

step "a night"
oarlink-os-updates run || { oarlink-os-updates status; die "run"; }
oarlink-os-updates status

step "what it may have done, and no more"
[ "$(field ok)" = True ] || die "not ok"
[ "$(version wpasupplicant)" = "$WIFI" ] || die "Wi-Fi was changed"
apt-cache policy wpasupplicant | grep -q "Candidate: $WIFI" && die "nothing newer for Wi-Fi: this tried nothing" || true
cat >/tmp/check.py <<'E'
import re, sys
import apt
sys.path.insert(0, sys.argv[1])
import os_updates as rules
allowed_somewhere = 0
before = dict(re.findall(r"^\w\w +(\S+) +(\S+)", open("/tmp/before").read(), re.M))
for package in apt.Cache():
    if not package.is_installed:
        continue
    here = package.installed
    name = package.name if package.name in before else package.fullname
    was = before.get(name) or before.get(f"{package.shortname}:{here.architecture}")
    labels = {origin.label for origin in here.origins if origin.label}
    changed = was != here.version
    ours = package.shortname in rules.FROM_RASPBERRY_PI
    if changed:
        allowed_somewhere += 1
        print("changed:", package.shortname, was, "->", here.version, sorted(labels))
        assert "Debian-Security" in labels or (ours and "Raspberry Pi Foundation" in labels), package.name
        assert not package.shortname.startswith(rules.BY_HAND), package.name
    for version in package.versions:  # nothing left behind that it should have brought
        of = {origin.label for origin in version.origins}
        if version > here and not package.shortname.startswith(rules.BY_HAND):
            assert "Debian-Security" not in of, f"{package.name} {version} still waits"
            assert not (ours and "Raspberry Pi Foundation" in of), f"{package.name} {version} still waits"
assert allowed_somewhere, "nothing was behind: this tried nothing"
E
python3 -B /tmp/check.py "$HERE/../../deploy"
[ ! -e /run/reboot-required ] || echo "(a restart is asked for)"
! grep -E "reboot|restart oarlink" /tmp/systemctl || die "restarted something"

step "off"
oarlink-os-updates off
[ "$(field on)" = False ] || die "still on"
echo; echo "ALL GOOD"
