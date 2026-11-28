# Quaywatch agent

A tiny script (`quaywatch-agent.py`, Python 3.6+, standard library only) that runs on another machine and
**pushes** a report to Quaywatch every 30 seconds. Because the agent connects out to Quaywatch, the NAS needs
no open ports and Quaywatch needs no credentials for it.

It reports: uptime (→ **Status** ✔ / ✖ with uptime or downtime), **CPU**, **Memory**, **every volume** (one dial each),
**logged-in users**, and **network** in/out. If Quaywatch receives no report for 90 s the Status turns red
("down for 12m") and the other sensors go grey.

Linux / Synology agents (v1.1) additionally report whatever the machine offers – anything missing is simply left out and
Quaywatch creates no sensor for it (turn it all off with `DOCKMON_EXTRAS=0`):

| Sensor | Source | States |
|---|---|---|
| **RAID** | `/proc/mdstat` (Linux md, Synology volumes) | red = degraded/failed, yellow = rebuilding; scheduled scrubs are ignored |
| **Disk health** | `smartctl` (SMART pass/fail, checked every 10 min, sleeping disks are not woken) | red = SMART failed |
| **Temperature** | `/sys/class/hwmon` (CPU, board, NVMe) + disk temperatures from SMART | value = hottest sensor; limits default 60 / 75 °C |
| **UPS** | NUT `upsc` | yellow = on battery, red = low battery; battery limits are “at or below” (50 / 20 %) |
| **Failed services** | `systemctl --failed` | yellow at 1, red at 5 |

Not included: Synology *Hyper Backup* / *Snapshot Replication* results (DSM has no stable command-line interface for them).

## 1. Install – the easy way
**Agents** page → add an agent (name) → *Download*. You get `install-agent.sh` (Linux / Synology) or `install-agent.ps1` (Windows)
with Quaywatch's address and port, the agent token and (if you pasted one) your private CA already inside. `SHA256SUMS` is at `/agent/SHA256SUMS`.
The page also shows a one-liner and lets you generate a new token (the old one then stops working; needed once for agents created before v1.5).

## 2a. Linux / Synology (root)
```bash
sudo sh install-agent.sh                       # downloaded copy: nothing else to type
sudo sh install-agent.sh --url https://quaywatch.example.com --token <token>     # generic copy
sudo sh install-agent.sh --status | --uninstall
```
Options: `--interval`, `--ca FILE`, `--insecure`, `--client-cert FILE --client-key FILE` (mutual TLS), `--disks /volume1,/volume2`,
`--no-extras`, `--dir DIR`, `--force`. It refuses to run without root, sends a test report first, installs a systemd unit
(`quaywatch-agent`, logs: `journalctl -u quaywatch-agent -f`) and, on Synology, `/volumeN/quaywatch-agent/` plus a boot script.
Synology: install **Python 3** from Package Center, enable SSH, `sudo -i`. If the installer tells you to, add a Task Scheduler
"Boot-up" task (user root) running the printed command so the agent survives reboots.

Notes
* As root the agent can ask DSM for current connections (*Users*); otherwise it falls back to `who`.
* Volumes are detected automatically; pick them with `--disks`.

## 2b. Windows (Administrator, PowerShell 5.1 or 7)
```powershell
powershell -ExecutionPolicy Bypass -File .\install-agent.ps1                 # downloaded copy
.\install-agent.ps1 -Url http://quaywatch.lan:8088 -Token <token>              # generic copy
.\install-agent.ps1 -Status ; .\install-agent.ps1 -Uninstall
```
Registers the Windows service **QuaywatchAgent** (automatic start, runs as LocalSystem, restarts on failure) in
`C:\Program Files\Quaywatch Agent`. Options: `-Interval`, `-CaFile ca.pem`, `-Insecure`, `-ClientCert agent.pfx -ClientCertPassword ...`,
`-InstallDir`, `-NoService` (scheduled task instead), `-Force`. An older `-Install` setup is migrated.
**The Windows installer has not been run on a real PC by its author yet – please report problems.**

## Manual run / test
```bash
python3 quaywatch-agent.py --print                                   # show one report, no server needed
DOCKMON_URL=http://<dockmon>:8088 DOCKMON_TOKEN=<token> python3 quaywatch-agent.py
```

## Environment variables
| Variable | Default | |
|---|---|---|
| `DOCKMON_URL` | – | Quaywatch address (required) |
| `DOCKMON_TOKEN` | – | token from the "+ Agent" dialog (required) |
| `DOCKMON_INTERVAL` | `30` | seconds between reports |
| `DOCKMON_DISKS` | auto | comma list of mount points |
| `DOCKMON_INSECURE` | `0` | `1` = accept self-signed HTTPS certificates |
| `DOCKMON_EXTRAS` | `1` | `0` = skip RAID, disk health, temperatures, UPS and service checks |

Lost the token? Agents page → *Renew token* (the old one stops working).
