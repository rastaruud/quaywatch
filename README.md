# Quaywatch

A self-hosted monitor for Docker containers, hosts and services, inspired by PRTG: it tells you **what needs attention first**, updates live, and works well on a phone.
One container, SQLite inside, no external database.

<p align="center">
  <img src="docs/screenshots/overview-dark.png" alt="Overview (dark)" width="49%">
  <img src="docs/screenshots/overview-light.png" alt="Overview (light)" width="49%">
</p>
<p align="center">
  <img src="docs/screenshots/sensor-light.png" alt="Sensor with history graph" width="49%">
  <img src="docs/screenshots/phone-overview.png" alt="Phone layout" width="22%">
</p>

## Features

**Monitoring**
- **Auto-discovery** of Docker containers with Status, CPU, memory, network and *Image update* sensors; Compose stacks are grouped. Container start, stop and die events are picked up quickly through the Docker event stream.
- **Sensors you add yourself**: Ping, web page (status code, keyword, TLS), TCP port, SSL certificate expiry and **Heartbeat** (a cron job calls a URL; you are alerted when it stops).
- **States** Up / Warning / Down / Paused / Unknown, restart-loop detection, uptime in percent, history from 1 hour to 365 days.
- **Agents** for Synology, Linux and Windows: uptime, CPU, memory, every volume, users, network, RAID, SMART, temperatures, UPS, failed services. Agents push out to Quaywatch, so the machine needs no open port.
- **Several Docker hosts** (TCP+TLS or SSH) in one instance, with disk usage and prune.

**Operations**
- **Overview** that leads with what is wrong: the most urgent problem on top with Acknowledge, Restart or Update right there, state chips (Down, Warning, Up, Paused, Updates) that open a list, stacks and recent changes.
- **Device and sensor pages**: start, stop, restart, **update with rollback** (also scheduled), run a command in a container (admins, off by default), logs, mute, add and edit devices and sensors, history graph with time ranges.
- **Logs** page with live update and search across all containers. **Events** page with an audit trail. **Manage** page with tables and bulk actions. **Wall** page for a screen on the wall.
- Auto-restart, maintenance windows, mute, acknowledge, dependencies (a device can depend on several others; its alerts are muted while any of them is down), tags, public status page.

**Users, security, integration**
- Users and roles (viewer, operator, admin), **passkeys**, **2FA** (TOTP with recovery codes, can be made mandatory), **single sign-on** (OIDC / OAuth2: Keycloak, Authentik, Authelia, Entra, Google, GitHub), sessions, IP allow-list, API keys.
- **Notifications**: e-mail with alert rules and a weekly digest, webhook, Discord, Telegram, ntfy, Gotify, Pushover; inbound webhook triggers.
- **TLS 1.3**, ready-made nginx, Nginx Proxy Manager and Traefik configs in `deploy/`, optional mutual TLS for agents.
- Public status page (`/status`), configuration export and import, database backup, Prometheus `/metrics`.
- Light and dark theme (follows your system), installable on a phone, phone layout.

## Quick start

The image is built for **amd64** and **arm64** and published at `ghcr.io/rastaruud/quaywatch` (`latest`, version tags such as `1.2.3` and `sha-<commit>`).

```bash
mkdir quaywatch && cd quaywatch
curl -O https://raw.githubusercontent.com/rastaruud/quaywatch/main/docker-compose.yml
# edit USER, PASS and TZ in docker-compose.yml, then:
docker compose up -d
# open http://<host>:8080
```

If port 8080 is already in use, change the left number in `ports:` (for example `"8077:8080"`).

### Portainer
1. **Stacks › Add stack**, name it `quaywatch`, build method **Web editor**.
2. Paste the contents of [`docker-compose.yml`](docker-compose.yml). Change `USER`, `PASS` and `TZ` (or add them under **Environment variables**).
3. **Deploy the stack.** Portainer pulls the image from GitHub, no build needed on your server.
4. **Update later:** open the stack, click **Pull and redeploy** (or switch on *Re-pull image*), then **Update the stack**.

The package must be public for Portainer to pull it without a login: on GitHub open your profile › **Packages › quaywatch › Package settings › Change visibility › Public** (once, after the first build).

Your data lives in the `quaywatch-data` volume, so it survives updates.

