#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Oarlink health check. Run on the Pi:
#
#   sudo oarlink-health                  as install.sh put it there
#   sudo bash deploy/health_check.sh     from a checkout
#
# Read-only: it looks at the service, the installed code, the settings, the radios and the
# ANT+ stick, programs that would take them, the current run's log, the status file, the
# saved sessions and uploads, and the Pi's power, temperature and SD card. It changes nothing
# and prints no keys or passwords. After SmartRowBridge's tools/health_check.sh (GPL-3.0).
set -u

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo bash $0" >&2
    exit 1
fi

SERVICE=oarlink
PREFIX=/opt/oarlink
PY=$PREFIX/venv/bin/python
CONF=/etc/oarlink/settings.toml
STATUS=/run/oarlink/status.json
# As the service user, whose venv it is: root runs nothing from it (install.sh)
py() { runuser -u oarlink -- "$PY" -I "$@"; }

PASS=0; WARN=0; FAIL=0
ok()      { echo "  OK    $*"; PASS=$((PASS + 1)); }
warn()    { echo "  WARN  $*"; WARN=$((WARN + 1)); }
bad()     { echo "  FAIL  $*"; FAIL=$((FAIL + 1)); }
info()    { echo "        $*"; }
section() { echo; echo "== $* =="; }

section "Service"
if [[ $(systemctl is-enabled "$SERVICE" 2>/dev/null) == enabled ]]; then
    ok "starts on boot (enabled)"
else
    warn "not enabled: sudo systemctl enable --now $SERVICE (or install.sh --enable)"
fi
if [[ $(systemctl is-active "$SERVICE" 2>/dev/null) == active ]]; then
    ok "running since $(systemctl show -p ActiveEnterTimestamp --value "$SERVICE")"
    RUNNING=1
else
    bad "not running: see journalctl -u $SERVICE -b"
    RUNNING=0
fi
restarts=$(systemctl show -p NRestarts --value "$SERVICE" 2>/dev/null)
if [[ ${restarts:-0} -eq 0 ]]; then
    ok "no crash-restarts since boot"
else
    warn "$restarts automatic restart(s) since boot: Oarlink stopped and came back"
fi

