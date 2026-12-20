#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Wi-Fi watchdog (oarlink-wifi-watchdog.timer, once a minute, as root). After SmartRowBridge's
# tools/wifi_watchdog.sh (GPL-3.0).
#
# Why: a Pi on Wi-Fi can drop off the network while it still thinks it is connected. On the author's
# Pi this happened three times (3, 9 and 17 Nov 2026): no disconnect in the log, nothing reached
# the Pi until it was restarted. Wi-Fi power saving was already off. The mesh seemed to stop
# serving the Pi without telling it, so the Pi never reconnected by itself.
#
# What: ping the router. After FAILS_BEFORE_RECONNECT failed minutes in a row, reconnect Wi-Fi (and
# say so in the log); if that doesn't bring the router back, try again at the next failures.
# Nothing happens while the router answers, or when the Pi isn't on Wi-Fi (no default route
# through wlan0).
set -u
IFACE=${OARLINK_WIFI_IFACE:-wlan0}
STATE=${OARLINK_WIFI_STATE:-/run/oarlink-wifi-watchdog/fails}
FAILS_BEFORE_RECONNECT=${OARLINK_WIFI_FAILS:-2}

gw=$(ip -4 route show default dev "$IFACE" 2>/dev/null | awk '{print $3; exit}')
if [[ -z "$gw" ]]; then
    exit 0  # not on Wi-Fi (or no address yet): NetworkManager is already working on it
fi
mkdir -p "$(dirname "$STATE")"
if ping -c 3 -W 2 -I "$IFACE" "$gw" >/dev/null 2>&1; then
    if [[ -s "$STATE" ]]; then
        echo "Wi-Fi watchdog: router $gw answers again"
    fi
    : > "$STATE"
    exit 0
fi
fails=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 ))
echo "$fails" > "$STATE"
echo "Wi-Fi watchdog: router $gw not answering ($fails minute(s) in a row)"
if (( fails % FAILS_BEFORE_RECONNECT == 0 )); then
    echo "Wi-Fi watchdog: reconnecting $IFACE"
    nmcli device disconnect "$IFACE" >/dev/null 2>&1
    sleep "${OARLINK_WIFI_PAUSE_S:-3}"
    nmcli device connect "$IFACE" || echo "Wi-Fi watchdog: reconnect failed; will try again"
fi