### First steps
1. Sign in with the `USER` and `PASS` from the compose file. Then, under **Settings › Users**, create your own admin account, set up 2FA or a passkey under **My account**, and remove `USER` and `PASS` from the compose file.
2. Your containers appear on their own.
3. Add something outside Docker: **Manage › Add device**, then **＋ Sensor** on its page (for example a Ping for your router, a web page check for a service as users reach it, an SSL certificate check, or a Heartbeat for a backup job).
4. Install the agent on a NAS or server: **Agents** page (see below).
5. Set up notifications under **Settings › Notifications** and **Settings › Mail**.

## Versions and updates
The version is the number in the `VERSION` file (a trailing letter, as in `1.9.24b`, marks a second issue of the same number). Raise it with every release you publish (for example `1.2.3`); the footer, the Settings › General page and `/metrics` show it, and Quaywatch compares it with the `VERSION` file on GitHub (`main`) and shows "Newer version detected - consider updating" when GitHub is ahead. To publish a release: raise the number in `VERSION` (optionally add a section `## 1.2.3` to `CHANGELOG.md`) and push `main`. GitHub Actions creates the release `v1.2.3` on the Releases page (text from `CHANGELOG.md`, otherwise the list of commits since the last release) and the image gets the pinned tag `:1.2.3` besides `:latest`.

## Publishing your own image
The repository contains a GitHub Actions workflow (`.github/workflows/docker.yml`). Every push to `main` builds the image and publishes it to GitHub Container Registry; a tag such as `v1.2.3` also publishes `1.2.3`, `1.2` and `latest`. Nothing to configure beyond the repository itself.

## Setup details
### Live updates
The page opens a WebSocket (`/ws`) and reloads the overview when the server says something changed (state changes within about a second, plain value updates every 5 s).
Behind a reverse proxy the proxy must forward WebSocket upgrades (nginx: see `deploy/nginx`, Nginx Proxy Manager: switch **Websockets Support** on, Traefik: automatic).
If it cannot connect, the page reloads every 10 s and shows a "data may be out of date" strip when nothing arrives for about 30 s.

### Name and look
Name, tagline, accent colour and the retention times can also be changed in **Settings › General** (stored in the database; an empty field falls back to the compose value).

All in `docker-compose.yml`, applied with `docker compose up -d` (no rebuild):

| Setting | Effect |
|---|---|
| `NAME` | Header, login page, browser tab, PWA name, e-mail subjects, notifications (max. 30 characters) |
| `TAGLINE` | Line under the name on the login page |
| `ACCENT` | Accent colour, 6-digit hex such as `#2A9DB0` |
| `LOGO_URL` | Logo in header and login page (`/path` or `https://…`) |

Own icons: mount a folder (`- ./branding:/branding:ro`) with any of `logo.svg`, `favicon.svg`, `favicon-32.png`, `apple-touch-icon.png`, `icon-192.png`, `icon-512.png`; they replace the built-in ones.
Settings are written without a prefix in docker-compose.yml (`NAME`, `USER`, `PASS`, `EXCLUDE` ...). The older `DOCKMON_*` spelling still works. `PORT` and `HOST` are the exception: they stay `DOCKMON_PORT` and `DOCKMON_HOST`.

### Password hash instead of a plain password
```bash
docker run --rm -it ghcr.io/rastaruud/quaywatch python -m app.passhash          # asks for the password, prints the hash
# docker-compose.yml:   PASS_HASH: 'pbkdf2_sha256$240000$...'     (single quotes, remove PASS)
```

### Prometheus / Grafana
Settings › API keys › Create key, then in `prometheus.yml`:
```yaml
scrape_configs:
  - job_name: quaywatch
    metrics_path: /metrics
    authorization: { credentials: dmk_xxxxxxxx }
    static_configs: [{ targets: ['quaywatch.example:8080'] }]
```
Metrics: `quaywatch_sensor_status{device,sensor,type}` (0 up, 1 warning, 2 down, 3 paused, 4 unknown), `quaywatch_sensor_value{…}`, `quaywatch_sensors{status}`, `quaywatch_host_*`.

## Agents (Synology NAS, Linux, Windows)
See `agent/README.md`. **Agents** page → *Download* gives a ready-to-run `install-agent.sh` (Linux/Synology, root) or `install-agent.ps1`
(Windows service, Administrator, PowerShell 5.1 and 7) with the address, port and token built in.