section "Installed code ($PREFIX)"
if [[ -x $PY ]]; then
    versions=$(py -c "
from importlib.metadata import version as v
names = ('oarlink', 'bumble', 'bleak', 'openant', 'aiohttp')
out = []
for n in names:
    try:
        out.append(f'{n} {v(n)}')
    except Exception:
        out.append(f'{n} missing')
print(', '.join(out))" 2>&1) && ok "$versions" || bad "library check failed: $versions"
    [[ $versions == *"oarlink missing"* || $versions == *"bumble missing"* ]] && bad "a needed library is missing: rerun install.sh"
else
    bad "no $PY: run sudo sh deploy/install.sh"
fi

section "Settings ($CONF)"
if [[ -f $CONF ]]; then
    summary=$(py -c "
import sys
from pathlib import Path
from oarlink import settings
try:
    s = settings.load(Path('$CONF'))
except Exception as exc:
    print('INVALID', exc); sys.exit(1)
o = s.outputs
outs = [n for n, on in (('FTMS', o.ftms), ('PM5', o.pm5), ('CPS', o.cps), ('CSC', o.csc),
        ('FTMS bike', getattr(o, 'ftms_bike', False)), ('ANT+', o.ant), ('SmartRow copy', o.smartrow_copy)) if on]
print(f'rower: {s.source.kind}' + (f' ({s.source.rower_address})' if s.source.rower_address else ''))
print('outputs: ' + (', '.join(outs) or 'none'))
print(f'web page: port {s.web.port}, PIN ' + ('set' if s.web.pin_hash else 'NOT set'))
print(f'coach: ' + ('on' if s.coach.enabled else 'off') + f'; sessions saved: {s.sessions.save}')
bt = len([n for n in outs if n not in ('ANT+',)])
print(f'BLUETOOTH_DEVICES={bt}')
" 2>&1)
    if [[ $summary == INVALID* ]]; then
        bad "settings do not load: ${summary#INVALID }"
    else
        ok "settings load"
        grep -v '^BLUETOOTH_DEVICES=' <<<"$summary" | sed 's/^/          /'
        grep -q 'PIN NOT set' <<<"$summary" && warn "no web page PIN yet: the web page asks for one on the first visit (or oarlink --set-pin)"
        devices=$(sed -n 's/^BLUETOOTH_DEVICES=//p' <<<"$summary")
        if [[ ${devices:-0} -gt 3 ]]; then
            warn "$devices Bluetooth devices switched on; the dongle holds 3 at once (spike 4): the rest wait for a free place"
        fi
    fi
else
    warn "no $CONF: defaults in use (install.sh writes one)"
fi
if [[ -f $CONF.bad ]]; then
    warn "$CONF.bad exists: the settings were damaged once and repaired from what could be read ($(stat -c %y "$CONF.bad" | cut -d. -f1)); delete it once the settings are checked"
fi

section "Radios and ANT+ stick"
if rfkill list bluetooth 2>/dev/null | grep -q 'Soft blocked: yes'; then
    bad "a Bluetooth radio is blocked: sudo rfkill unblock bluetooth"
else
    ok "no rfkill block"
fi
count=$(ls /sys/class/bluetooth 2>/dev/null | grep -cE '^hci[0-9]+$')
if [[ $count -ge 2 ]]; then
    ok "$count Bluetooth radios (built-in and dongle)"
elif [[ $count -eq 1 ]]; then
    warn "1 Bluetooth radio: without the dongle the apps get one device (outputs.one_radio_profile)"
else
    bad "no Bluetooth radio found"
fi
for hci in /sys/class/bluetooth/hci*; do
    [[ -e $hci ]] || continue
    name=$(basename "$hci")
    state=$(hciconfig "$name" 2>/dev/null | grep -oE 'UP RUNNING|DOWN' | head -1)
    info "$name: ${state:-unknown}"
done
ub500=$(lsusb | grep -ciE '2357:0604|0bda:8771')
dongles=0
for hci in /sys/class/bluetooth/hci*; do
    [[ -e $hci ]] || continue
    readlink -f "$hci/device" | grep -q /usb && dongles=$((dongles + 1))
done
if [[ $ub500 -ge 2 ]]; then
    ok "$ub500 TP-Link UB500 dongles on USB: the second takes the cycling profiles (CPS, CSC, bike)"
elif [[ $ub500 -eq 1 ]]; then
    ok "TP-Link UB500 dongle on USB"
else
    warn "UB500 dongle not on USB"
fi
if [[ $dongles -gt $ub500 ]]; then
    warn "$((dongles - ub500)) other Bluetooth dongle(s) on USB: Oarlink may use one for the apps (radio.second_peripheral = \"off\" to stop that)"
fi
if lsusb | grep -qiE '0fcf:100[89]'; then ok "ANT+ stick on USB"; else warn "no ANT+ stick on USB (Garmin and ANT+ straps need it)"; fi

section "Programs that would take the radios"
others=0
if pgrep -f 'pirowflo.*(waterrowerthreads|SmartRow|S4)' >/dev/null 2>&1; then
    bad "a PiRowFlo program is running: stop it at http://<pi>:9001"; others=1
fi
if [[ $(systemctl is-active smartrow-bridge 2>/dev/null) == active ]]; then
    bad "SmartRowBridge is running: sudo systemctl stop smartrow-bridge"; others=1
fi
[[ $others -eq 0 ]] && ok "no PiRowFlo or SmartRowBridge program running"

section "Log of the current run"
invocation=$(systemctl show -p InvocationID --value "$SERVICE" 2>/dev/null)
if [[ $RUNNING -eq 1 && -n $invocation ]]; then
    log=$(journalctl --no-pager -o cat _SYSTEMD_INVOCATION_ID="$invocation")
    grep -q 'Web page on port' <<<"$log" && ok "web page up" || warn "web page not up (or switched off)"
    adverts=$(grep -c 'advertising at' <<<"$log")
    [[ $adverts -gt 0 ]] && ok "$adverts Bluetooth device(s) advertising" || warn "no Bluetooth device advertising yet"
    if grep -qE 'Connected to SmartRow|Connected to the FTMS rower|S4 connected' <<<"$log"; then
        ok "rower connected: $(grep -E 'Connected to SmartRow|Connected to the FTMS rower|S4 connected' <<<"$log" | tail -1)"
    else
        warn "no rower connected yet (a SmartRow wakes when you pull the handle, an S4 when its display is on)"
    fi
    missing=$(grep -c 'No advertising set for' <<<"$log")
    [[ $missing -gt 0 ]] && warn "$missing device(s) without an advertising set: more switched on than the dongle holds"
    grep -q 'did not start; running without it' <<<"$log" && warn "an output did not start: $(grep 'did not start' <<<"$log" | tail -1 | cut -c1-120)"
    grep -q 'Could not save session' <<<"$log" && bad "a session could not be saved: $(grep 'Could not save session' <<<"$log" | tail -1 | cut -c1-120)"
    errors=$(grep -cE 'Traceback|ERROR' <<<"$log")
    if [[ $errors -eq 0 ]]; then
        ok "no errors in the log"
    else
        warn "$errors error line(s); the last:"
        grep -E 'Traceback|ERROR' <<<"$log" | tail -3 | cut -c1-160 | sed 's/^/          /'
    fi
else
    info "(not running: nothing to read)"
fi

section "Status file ($STATUS)"
if [[ -f $STATUS ]]; then
    age=$(( $(date +%s) - $(stat -c %Y "$STATUS") ))
    if [[ $age -le 5 ]]; then ok "written ${age} s ago"; else bad "last written ${age} s ago: Oarlink is stuck or stopped"; fi
    py -c "
import json
d = json.load(open('$STATUS'))
s = d.get('source') or {}
m = d.get('metrics') or {}
print(f\"source: {s.get('name')} ({'connected' if s.get('connected') else 'not connected'}); state: {m.get('state', '-')}\")
" 2>/dev/null | sed 's/^/          /'
else
    [[ $RUNNING -eq 1 ]] && bad "no status file" || info "(not running)"
fi

section "Saved sessions and uploads"
SESSIONS=$(py -c "
from pathlib import Path
from oarlink import settings
try:
    print(settings.load(Path('$CONF')).sessions.directory)
except Exception:
    print('/var/lib/oarlink/sessions')" 2>/dev/null)
SESSIONS=${SESSIONS:-/var/lib/oarlink/sessions}
if [[ -d $SESSIONS ]]; then
    n=$(find "$SESSIONS" -maxdepth 1 -regextype posix-extended -regex '.*/[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{6}(-[0-9]+)?\.json' | wc -l)
    newest=$(ls -1 "$SESSIONS" 2>/dev/null | grep -E '^[0-9]{4}-.*T[0-9]{6}(-[0-9]+)?\.json$' | tail -1)
    ok "$n session(s) in $SESSIONS${newest:+, newest ${newest%.json}}"
    failed=$(py -c "
import json, pathlib
bad = []
for p in sorted(pathlib.Path('$SESSIONS').glob('*.uploads.json'))[-30:]:
    try:
        marks = json.loads(p.read_text())
    except Exception:
        continue
    for dest, m in marks.items():
        if isinstance(m, dict) and m.get('error') and not (m.get('activity_id') or m.get('event_id')):
            bad.append(f\"{p.name[:-13]} to {dest}: {m['error'][:80]}\")
print('\n'.join(bad))" 2>/dev/null)
    if [[ -n $failed ]]; then
        warn "uploads that failed (the last 30 sessions):"
        sed 's/^/          /' <<<"$failed"
    else
        ok "no failed uploads in the last 30 sessions"
    fi
else
    info "no session folder yet ($SESSIONS)"
fi
for dest in intervals strava; do
    if [[ -f /etc/oarlink/$dest.json ]]; then ok "$dest set up"; else info "$dest not set up (python -m oarlink --setup-$dest)"; fi
done

section "Power, temperature, SD card"
if command -v vcgencmd >/dev/null; then
    throttled=$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)
    if [[ $throttled == 0x0 ]]; then
        ok "no under-voltage or throttling since boot"
    else
        warn "get_throttled=$throttled: under-voltage or throttling seen (use the official power supply)"
    fi
    temp=$(vcgencmd measure_temp 2>/dev/null | grep -oE '[0-9.]+')
    [[ -n $temp ]] && { awk "BEGIN{exit !($temp < 75)}" && ok "temperature ${temp} C" || warn "temperature ${temp} C: hot"; }
fi
free_mb=$(df -m / | awk 'NR==2 {print $4}')
if [[ ${free_mb:-0} -ge 500 ]]; then ok "${free_mb} MB free on the SD card"; else warn "only ${free_mb} MB free on the SD card"; fi
if dmesg 2>/dev/null | grep -qiE 'mmc.*(error|timeout)|I/O error'; then
    warn "SD card errors in the kernel log (dmesg): consider a new card"
else
    ok "no SD card errors in the kernel log"
fi

echo
echo "Summary: $PASS OK, $WARN warning(s), $FAIL failure(s)."
[[ $FAIL -eq 0 ]]
