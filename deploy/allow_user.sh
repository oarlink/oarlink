#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Let one user look after Oarlink without typing sudo's password each time:
#
#     sudo sh deploy/allow_user.sh pi               # or: --undo pi
#
# Afterwards that user can, without a password:
# - stop, start and restart the service:  sudo systemctl restart oarlink
# - install a new Oarlink:  build a wheel, put it in /var/tmp/oarlink-update, sudo oarlink-update
#   (pip runs as the service user oarlink, into its venv only; the venv becomes oarlink's own);
# - try things on the Bluetooth radios: a Python with the network capabilities the service has
#   (CAP_NET_ADMIN, CAP_NET_RAW), at ~USER/oarlink-spike/bin/python3-radio, if that venv exists.
#
# What that gives away: whoever logs in as that user can restart Oarlink, install other Oarlink
# code (which runs as oarlink and so can read its settings, keys and tokens), and drive the
# radios. Not root: the sudo rule names fixed commands only. Changes to the system itself
# (packages, the service file, udev rules: deploy/install.sh) still need sudo's password.
set -eu
die() { echo "allow_user: $*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run with sudo"
UNDO=0
if [ "${1:-}" = "--undo" ]; then UNDO=1; shift; fi
USER_NAME=${1:-}
[ -n "$USER_NAME" ] && id "$USER_NAME" >/dev/null 2>&1 || die "name an existing user"
case "$USER_NAME" in *[!a-z0-9_-]*) die "unexpected user name";; esac
HERE=$(cd "$(dirname "$0")" && pwd)
RULE=/etc/sudoers.d/oarlink-$USER_NAME
RADIO=$(getent passwd "$USER_NAME" | cut -d: -f6)/oarlink-spike/bin/python3-radio

if [ "$UNDO" -eq 1 ]; then
    rm -f "$RULE" "$RADIO" /usr/local/sbin/oarlink-update
    echo "allow_user: $USER_NAME needs sudo's password again for Oarlink"
    exit 0
fi

[ -d /opt/oarlink/venv ] || die "install Oarlink first (sudo sh deploy/install.sh)"
chown -R oarlink:oarlink /opt/oarlink/venv
install -m 0755 -o root -g root "$HERE/oarlink-update" /usr/local/sbin/oarlink-update
install -d -m 0775 -o "$USER_NAME" -g oarlink /var/tmp/oarlink-update

TMP=$(mktemp)
cat > "$TMP" <<EOF
# Oarlink: $USER_NAME looks after the service (deploy/allow_user.sh; --undo removes this)
$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl stop oarlink, /usr/bin/systemctl start oarlink, /usr/bin/systemctl restart oarlink, /usr/local/sbin/oarlink-update
EOF
visudo -cf "$TMP" >/dev/null || { rm -f "$TMP"; die "the sudo rule did not check out; nothing changed"; }
install -m 0440 -o root -g root "$TMP" "$RULE"
rm -f "$TMP"

if [ -d "$(dirname "$RADIO")" ]; then
    PY=$(readlink -f "$(dirname "$RADIO")/python3")
    cp "$PY" "$RADIO"
    chown "$USER_NAME:$USER_NAME" "$RADIO"
    chmod 0700 "$RADIO"  # it has the radio capabilities: that user only, not everyone on the Pi
    setcap cap_net_admin,cap_net_raw+eip "$RADIO"
    echo "allow_user: radio tests with $RADIO"
fi
echo "allow_user: $USER_NAME can now restart Oarlink, install it (sudo oarlink-update) and use the radios"