## Configuration (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `NAME` | `Quaywatch` | Display name (header, login page, e-mails, wall screen) |
| `USER` / `PASS` | empty | Login for the UI. Set these. Scripts may still send HTTP Basic credentials to `/api`. |
| `PASS_HASH` | empty | PBKDF2 hash (see above); used instead of `PASS` |
| `SESSION_HOURS` | `12` | Login lifetime; "Keep me signed in" lasts 30 days |
| `TZ` | UTC | Time zone for weekly maintenance windows |
| `DB` | `/data/quaywatch.db` | SQLite path |
| `RETENTION_DAYS` | `30` | History retention (also the longest uptime % period) |
| `AUTODISCOVER` | `1` | Scan Docker every 30 s for new containers |
| `IMAGE_CHECK` | `1` | Create "Image update" sensors automatically |
| `IMAGE_CHECK_SKIP` | – | Containers without image check (self-built), comma separated, `*` wildcard. Images built on the host are skipped anyway; label `quaywatch.image-check: "false"` or Settings › General work too |
| `EXCLUDE` | empty | Comma-separated container names to ignore |
| `FAIL_RETRIES` | `2` | Consecutive failed checks before Down |
| `READONLY` | `0` | `1` = hide/disable container start, stop, restart (and auto-restart) |
| `HISTORY_DAYS` | `365` | Hourly roll-up retention (long-range graphs) |
| `EXEC` | `0` | `1` = allow the container shell (admins only) |
| `TRUSTED_PROXIES` | private ranges | Proxies whose `X-Forwarded-For` / `X-SSL-Client-Verify` are believed |
| `AGENT_MTLS` | `0` | `1` = agent reports need a verified client certificate (from the proxy) |
| `UPDATE_CHECK` | `1` | `0` = never look on GitHub for a newer Quaywatch version (one small request every 6 hours, nothing about you is sent) |
| `UPDATE_REPO` | `rastaruud/quaywatch` | GitHub repository whose `VERSION` file is compared with the running version |
| `MAIL_MAX_PER_HOUR` | `120` | Rate limit for alert e-mails |
| `HOST` / `PORT` | `0.0.0.0` / `8080` | Listen address for `python -m app.serve` |
| `TLS_CERT` / `TLS_KEY` | empty | Serve HTTPS directly (`python -m app.serve`), TLS 1.3 by default |
| `TLS_MIN` / `TLS_CLIENT_CA` | `1.3` / empty | Minimum TLS version; CA for mandatory client certificates |
| `DOCKER_HOST` | unix socket | Use e.g. `tcp://host:2375` to monitor a remote engine |

## More sensors
- **SSL certificate** (days left) and **Domain expiry** (days until the registration runs out, read from the registry via RDAP; works for most domain endings, `.com`, `.net`, `.nl` ... - others say "unknown"). Defaults: yellow at 30 days, red at 7.
- **Disk full forecast:** add it to a device that has an agent disk sensor and type that sensor's name (for example `Volume 1`). It fits a straight line through the last days of readings and shows "would be full in about 12 days"; yellow at 14 days, red at 3. It needs about half a day of data first.
- **Heartbeat for backups:** add a Heartbeat sensor and pick a preset (daily / weekly / hourly). On the sensor page "Show examples" gives ready commands for restic, borg and rsync that report success and failure.


**Log pattern** (per container): counts log lines that contain a text or match a regular expression in the last N minutes, so "database is locked" or "ERROR" can turn a sensor yellow or red. The sensor stays red until the lines are older than the look-back time. **DNS** resolves a name (with a DNS server of your choice, e.g. Pi-hole, or the system resolver) and can require a specific answer. **Internet quality** measures latency, jitter and packet loss with short TCP connections to a public target (default 1.1.1.1:443; this sends a few tiny connections to that address every few minutes, change the target if you prefer another).

## Personal settings
Everybody can choose what the overview shows (**Customize**), save filters on Manage as **views**, and pick the theme (light / dark / automatic) under **My account**; administrators also find the theme in Settings › General › Appearance. Overview panels and views are stored with the account (in open mode without accounts: in the browser); the theme is kept in the browser.

## Stacks and the busiest containers
On **Manage**, select a stack to get *Start all*, *Stop all*, *Restart all* and (admins) *Update all*. Quaywatch uses the "depends on" setting of each device: parents are started and updated first and stopped last, so a VPN container comes up before the apps behind it. The overview panel **Busiest containers** ranks containers by CPU, memory or network (needs the matching sensors) with the 7-day average, or by image age (local host and added Docker hosts).

## Notes, snooze and the command palette
Press **Ctrl+K** (⌘K on a Mac) anywhere to jump to a page, device, sensor or stack. When a problem is shown, **Acknowledge…** takes a note and an optional snooze; a snoozed sensor sends no notifications until the time is over. The update dialog of a container links to the release notes of its image. Recovery codes for two-factor sign-in are 20 characters long (older, shorter codes keep working until they are used).

