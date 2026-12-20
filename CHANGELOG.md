# Changelog

Newest first. The release notes on GitHub are taken from the section with the same version number.

## 1.9.30
- **Incident notes:** on a sensor page you can write what happened and what fixed it. The newest note is added to the next alert of that sensor ("Last time, 2026-12-01: ...", also as `{last_note}` / `{last_note_line}` in e-mail rules). Operators and administrators can write, everybody can read. API: `GET/POST /api/sensors/{id}/notes`, `DELETE /api/notes/{id}`.
- **Availability targets (SLA):** for availability sensors (container status, agent, ping, web, port) the sensor form has "Availability target this month in %", for example 99.5. The sensor page then shows the month so far, the allowed downtime, how much of it is used (an estimate from the share of failed checks) and what is left, and whether the target is on track, at risk or missed. API: `GET /api/sla`.
- **Automatic YAML export:** with `EXPORT_DIR` set to a mounted folder and the switch on (Settings > Backup & import), `quaywatch.yaml` is written whenever the configuration changed (checked every 10 minutes), plus one dated copy per day (the last 14 are kept). Turn the folder into a Git repository for a history of every change. "Write now" does it at once. API: `GET/PUT /api/auto-export`, `POST /api/auto-export/run` (admin).

## 1.9.29
- **Self-check:** Settings > System > Self-check shows whether Quaywatch itself is healthy: database, free space and write access of the data folder, overdue sensors (checks not running), Docker engine and remote hosts, notification channels, public address, time zone, sign-in. API: `GET /api/selfcheck` (admin).
- **Backup age sensor:** new sensor type "Backup age": the newest file in a mounted folder (optionally only `*.tar.gz` and so on) must not be older than the limits (default 26 h yellow, 50 h red, fits a daily backup). Works without changing the backup job.
- **Quiet hours:** Settings > Alerts > Quiet hours. In a daily window (for example 22:00 to 07:00, optionally only on chosen days) only "down" and its recovery are sent; warnings are only recorded. The held-back events say "[quiet hours: not sent]".
- **Own channels per sensor:** the sensor form has "Send alerts to": tick some notification channels and this sensor's alerts go only there (for example backup problems only by e-mail). Nothing ticked = all channels as before. Stored by channel name, so it survives export/import.

## 1.9.28e
- **Fix:** the "Stacks and devices" panel on the overview showed a horizontal scrollbar. The rows reached 8 px beyond the panel; the panel now has room for that and never scrolls sideways.

## 1.9.28d
- The Gitea workflow and the guards in the GitHub workflows from 1.9.28c are removed again. Builds run only on GitHub as before.

## 1.9.28b
- **Logo link:** a click on the logo or name at the top left (sidebar and phone header) now opens the overview.

## 1.9.28
- **Compare two time ranges:** on a sensor page, "Compare with" overlays the period before, or the same time a day, week or 30 days earlier, as a dashed line (also in the tooltip) and shows average, highest, lowest and approximate availability now versus before, with the change. Only offsets at least as long as the chosen range are offered. API: `GET /api/sensors/{id}/compare?range=&against=previous|day|week|month`.
- **Status endpoint for dashboards:** `GET /api/status` returns a short JSON summary (overall status, counts, current problems; `?group=`, `?device=`, `?limit=`). API keys get an access level: "read-only" (as before) or "only /api/status", which can read nothing else. The new key dialog shows ready-made examples for Home Assistant (REST sensor) and Homepage (customapi).
- **Drift check:** Settings > Backup > "Compare with a configuration file" shows what differs between a YAML/JSON export (for example from Git) and the running setup: only in the file, only here, or changed. Secrets are not compared. With `CONFIG_FILE` set (a mounted file) one click compares with it. API: `POST/GET /api/config/drift` (admin).

## 1.9.27e
- **Fix:** versions with a letter (1.9.24b, 1.9.27d) were shown as "v0.0.0" in the footer and the update check could not compare them. The version is read correctly again.

## 1.9.27d
- Test fix only: the tests for the alert-link pages compared text with the byte body of the real FastAPI response.

