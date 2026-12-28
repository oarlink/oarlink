# SPDX-License-Identifier: GPL-3.0-only
"""How access is checked: PINs, the names this Pi answers to, what is open without a login, and the headers
of every answer. No state: what is done with it is in access.py."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import socket

LOGIN_S = 180 * 86400  # a login lasts this long on the device it was made on (a tablet on the rower)


LOGINS_FILE = "web-logins.json"  # hashes of the logins' tokens and when they end, beside the settings


RENEW_S = 86400  # a login in use is made to last LOGIN_S again, at most this often (a file write)


COOKIE = "oarlink_session"


_N, _R, _P = 2**14, 8, 1


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        actual = hashlib.scrypt(
            pin.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
        return hmac.compare_digest(actual, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def valid_pin(pin: str) -> bool:
    """A new PIN: 6 to 12 digits (PINs set before 13 Dec 2026 with 4 or 5 digits still work)."""
    return pin.isdigit() and 6 <= len(pin) <= 12


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def host_allowed(host: str, names: set[str]) -> bool:
    """Whether a request's Host is the Pi itself: an IP address, localhost, or one of its names.
    Any other name is a web page elsewhere that made its name point here (DNS rebinding)."""
    name = host.strip().lower()
    if name.startswith("["):  # [IPv6]:port
        name = name[1:].split("]", 1)[0]
    elif name.count(":") == 1:
        name = name.split(":", 1)[0]
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name.rstrip(".") in names


def own_names() -> set[str]:
    host = socket.gethostname().lower()
    short = host.split(".", 1)[0]
    return {"localhost", host, short, f"{short}.local", f"{host}.local"}


# Framed by its own pages only: in full screen, Live opens Settings and Devices over itself (nav.js)
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
        "media-src 'self' blob: data:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


# What answers without a login. Everything else, also a route added later, needs one.
OPEN = {
    ("GET", path)
    for path in (
        "/login", "/login.js", "/setup", "/setup.js", "/to-login.js", "/pinpad.js", "/theme.js", "/lang.js",
        "/settings.css", "/sw.js", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png",
        "/favicon.svg", "/favicon.ico", "/favicon-32.png", "/logo.svg", "/logo-mark.svg",
        "/api/login",  # whether a PIN is set, and whether this device is logged in
        "/mcp",  # its own key
        "/strava/callback",  # its own one-time state; the cookie doesn't come along from strava.com
    )
} | {
    ("POST", "/api/login"),
    ("POST", "/api/logout"),
    ("POST", "/api/setup/pin"),  # only while there is no PIN
    ("POST", "/mcp"),
}  # fmt: skip


# Answers the Pi itself only (deploy scripts): the version and whether somebody rows, nothing more.
HEALTH = "/api/health"


RESTORE = (
    "/api/sessions/restore"  # takes a zip (session_backup.py), read in pieces: no limit but the card's room
)


def from_this_pi(remote: str | None) -> bool:
    try:
        return ipaddress.ip_address(remote or "").is_loopback
    except ValueError:
        return False
