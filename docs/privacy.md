# Privacy and security

[Back to the documentation](README.md)

## What leaves the Pi

Nothing, unless you link a service. Then only:

| Service | What | When |
|---|---|---|
| intervals.icu | each session as an activity or a note; it gives back your FTP, W′, heart-rate zones and training load | once you link it |
| Strava | each session as an activity | once you link it |
| Anthropic (Claude's report) | the session's totals and the coach's analysis, heart rate included, your goal, and your training load per week. No force curves, strokes or beat-to-beat intervals | once you turn it on and enter a key |
| An AI assistant you connect (MCP) | what it asks for from your saved sessions, read only; what the assistant then does with it is up to its maker | once you turn it on, make a key and add it to the assistant |
| Peloton | requests for the class list and your own history, with your own sign-in | once you set it up |
| PyPI | a check for a new version, once a day | always; installing only when you ask |

## How it is protected

- Keys and tokens are kept in `/etc/oarlink`, readable only by Oarlink's service user. The PIN is kept as a scrypt hash.
- The AI assistants' connection (MCP) answers only from the home network and only with its key, of which Oarlink keeps only the SHA-256.
- Changing settings and the session controls need the PIN. After five wrong PINs from one device, it waits a minute.
- Oarlink runs as its own user, with only the rights it needs (the Bluetooth radios and port 80) and a read-only system.
- Updates come only from PyPI, checked against the SHA-256 PyPI lists, and only when someone with the PIN asks. Oarlink can't change its own installation: a small systemd unit installs the checked file and restarts it.
- The web page is plain http on your own network. The phone-on-handle page uses https with Oarlink's own certificate, as browsers only give motion sensors to secure pages.

Found a security problem? See [SECURITY.md](../SECURITY.md).
