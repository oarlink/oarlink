#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# An SD card image: the newest Raspberry Pi OS Lite (64-bit) with Oarlink on it, so that nobody has to
# type a command (28 Dec 2026). On a 64-bit ARM Linux, as root, from a checkout; the image, and the file
# that opens it in Raspberry Pi Imager, go to the folder named.
#
#     sudo bash .github/scripts/image.sh OUT_DIR URL_WHERE_THE_IMAGE_WILL_BE
#
# Raspberry Pi's own image is not changed otherwise. Its first start still fills the card and applies what
# Imager was told (name, user, Wi-Fi); there is no user or password in it.
set -euo pipefail
OUT=$(realpath -m "$1")
URL=$2
HERE=$(cd "$(dirname "$0")/../.." && pwd)
WORK=$(mktemp -d)
ROOT=$WORK/root
LOOP=
mkdir -p "$OUT" "$ROOT"
clean() {
    set +e
    umount -R "$ROOT" 2>/dev/null
    [ -z "$LOOP" ] || losetup -d "$LOOP"
    rm -rf "$WORK"
}
trap clean EXIT

echo "== Raspberry Pi OS Lite, as Raspberry Pi Imager offers it"
curl -fsS https://downloads.raspberrypi.com/os_list_imagingutility_v4.json -o "$WORK/list.json"
python3 - "$WORK" <<'E'
import json, sys
def entries(items):
    for item in items:
        yield from entries(item["subitems"]) if "subitems" in item else [item]
work = sys.argv[1]
found = json.load(open(f"{work}/list.json"))
base = next(e for e in entries(found["os_list"]) if e["name"] == "Raspberry Pi OS Lite (64-bit)")
if not base["url"].startswith("https://downloads.raspberrypi.com/"):
    sys.exit(f"unexpected address {base['url']}")
devices = [d for d in found["imager"]["devices"] if set(d.get("tags", [])) & set(base["devices"])]
json.dump({"base": base, "devices": devices}, open(f"{work}/base.json", "w"))
open(f"{work}/url", "w").write(base["url"])
open(f"{work}/sha", "w").write(f"{base['extract_sha256']}  {work}/oarlink.img\n")
print(base["url"])
E
curl -fsSL "$(cat "$WORK/url")" | xz -dc >"$WORK/oarlink.img"
sha256sum -c "$WORK/sha"

echo "== Room for Oarlink"
truncate -s +900M "$WORK/oarlink.img"
parted -s "$WORK/oarlink.img" resizepart 2 100%
LOOP=$(losetup -fP --show "$WORK/oarlink.img")
udevadm settle
e2fsck -fy "${LOOP}p2" >/dev/null || [ $? -eq 1 ]
resize2fs "${LOOP}p2" >/dev/null 2>&1
mount "${LOOP}p2" "$ROOT"
mount "${LOOP}p1" "$ROOT/boot/firmware"
for d in dev dev/pts proc sys; do mount --bind "/$d" "$ROOT/$d"; done
mount -t tmpfs tmpfs "$ROOT/run"
mv "$ROOT/etc/resolv.conf" "$WORK/resolv.conf"
cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"

echo "== Oarlink, with its own install.sh"
mkdir "$ROOT/opt/oarlink-source"
git -c safe.directory="$HERE" -C "$HERE" archive HEAD | tar x -C "$ROOT/opt/oarlink-source"
in_image() { chroot "$ROOT" env SYSTEMD_OFFLINE=1 LC_ALL=C.UTF-8 "$@"; }
in_image sh /opt/oarlink-source/deploy/install.sh --enable
rm -rf "$ROOT/opt/oarlink-source"

echo "== Its name: oarlink.local, unless Imager is given another"
echo oarlink >"$ROOT/etc/hostname"
sed -i '/^127\.0\.1\.1[[:space:]]/d' "$ROOT/etc/hosts"
printf '127.0.1.1\toarlink\n' >>"$ROOT/etc/hosts"

echo "== Is it all there, and does it run?"
for unit in oarlink.service oarlink-update.path oarlink-os-updates-request.path oarlink-wifi-watchdog.timer; do
    [ "$(systemctl --root="$ROOT" is-enabled "$unit")" = enabled ] || { echo "$unit is not enabled"; exit 1; }
done
[ -x "$ROOT/usr/local/sbin/oarlink-health" ]
[ "$(cat "$ROOT/etc/hostname")" = oarlink ]
grep -q '^pin_hash = ""' "$ROOT/etc/oarlink/settings.toml"
in_image runuser -u oarlink -- /opt/oarlink/venv/bin/pip check
cat >"$ROOT/tmp/try.sh" <<'E'
set -e
sed 's/^port = 80$/port = 8321/' /etc/oarlink/settings.toml >/tmp/try.toml
/opt/oarlink/venv/bin/python -m oarlink --config /tmp/try.toml --status-file /tmp/try.json >/tmp/try.log 2>&1 &
for i in $(seq 60); do
    if python3 -c 'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8321/api/health", timeout=2).read().decode())' 2>/dev/null; then
        kill $!
        exit 0
    fi
    sleep 1
done
cat /tmp/try.log
exit 1
E
chmod 0644 "$ROOT/tmp/try.sh"
in_image runuser -u oarlink -- sh /tmp/try.sh
rm -f "$ROOT"/tmp/try.*
find "$ROOT/var/lib/oarlink" -mindepth 1 ! -name workouts -delete  # what the try left

echo "== As it was, and packed"
in_image apt-get clean
rm -rf "$ROOT"/var/lib/apt/lists/* "$ROOT/root/.cache"
rm -f "$ROOT/etc/resolv.conf"
mv "$WORK/resolv.conf" "$ROOT/etc/resolv.conf"
fstrim "$ROOT" || true  # empty blocks as zeros, for the packing
umount -R "$ROOT"
losetup -d "$LOOP"
LOOP=
SIZE=$(stat -c %s "$WORK/oarlink.img")
SHA=$(sha256sum "$WORK/oarlink.img" | cut -d' ' -f1)
xz -T0 -6 -c "$WORK/oarlink.img" >"$OUT/oarlink.img.xz"
python3 - "$WORK/base.json" "$OUT" "$URL" "$SIZE" "$SHA" "$HERE" <<'E'
import json, os, sys, tomllib
base, out, url, size, sha, here = sys.argv[1:]
found = json.load(open(base))
version = tomllib.load(open(f"{here}/pyproject.toml", "rb"))["project"]["version"]
entry = {
    **found["base"],  # its devices, and how Imager sets the name, user and Wi-Fi (init_format)
    "name": f"Oarlink {version}",
    "description": f"Your rowing machine in every app; on Raspberry Pi OS Lite of {found['base']['release_date']}",
    "icon": "https://raw.githubusercontent.com/oarlink/oarlink/main/src/oarlink/web/icon-192.png",
    "website": "https://oarlink.nl",
    "url": url,
    "extract_size": int(size),
    "extract_sha256": sha,
    "image_download_size": os.path.getsize(f"{out}/oarlink.img.xz"),
}
entry.pop("image_download_sha256", None)
manifest = {"imager": {"devices": found["devices"]}, "os_list": [entry]}
with open(f"{out}/oarlink.rpi-imager-manifest", "w") as f:
    json.dump(manifest, f, indent=1)
E
ls -la "$OUT"
