#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Back up what lives only on the Pi into one dated file, for copying to a computer:
#
#   sudo bash deploy/backup.sh        # -> ~/oarlink-backups/oarlink-backup-YYYY-MM-DD-HHMM.tar.gz
#
# In it: the saved sessions and what was uploaded where (/var/lib/oarlink/sessions), the
# workout files (/var/lib/oarlink/workouts), the settings (/etc/oarlink/settings.toml, with the
# web page PIN's hash left out), the Pi's own changes Oarlink relies on (boot config, the
# service, udev and polkit rules) and a MANIFEST.txt saying what was installed and what is in it.
#
# Never in it: the intervals.icu key, Strava tokens and MQTT password (/etc/oarlink/*.json),
# saved Wi-Fi passwords, SSH keys. Needs sudo, as the sessions are readable by Oarlink only;
# the file is then given to you. The last 5 are kept.
#
# Restore the sessions: unpack, then
#   sudo cp -a oarlink-backup-*/data/oarlink/sessions/. /var/lib/oarlink/sessions/
#   sudo chown -R oarlink:oarlink /var/lib/oarlink/sessions
#
# After SmartRowBridge's tools/backup_pi.sh (GPL-3.0).
set -euo pipefail

ROOT="${OARLINK_BACKUP_ROOT:-}"   # tests only: read everything under this folder instead of /
OWNER="${SUDO_USER:-$(id -un)}"
HOME_DIR=$(getent passwd "$OWNER" 2>/dev/null | cut -d: -f6 || true)
HOME_DIR=${HOME_DIR:-$HOME}
OUT_DIR="${OARLINK_BACKUP_DIR:-$HOME_DIR/oarlink-backups}"
KEEP=5
for arg in "$@"; do
    case "$arg" in
        -h|--help) sed -n '3,20p' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg (try --help)" >&2; exit 2 ;;
    esac
done
if [[ -z $ROOT && $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo bash $0" >&2
    exit 1
fi

stamp=$(date +%Y-%m-%d-%H%M)
name="oarlink-backup-$stamp"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
dest="$work/$name"
mkdir -p "$dest"
missing=()

# The venv is the service user's own: root runs nothing from it (install.sh)
as_oarlink() { if [[ $EUID -eq 0 && -z $ROOT ]]; then runuser -u oarlink -- "$@"; else "$@"; fi; }

# copy SRC DEST_SUBDIR: a file or folder, if it is there; noted otherwise.
copy() {
    local src="$ROOT$1" sub="$dest/$2"
    if [[ -e "$src" ]]; then
        mkdir -p "$sub"
        if ! cp -a "$src" "$sub/" 2>"$work/err"; then
            echo "  partly copied $1 ($(head -1 "$work/err"))" >&2
            missing+=("$1 (partly)")
        fi
    else
        missing+=("$1 (not on this Pi)")
    fi
}

echo "Backing up Oarlink into $name ..."
mkdir -p "$dest/data/oarlink"
copy /var/lib/oarlink/sessions data/oarlink
copy /var/lib/oarlink/workouts data/oarlink
if [[ -f $ROOT/etc/oarlink/settings.toml ]]; then
    mkdir -p "$dest/etc/oarlink"
    # The PIN's hash stays behind: a short PIN is found from its hash in no time.
    sed -E 's/^(pin_hash *= *).*/\1""/' "$ROOT/etc/oarlink/settings.toml" > "$dest/etc/oarlink/settings.toml"
else
    missing+=("/etc/oarlink/settings.toml (not on this Pi)")
fi
for f in /boot/firmware/config.txt /boot/firmware/cmdline.txt; do copy "$f" boot; done
copy /etc/systemd/system/oarlink.service etc/systemd/system
copy /etc/udev/rules.d/70-oarlink.rules etc/udev/rules.d
copy /etc/polkit-1/rules.d/50-oarlink.rules etc/polkit-1/rules.d

# Belt and braces: nothing secret may be in the file, whatever was copied above.
find "$dest" \( -name 'intervals.json' -o -name 'strava.json' -o -name 'mqtt.json' -o -path '*/system-connections*' \
     -o -name 'id_*' -o -name '*.nmconnection' \) -prune -exec rm -rf {} +

sessions=$(find "$dest/data/oarlink" -maxdepth 2 -regextype posix-extended \
    -regex '.*/[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{6}(-[0-9]+)?\.json' 2>/dev/null | wc -l)
{
    echo "Oarlink backup $stamp from $(hostname)"
    echo
    if [[ -x $ROOT/opt/oarlink/venv/bin/python ]]; then
        echo "Installed: $(as_oarlink "$ROOT/opt/oarlink/venv/bin/python" -I -c 'from importlib.metadata import version; print("oarlink", version("oarlink"))' 2>/dev/null || echo unknown)"
    fi
    for repo in "$HOME_DIR/oarlink"; do
        if git -C "$repo" rev-parse --git-dir >/dev/null 2>&1; then
            echo "Checkout $repo: $(git -C "$repo" log --oneline -1)"
        fi
    done
    echo "Sessions: $sessions"
    echo "Left out on purpose: /etc/oarlink/*.json (intervals.icu key, Strava tokens, MQTT password),"
    echo "the web page PIN's hash, saved Wi-Fi passwords, SSH keys."
    if (( ${#missing[@]} )); then
        echo "Not copied:"
        printf '  %s\n' "${missing[@]}"
    fi
    echo
    echo "Files:"
    (cd "$dest" && find . -type f | sort)
} > "$dest/MANIFEST.txt"

mkdir -p "$OUT_DIR"
tar -czf "$OUT_DIR/$name.tar.gz" -C "$work" "$name"
ls -1t "$OUT_DIR"/oarlink-backup-*.tar.gz | tail -n +$((KEEP + 1)) | xargs -r rm --
if [[ $EUID -eq 0 && -n ${SUDO_USER:-} ]]; then
    chown "$SUDO_USER:" "$OUT_DIR" "$OUT_DIR/$name.tar.gz"
    chmod 600 "$OUT_DIR/$name.tar.gz"
fi
size=$(du -h "$OUT_DIR/$name.tar.gz" | cut -f1)
echo "Done: $OUT_DIR/$name.tar.gz ($size; $sessions sessions). The last $KEEP backups are kept there."
(( ${#missing[@]} )) && printf 'Not copied: %s\n' "${missing[@]}"
echo "To copy it to a computer:"
echo "  scp $OWNER@$(hostname -I 2>/dev/null | awk '{print $1}'):$OUT_DIR/$name.tar.gz ."