## Map, certificates and the monthly report
The **Map** page draws the "depends on" links between devices. **Settings > General > Certificate discovery** adds SSL certificate sensors for every https address that has none. **Settings > E-mail > Monthly availability report** mails last month's availability (PDF and/or CSV) on the 1st; it uses the summary-mail recipients unless you enter others, and a month can also be downloaded or mailed at any time. Availability counts warnings as available, like the uptime figures elsewhere. The numbers per month are stored when old readings are purged, so the report stays exact after the raw readings are gone (months from before this version are estimated and marked "~").

## Several dependencies, YAML, Uptime Kuma and phone notifications
- **Depends on:** edit a device and use *Add another dependency*. A device is treated as affected when **any** of its parents is down (the nearest one is named in the muted alert); the Map and the order of whole-stack actions follow all links. A device cannot depend on itself or on something that depends on it.
- **Settings as YAML:** *Settings › Backup › Export as YAML* is the same data as the JSON export, in a fixed order, without export time and version, so it can live in Git and `git diff` only shows real changes. Secrets are masked; a masked value keeps the stored secret when the file is applied. Applying (same box, *Import a configuration*) adds and updates but never deletes, and always shows a preview first. Quaywatch does not write to Git by itself: download the file after a change and commit it, or keep it next to your compose files. Aliases (`&x` / `*x`) are rejected on purpose.
- **From Uptime Kuma:** in Uptime Kuma 1.x use *Settings › Backup › Export* and choose the file in the same box. HTTP, keyword, ping, port, DNS and push monitors become one device with one sensor each, groups become tags, and Telegram, Discord, ntfy (token), Gotify, Pushover and webhook notifications are copied. Not carried over: Docker monitors (Quaywatch finds containers itself), "upside down" and "invert keyword", JSON query, database and game monitors, SMTP settings, per-monitor notification choices (every channel gets every alert), accepted status code ranges other than one exact code. A push monitor needs its new heartbeat address. Uptime Kuma 2 removed the export file, so it cannot be imported.
- **Phone notifications:** *Settings › Notifications › Phone notifications*. Open Quaywatch through its **https://** address on the phone (Traefik, Nginx Proxy Manager ...), press *Turn on for this device* and allow notifications. On an iPhone/iPad add the page to the home screen first (iOS 16.4 or newer) and open it from there. Alerts then arrive like any app notification, and tapping one opens the sensor. The message is encrypted for that device; only the browser's push service (Google, Apple, Mozilla or Microsoft) transports it. The VAPID key is made on first use and kept in the database; it is not part of a configuration export. If your phone stops receiving, press *Test*; a device the push service reports as gone is removed automatically. The contact address sent with the signature is the public address from Settings › E-mail if it starts with https://, else the mail sender address.

## Runbooks, maintenance labels, flapping and a lost password
- **What to do:** edit a sensor and fill in *What to do when this goes wrong* (600 characters). The text appears in the red banner and on the attention cards, on the sensor page and in notifications for problems; in mail templates use `{runbook}`.
- **Maintenance from compose:** add a label to the container, for example
  ```yaml
  labels:
    quaywatch.maintenance: "sun 03:00-04:00; mon,thu 22:30-23:15"
  ```
  Days: `mon tue wed thu fri sat sun` (comma separated), `daily`, `weekdays`, `weekend`. Times are 24 hour, local time of the server; `23:30-00:30` belongs to the day it starts on. At most 7 windows. If you delete such a window in the settings it is created again from the label; remove the label instead.