## 1.9.27c
- **No image check for self-built containers:** the automatic "Image update" sensor is no longer created for a container when
  - its image was built on the host (no registry digest; detected automatically),
  - its name is in the list under Settings › System › General › *Self-built containers* (one per line, `*` and `?` as wildcards; part of the YAML export) or in the stack variable `IMAGE_CHECK_SKIP` (comma separated),
  - or it has the label `quaywatch.image-check: "false"` (`"true"` forces the check even for an image that looks local).

  The sensors Quaywatch had created for such containers are removed at the next discovery; sensors you made yourself stay. For every other container the sensor is still created automatically, also after deleting it by hand. (1.9.27b's "deleted sensors stay deleted" was dropped in favour of this.)

## 1.9.27
- **Buttons in alerts:** a notification channel can add two links to every problem alert: *Acknowledge* and *Restart* (restart only for containers). Switch it on per channel (Settings › Alerts › Notifications › "Add buttons to problem alerts"); it needs the public address (Settings › E-mail). Ntfy shows real buttons, Telegram inline buttons, other channels a link. Safety:
  - each link is random (192 bit), stored only as a hash, works **once**, expires after 6 hours and stops working as soon as the problem is over or the sensor is deleted;
  - opening the link only shows a page – chat apps that preview links cannot use it up. Only the button on the page acts;
  - a failed action still uses the link up; READONLY=1 removes the restart link; the address allow-list still applies; every use is written to the audit log as "alert link".
- **Scheduled actions** (Settings › System › Scheduled actions): start, stop, restart or update a container at a time of day on chosen weekdays, with *Run now*. Uses the server clock; a run that could not start on time (Quaywatch was off) is skipped after 10 minutes instead of happening hours late; failures are reported through your notifications. Part of the YAML/JSON export.
- **Second place** (Settings › Alerts › Second place): ping, port and web sensors can ask another Quaywatch before they report "down" (checkbox *Ask a second place before reporting down*). Down from both places = red "confirmed down from …"; reachable from there = yellow "the problem is probably on this side of the network"; second place not answering = red with a note. The other Quaywatch is switched on under *Be a second place for another Quaywatch*: it answers only ping, port and web checks, only with the shared key, at most 60 requests a minute. Keys are not part of the export.

## 1.9.26
- **Timeline per device:** the device page has a Timeline listing everything that happened to it, newest first: sensor status changes together with what Docker itself reported for the container (started, stopped with exit code, killed for running out of memory, health check failing or passing, image changed). "Show more" loads up to 200 entries. API: `GET /api/devices/{id}/timeline`.
- **Container event sensor** (add it by hand: type *Container event*): watches one container for
  - *Killed for running out of memory (OOM)* – red as soon as Docker reports a kill within the look-back time (default 24 h),
  - *Restart loop* – yellow at N starts, red at 2N within the look-back time (defaults: 10 min, N = 3),
  - *Image changed* – yellow when the container runs a different image than at the previous check, for the look-back time (default 24 h). The first check only records the starting point.
  The sensors react within seconds to Docker's event stream and also read `inspect` as a safety net, so a kill missed while the stream was down is still found.
- **Volume size sensor** (type *Volume size*): size of a Docker volume in GB with the usual warning/down limits (`name@3` for a volume on Docker host 3). Sizes of all volumes of an engine are read in one call and cached for 10 minutes.
- Docker events are kept for 30 days in the database (table `container_events`).

## 1.9.25b
- **Resizable overview panels:** drag the bar between "Stacks and devices" and "Recent changes" to change their widths (large screens), and drag the grip under any list panel (stacks, recent changes, busiest containers) to change its height; long lists then scroll inside. Keyboard: Tab to the bar, arrow keys resize (Shift = bigger steps), Escape or double click resets. Sizes are remembered per browser.

## 1.9.25
- **Emergency reset:** `docker exec -it quaywatch python -m app.resetpass` lists the accounts; `... resetpass NAME` sets a new password (local accounts), removes the authenticator app, recovery codes and passkeys, and can make the account an administrator. It works on the database file, so nobody has to be signed in, signs everybody out afterwards and writes an entry into the audit log. The account made from `USER`/`PASS` keeps its password in the stack settings.
- **What to do (runbook) per sensor:** a short note on every sensor (Edit sensor › "What to do when this goes wrong"). It is shown in the red banner and attention cards on the overview, on the sensor page, in every notification for a problem (not for recoveries) and as `{runbook}` in alert-rule mail templates; the default mail body includes it. Part of the YAML/JSON export.
- **Maintenance from a container label:** `quaywatch.maintenance: "sun 03:00-04:00; mon,thu 22:30-23:15"` on a container creates weekly maintenance windows for it (days mon…sun, daily, weekdays, weekend; 24 h local time; windows may cross midnight). Changing or removing the label updates the windows within 30 seconds; an unreadable label keeps the old windows and prints the reason to the log. These windows are marked automatic in Settings › Maintenance.
- **Flapping per sensor:** each sensor can use the general setting, never count as flapping, or flap after 3, 4, 6, 10 or 20 changes. Useful for a sensor that is noisy by nature next to sensors where every change matters.

## 1.9.24b
- **Phone overview:** the "Ctrl K" button is hidden on small screens (there is no keyboard shortcut on a phone), and "Customize" moved to its own line under the status buttons so it no longer sits between them.

## 1.9.24
- **Several "depends on" per device:** a device can now depend on up to eight others (for example a download client on the VPN container *and* the NAS share). Its alerts are held back while any of them is down, the Map draws every link, whole-stack actions order containers by their longest dependency chain, and exports/imports keep all parents. Older exports with one parent still import.
- **Settings as YAML:** Settings › Backup › "Export as YAML" writes the whole configuration in a readable, fixed order without export time or version numbers, so an unchanged system gives an identical file and `git diff` only shows real changes. Secrets stay masked (a masked value keeps the stored secret on apply). Choose the file again to apply it: devices and settings are added or updated, nothing is deleted, and you see a preview first. YAML files with aliases (`&`/`*`) are refused.
- **Import from Uptime Kuma 1.x:** choose the JSON file of Kuma's Settings › Backup › Export in the same box. HTTP, keyword, ping, port, DNS and push monitors become devices with one sensor each (HTTPS monitors with certificate expiry also get a certificate sensor, groups become tags, paused monitors stay paused), and Telegram, Discord, ntfy (access token), Gotify, Pushover and webhook notifications are copied with their keys. Everything else is listed as skipped, with the reason. Uptime Kuma 2 has no export file.
- **Phone notifications (Web Push):** Settings › Notifications › "Phone notifications" turns on alerts for a phone or computer through the browser's own push service: no account and no extra app. Messages are encrypted (RFC 8291) and signed with a key made on first use (VAPID, RFC 8292). Needs an https:// address (Traefik is fine); on an iPhone the page must be added to the home screen first. Each device has a Test button; a device that stops accepting messages is removed automatically. A channel "Phone notifications" is created on the first subscription.
- **Version numbers:** a version may end in a letter (1.9.24b = second issue of 1.9.24); the update check understands it.
- **Whole-stack actions:** on Manage, pick a stack and use Start all / Stop all / Restart all (operators) or Update all (admins). The order follows the "depends on" links: parents start first and stop last. A container that cannot be stopped (Quaywatch itself) is skipped and reported.
- **Busiest containers:** a new overview panel ranks containers by CPU, memory or network (now and 7-day average) or by the age of their image. It can be hidden with Customize.
- **Image age:** the device page of a container shows when its image was built.
- **Updates retry when a registry answers "too many requests" (HTTP 429):** the pull is tried up to four times (waits of 5, 15 and 40 seconds) before the update fails with a clear message.
- **Notes and snooze on alerts:** "Acknowledge…" now asks for an optional note (shown next to the problem) and can snooze the sensor for 1 hour, 4 hours, 24 hours, 3 days or 7 days: no mails or push messages for it until then, even when it goes up and down. A healthy sensor can be snoozed too (planned work). "End snooze" / "Remove acknowledgement" undo it.
- **Command palette (Ctrl+K, or ⌘K on a Mac):** jump to pages, settings pages, devices, containers, sensors and stacks, or switch the theme, with the keyboard only. There is also a "Ctrl K" button next to the search field.
- **Release notes before updating:** the update question is now a dialog with a link to the project's release page (taken from the image labels, GitHub names, or Docker Hub).
- **Longer recovery codes:** new two-factor recovery codes have 20 characters in four groups, like `k7m2q-x9f4a-b8w3n-e5t6v`. Codes you already have keep working until used; create new ones under My account to switch.
- **Dependency map (new "Map" page):** shows which devices depend on which, left to right, coloured by state. A click opens the device; the same tree is available as a list. Dependencies come from "depends on" in the device settings.
- **Certificate discovery (Settings > General):** lists devices with an https address (Traefik labels or typed in) that have no SSL certificate sensor and adds sensors for the ones you tick (yellow 21 days, red 7 days).
- **Monthly availability report (Settings > E-mail):** on the 1st at 07:00 server time the previous month goes out as a mail with a PDF and/or CSV attachment (availability per sensor, checks, estimated downtime, incidents). Also downloadable for any of the last 12 months and sendable on demand. Quaywatch now keeps monthly availability numbers when it purges old readings; earlier months are estimated from hourly data and marked "~".
- **Log pattern sensor:** watches a container's log for a word or regular expression (optionally only warnings or errors) and counts the matching lines of the last N minutes. Yellow at 1 match, red at 20 by default; the last matching line is shown in the message.
- **DNS sensor:** resolves a name with the system resolver or a DNS server you choose (for example your Pi-hole), measures the answer time and can require a specific answer. A and AAAA with any server, CNAME with a chosen server.
- **Internet quality sensor:** ten short connections to 1.1.1.1:443 (changeable) per check give average latency, jitter and packet loss; yellow at 10 % loss, red at 50 %, all lost counts as down.

## 1.9.0
- **Your own overview:** the "Customize" button hides panels you do not need (Maintenance, Stacks and devices, Recent changes); the choice belongs to your account.
- **Saved views on Manage:** save the current filter, stack, "only in maintenance" and sort order under a name and come back with one click (up to 10 per person).
- **Theme moved:** light / dark / automatic is now in Settings > General > Appearance and in My account (so people without Settings can still change it); it is no longer above "Sign out".
- **Status page:** title "Quaywatch Status" (your name from Settings > General), a clearly coloured overall banner with readable text.
- Accessibility check of every Settings page (light and dark, desktop and phone): no problems found.
- Fix: saving a view could fail on the server (missing import); fixed before release.

## 1.8.0
- **Update window:** Settings > General > Update window (days, from/until, over midnight allowed). A container whose automatic update is set to the word `window` is updated only inside the window and only when a newer image is waiting; the new container is checked and the old one is put back if it does not come up. A fixed time like `03:30` still works as before.
- **Status page:** choose "Only people who have the secret link" (Settings > Integrations > Status page). Without the right key in the address the page answers "not found". "New link" replaces the key. The page also follows the name set in Settings > General.

## 1.7.0
- **Audit log download** (CSV for Excel, JSON) from Events > Audit log, optionally only the current search. Cells that start with `=`, `+`, `-` or `@` are neutralised so a spreadsheet never runs them as a formula.
- **Weekly image update list:** one message with every container that has a newer image waiting, sent to all notification channels (and by mail when set up). Settings > Mail > Weekly image update list; nothing is sent when nothing is waiting.
- **Configuration backup** now also contains the settings from Settings > General (name, tagline, accent, retention) and the alert-noise limits, and the update list schedule.

## 1.6.2
- `tools/push-latest.sh`: Mac helper that pushes the newest downloaded step zip to GitHub with its own commit message.
- Releases are created automatically: raise `VERSION`, push `main`, done (no tag needed). Every version also gets its own image tag, e.g. `:1.6.2`.

## 1.6.1
- The update notice is shorter (no Portainer hint).
- Pushing a version tag now creates a GitHub release automatically (text from this file).

## 1.6.0
- New sensor **Domain expiry** (days until the registration runs out, read from the registry via RDAP).
- New sensor **Disk full forecast** (how many days until a volume is full, from the recent growth).
- **Backup heartbeat presets** (daily / weekly / hourly) and ready commands for restic, borg and rsync.
- Settings › General says clearly when you run a newer version than GitHub has.
- Version tags now also move the `:latest` image; GitHub releases are created automatically for version tags.

## 1.5.0
- **Flapping detection:** a sensor that keeps switching state sends one "is flapping" message and one "stable again" message.
- **Grouped alerts:** many alerts at the same moment arrive as one summary (messages and mail).
- Both are tunable in Settings › General › Fewer alerts.

## 1.3.0
- Name, tagline, accent colour and the retention times can be changed in Settings › General (no compose change needed).
- Quaywatch looks on GitHub for a newer version and says "Newer version detected - consider updating" (switch off with `UPDATE_CHECK: "0"`).
- The version comes from the `VERSION` file and is shown in the footer, in Settings and in `/metrics`.
- Clickable stack rows on the overview, a maintenance overview, and accessibility improvements (larger tick boxes and touch targets, better contrast).

## 1.2.x
- New React interface (overview, events, logs, manage, wall, agents, settings, device and sensor pages, phone layout).
- Two-factor login, passkeys and session management.
- Settings without the `QW_` prefix in docker-compose.yml; image published to `ghcr.io/rastaruud/quaywatch`.