- **Buttons in alerts:** Settings › Alerts › Notifications › edit a channel › *Add buttons to problem alerts*. Links work once, expire after 6 hours and need the public address (Settings › E-mail). Opening a link shows a page; only its button acts.
- **Scheduled actions:** Settings › System › Scheduled actions, for example restart `gluetun` every day at 04:00 (server time).
- **Second place:** install Quaywatch on a second machine elsewhere, switch on Settings › Alerts › Second place › *Be a second place*, enter its address and key on the main one, then tick *Ask a second place before reporting down* on the sensors that should use it.
- **Timeline and container events:** every device page has a Timeline (sensor changes plus Docker's events). Add the sensor type *Container event* to alert on OOM kills, restart loops or an unexpected image change; *Volume size* tracks the size of a Docker volume. Events are kept for 30 days.
- **Resizable panels:** on the overview, drag the bar between the two top panels or the grip under a panel; arrow keys work too, Escape resets. Remembered in this browser.
- **Flapping per sensor:** *Edit sensor › Flapping detection*. The time window stays in Settings › General.
- **Lost password, lost authenticator, broken passkey:** run these inside the container (no one has to be signed in):
  ```
  docker exec -it quaywatch python -m app.resetpass                 # list the accounts
  docker exec -it quaywatch python -m app.resetpass anna            # asks what to do for anna
  docker exec -it quaywatch python -m app.resetpass anna --password --mfa
  ```
  It signs everybody out and logs the reset in the audit log. For the account from `USER`/`PASS` in the stack settings, the password is changed there (`python -m app.passhash` makes a `PASS_HASH`); `--mfa` works for it as well.

## Updates and the status page
- **Automatic updates:** per container, either a time (`03:30`, every day) or the word `window`: updated only inside the **update window** (Settings › General: days and hours, may run over midnight) and only when a newer image is waiting. After each update the new container must stay up (and healthy, if it has a health check); otherwise the old one is put back and you are told.
- **Public status page** (`/status`): mark devices with "Show on the public status page". It can be open to everybody who reaches the address, or restricted to the **secret link** (`/status?key=...`) that Settings › Integrations › Status page shows; "New link" makes the old one stop working.

## Backup and records
- **Settings › Backup & import** exports devices, sensors, notification channels (without secrets), mail rules, maintenance windows, Docker hosts and settings as one file, and imports it again on another installation. User accounts, passwords, API keys, tokens and certificates are deliberately not in the file; heartbeat URLs change on a new installation because they are derived from that installation's secret.
- **Audit log download:** Events › Audit log has CSV (Excel) and JSON buttons for the last 90 days (also for a single search).
- **Weekly image update list:** Settings › Mail › Weekly image update list.

## Fewer alerts
- **Flapping:** a sensor that changes state 6 times within 30 minutes sends one "is flapping" message instead of one per change; the changes are still logged in Events (marked) and a "stable again" message follows after 15 quiet minutes.
- **Grouping:** 4 or more alerts within 15 seconds (a host or network outage) arrive as one summary message and one mail per recipient list.
- Devices with a parent (host, router) already hold back alerts while the parent is down.
- Both limits are set in **Settings › General › Fewer alerts** (0 switches a feature off). Restart loops of containers are reported by the container's own status sensor.

## Compare, dashboards and drift check
- **Compare:** on a sensor page choose "Compare with" (period before, a day, week or 30 days earlier). The earlier period is drawn dashed behind the current one, with a small table of average, peak and approximate availability.
- **Home Assistant / Homepage:** create an API key with access "only /api/status" (Settings > Integrations > API keys). `GET /api/status` returns `status` (`ok`, `warning`, `down`), `text`, counts and a `problems` list. Narrow it with `?group=media` or `?device=nas`. Home Assistant: a `rest` sensor with `Authorization: Bearer <key>` and `value_template: "{{ value_json.status }}"`; Homepage: a `customapi` widget. The key dialog shows both ready to copy. Such a key is refused everywhere else.
- **Drift check:** Settings > Backup compares an uploaded YAML/JSON export with the running configuration, so you see changes made in the UI since your last Git commit. Set `CONFIG_FILE: /config/quaywatch.yaml` and mount the folder to compare with one click.

## Self-check, backup age, quiet hours and channels per sensor
- **Self-check** (Settings > System): one page that shows whether the monitor itself works. Look at it after an upgrade, or when messages stop coming.
- **Backup age:** add a sensor of type "Backup age" and give it a folder that is mounted into the Quaywatch container, for example `- /volume1/backups:/backups:ro` and path `/backups`. The sensor shows the age in hours of the newest file; with the pattern `*.tar.gz` other files are ignored.
- **Quiet hours** (Settings > Alerts): set the window in the server's time zone (set `TZ`, see the self-check). Inside it only outages are sent.
- **Channels per sensor:** Edit sensor > "Send alerts to". E-mail alert rules (Settings > Alerts > E-mail) are separate and keep working as configured.

## Incident notes, availability targets and automatic export
- **Notes:** on a sensor page, "Incident notes". Write "VPN died, restarting gluetun fixed it" once; the next alert of that sensor repeats it.
- **SLA target:** edit an availability sensor and enter a target such as `99.5`. The sensor page shows the budget of downtime for the month and how much is left. The downtime numbers are estimates based on the checks that failed.
- **Automatic export:** in the stack add `EXPORT_DIR: /export` and a volume such as `- /volume1/docker/quaywatch-config:/export`. Switch it on under Settings > Backup & import. In that folder run `git init` once and commit now and then; `git diff quaywatch.yaml` shows what changed in the UI.

## Roles
| Role | May |
|---|---|
| viewer | look at everything except logs; no actions |
| operator | + logs, Manage page, start/stop/restart, pause/resume/check, acknowledge, mute, discover |
| admin | + create/edit/delete, Agents, Settings (users, mail, security, SSO, keys, hooks, backup), hosts, exec |

The first admin comes from `USER` / `PASS`; more users: Settings › Users.

## Passkeys
Account page → *Passkeys* → *Add a passkey* (asks for your password once). Then the login page offers **Sign in with a passkey** - no user name, no password, no code.
* Needs **HTTPS** (your Traefik address) or `localhost`; a passkey only works on the exact host name it was created on. Behind a proxy set the public URL (Settings › SSO) if Quaywatch does not see the right host name.
* Supports ES256 and RS256 keys (Touch ID, Windows Hello, Android, iCloud Keychain, 1Password/Bitwarden, YubiKey ...). Attestation is not requested.
* A passkey is always unlocked with fingerprint/face/PIN, so signing in with one skips the one-time code and satisfies "require MFA".
* Admins can remove a user's passkeys (Settings › Users › ⋯). Needs the `cryptography` package (in `requirements.txt`).

## TLS / SSO / proxies
`docs/tls.md` (HTTPS with TLS 1.3, SSH inside TLS 1.3, remote hosts) and `deploy/` (nginx, Nginx Proxy Manager, Traefik).
`sh tools/make-certs.sh --help` creates a private CA, server and client certificates.

## Good to know
- **Auto-restart and `docker stop`:** a stop done through Quaywatch is respected. A stop from the command line (exit code 137/143) looks like a crash and *will* be restarted after the delay – mute the device or use a maintenance window first. A clean exit (code 0) is never restarted.
- **Alerts during maintenance** are suppressed; a problem that starts *and stays* during a window is not announced afterwards (the event log shows it, marked `[maintenance]`).
- **Updates:** the old container is renamed `<name>-qw-old` only while the update runs (so it can be put back if the new one fails), is hidden from the device list, and is deleted once the new one is up and healthy. After a crash/restart of Quaywatch an automatic sweep (every 2 min) deletes a leftover or, if the new container is missing, gives the old one its name back. Volumes are never deleted; the old *image* stays until you prune it (Manage › Hosts › disk usage).
- **Image update** needs the Docker host to reach the registry. Locally built images and images pinned by digest show “n/a”. Docker Hub rate limits can show “could not check the registry” temporarily.
- **Uptime %** is the share of checks that were not *down*; it covers only the history that exists.

## Security notes
- Access to `/var/run/docker.sock` is effectively root on the host, even when mounted `:ro`.
  Consider a socket proxy (e.g. `tecnativa/docker-socket-proxy` with `CONTAINERS=1`, `IMAGES=1`; for start/stop/restart also `POST=1`, `ALLOW_START=1`, `ALLOW_STOP=1`, `ALLOW_RESTART=1`) in front of it.
- Login: 5 wrong attempts from one address lock it for 60 s; sessions are stored hashed in the database; cross-site write requests are rejected. Put it behind HTTPS (e.g. Traefik) so the password is not sent in clear text.
- API keys are read-only and stored hashed (optional expiry / IP allow-list); agent tokens only allow sending reports.
- Anyone who can open the UI can stop containers: keep `USER` + password set (or `READONLY=1`).
- Generic installer files under `/agent/` are public (no secrets); the downloads with your token baked in need an admin login.
- HTTP/ping/port/SSL sensors make requests to whatever you configure; keep the UI behind auth and ideally behind HTTPS.

## Not (yet) like PRTG
Maps, scheduled PDF reports and SNMP/WMI sensors are not implemented.

## Development
Backend: `pip install -r requirements.txt && DB=./data/quaywatch.db uvicorn app.main:app --reload --port 8080` (API docs at `/docs`).
Web interface: `cd web && npm install && npm run dev` (proxies to the backend on :8080), `npm run typecheck`, `npm run build`.
Tests: `pip install -r requirements.txt pytest httpx && pytest` (the sign-in, 2FA and role tests run through the real API; GitHub runs them on every push).
Build the image yourself: `docker build -t quaywatch .`
