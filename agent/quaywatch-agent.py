#!/usr/bin/env python3
"""Quaywatch agent - pushes host metrics to a Quaywatch server.

Standard library only (Python 3.6+). Linux / Synology. Configure with environment variables:

  QW_URL       http://10.0.0.102:8088        (required)
  QW_TOKEN     token shown when you add the agent in Quaywatch   (required)
  QW_INTERVAL  seconds between reports       (default 30)
  QW_DISKS     comma list of mount points to report, e.g. /volume1,/volume2
                    (default: auto-detect real filesystems)
  QW_INSECURE  1 = accept self-signed HTTPS certificates
  QW_EXTRAS    0 = report only CPU/memory/disks/users/network (skip RAID, disk health, temperatures, UPS, services)
  QW_CA        PEM file with the CA that signed the server certificate (private CA / self-signed; better than INSECURE)
  QW_CLIENT_CERT, QW_CLIENT_KEY   client certificate for servers that demand mutual TLS (see docs/tls)

Test locally without a server:   python3 quaywatch-agent.py --print
"""
import argparse
import json
import os
import platform
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request


def _env(name, default=""):
    """Setting from the environment: QW_<name> (new), DOCKMON_<name> (agents installed before the rename)."""
    return os.environ.get("QW_" + name) or os.environ.get("DOCKMON_" + name) or default


VERSION = "1.2"
REAL_FS = {"ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "f2fs", "jfs", "reiserfs", "vfat", "exfat", "ntfs", "ntfs3", "fuseblk"}
SKIP_PREFIX = ("/boot", "/run", "/sys", "/proc", "/dev", "/snap", "/var/lib/docker", "/var/lib/containers")
SKIP_CONTAINS = ("/@docker", "/@appstore", "/@tmp", "/@synologydrive")   # Synology internal sub-volumes


def skip_mount(mnt):
    if mnt != "/" and any(mnt == p or mnt.startswith(p + "/") for p in SKIP_PREFIX):
        return True
    return any(p in mnt for p in SKIP_CONTAINS)


# ------------------------------------------------------------- metrics ----
def read_cpu_times():
    with open("/proc/stat") as f:
        lines = f.read().splitlines()
    vals = [int(x) for x in lines[0].split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    cores = sum(1 for ln in lines[1:] if ln.startswith("cpu") and ln[3:4].isdigit())
    return sum(vals), idle, max(cores, 1)


def read_mem():
    info = {}
    with open("/proc/meminfo") as f:
        for ln in f:
            k, _, rest = ln.partition(":")
            if k in ("MemTotal", "MemAvailable", "MemFree", "Buffers", "Cached"):
                info[k] = int(rest.split()[0]) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable")
    if avail is None:
        avail = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    used = max(total - avail, 0)
    return used, total, (used / total * 100 if total else None)


def read_uptime():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def read_net_bytes():
    rx = tx = 0
    skip = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap", "ovs", "sit", "ifb")
    with open("/proc/net/dev") as f:
        for ln in f.read().splitlines()[2:]:
            name, _, data = ln.partition(":")
            name = name.strip()
            if name.startswith(skip):
                continue
            cols = data.split()
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx


def list_disks():
    wanted = [d.strip() for d in _env("DISKS", "").split(",") if d.strip()]
    mounts = []
    with open("/proc/mounts") as f:
        for ln in f:
            parts = ln.split()
            if len(parts) < 3:
                continue
            dev, mnt, fs = parts[0], parts[1].replace("\\040", " "), parts[2]
            mounts.append((dev, mnt, fs))
    chosen = {}
    if wanted:
        for mnt in wanted:
            chosen[mnt] = mnt
    else:
        for dev, mnt, fs in mounts:
            if fs not in REAL_FS or not os.path.isdir(mnt):
                continue
            if skip_mount(mnt):
                continue
            # one entry per underlying device (btrfs subvolumes etc.): keep the shortest mount path
            if dev not in chosen or len(mnt) < len(chosen[dev]):
                chosen[dev] = mnt
    out = []
    for mnt in sorted(set(chosen.values())):
        try:
            st = os.statvfs(mnt)
        except OSError:
            continue
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        total = (st.f_blocks - st.f_bfree + st.f_bavail) * st.f_frsize     # same maths as `df`
        if total > 0:
            out.append({"mount": mnt, "used": used, "total": total})
    return out


def logged_in_users():
    """Synology: ask DSM for its current connections (web, SSH, SMB...). Otherwise use `who`."""
    syno = "/usr/syno/bin/synowebapi"
    if os.path.exists(syno):
        try:
            p = subprocess.run([syno, "--exec", "api=SYNO.Core.CurrentConnection", "method=list", "version=1"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            txt = p.stdout.decode("utf-8", "replace")
            data = json.loads(txt[txt.index("{"):])
            items = (data.get("data") or {}).get("items")
            if data.get("success") and isinstance(items, list):
                names = []
                for it in items:
                    who = it.get("who") or it.get("user") or "?"
                    kind = it.get("type") or ""
                    names.append("%s (%s)" % (who, kind) if kind else str(who))
                return names
        except Exception:
            pass   # fall back to `who`
    try:
        p = subprocess.run(["who"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        names = []
        for ln in p.stdout.decode("utf-8", "replace").splitlines():
            cols = ln.split()
            if cols:
                names.append("%s (%s)" % (cols[0], cols[1]) if len(cols) > 1 else cols[0])
        return names
    except Exception:
        return []


def os_name():
    try:   # Synology DSM
        v = {}
        with open("/etc.defaults/VERSION") as f:
            for ln in f:
                m = re.match(r'(\w+)="(.*)"', ln.strip())
                if m:
                    v[m.group(1)] = m.group(2)
        if v.get("productversion"):
            return "DSM %s-%s" % (v["productversion"], v.get("buildnumber", ""))
    except OSError:
        pass
    try:
        with open("/etc/os-release") as f:
            for ln in f:
                if ln.startswith("PRETTY_NAME="):
                    return ln.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return "%s %s" % (platform.system(), platform.release())


# ------------------------------------------------------------- extras ----
# RAID, disk health, temperatures, UPS, failed services. Every part is optional: whatever is not
# available on this machine is simply left out of the report (and Quaywatch then creates no sensor for it).
def run_cmd(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except Exception:
        return None, ""


def have(cmd):
    for d in os.environ.get("PATH", "").split(os.pathsep) + ["/usr/syno/bin", "/usr/syno/sbin", "/usr/sbin", "/sbin"]:
        if d and os.access(os.path.join(d, cmd), os.X_OK):
            return os.path.join(d, cmd)
    return None


def parse_mdstat(text):
    """Linux software RAID (also used by Synology volumes). One entry per md array."""
    out, cur = [], None
    for ln in text.splitlines():
        m = re.match(r"^(md\d+)\s*:\s*(active|inactive)\s*(?:\([^)]*\)\s*)*(raid\d+|linear|multipath)?", ln)
        if m:
            cur = {"name": m.group(1), "level": m.group(3) or "", "state": "ok" if m.group(2) == "active" else "failed",
                   "active": 0, "total": 0}
            out.append(cur)
            continue
        if cur is None:
            continue
        m = re.search(r"\[(\d+)/(\d+)\]\s*\[([U_]+)\]", ln)
        if m:
            cur["total"], cur["active"] = int(m.group(1)), int(m.group(2))
            if cur["state"] == "ok" and cur["active"] < cur["total"]:
                cur["state"] = "degraded"
        if cur["state"] != "failed" and re.search(r"\b(recovery|resync|reshape)\s*=\s*[\d.]+%", ln):
            cur["state"] = "rebuilding"        # a scheduled 'check' (scrub) is not a problem and is ignored
    return out


def read_raid():
    try:
        with open("/proc/mdstat") as f:
            return parse_mdstat(f.read())
    except OSError:
        return []


def parse_upsc(text):
    """Output of `upsc <ups>` (Network UPS Tools) -> report dict, or None."""
    kv = {}
    for ln in text.splitlines():
        k, _, v = ln.partition(":")
        if v:
            kv[k.strip()] = v.strip()
    if "ups.status" not in kv and "battery.charge" not in kv:
        return None

    def num(key, div=1.0):
        try:
            return float(kv[key]) / div
        except (KeyError, ValueError):
            return None
    return {"status": kv.get("ups.status", ""), "charge": num("battery.charge"),
            "runtime_min": num("battery.runtime", 60.0), "load": num("ups.load")}


def read_ups():
    exe = have("upsc")
    if not exe:
        return None
    _, names = run_cmd([exe, "-l"], 8)
    cands = [n.strip() for n in names.splitlines() if n.strip() and " " not in n.strip()] or ["ups"]
    for n in cands[:2]:
        rc, out = run_cmd([exe, n + "@localhost"], 8)
        if rc == 0:
            info = parse_upsc(out)
            if info:
                return info
    return None


def parse_smartctl_json(text, fallback_name="disk"):
    """`smartctl -j -H -A` -> {name, ok, c} or None (unparsable / disk asleep)."""
    try:
        d = json.loads(text)
    except ValueError:
        return None
    if "smart_status" not in d:
        return None
    name = (d.get("device") or {}).get("name") or fallback_name
    t = (d.get("temperature") or {}).get("current")
    return {"name": os.path.basename(name), "ok": bool(d["smart_status"].get("passed")), "c": t}


_smart_cache = {"t": 0.0, "data": []}


def read_smart(max_age=600):
    """Disk health every 10 minutes. `-n standby` makes smartctl skip sleeping disks instead of waking them."""
    exe = have("smartctl")
    if not exe:
        return []
    if time.time() - _smart_cache["t"] < max_age:
        return _smart_cache["data"]
    devs = []
    rc, out = run_cmd([exe, "--scan", "-j"], 20)
    try:
        for d in json.loads(out).get("devices", []):
            devs.append((d["name"], d.get("type")))
    except Exception:
        pass
    if not devs:
        import glob
        devs = [(x, None) for x in sorted(glob.glob("/dev/sd?") + glob.glob("/dev/nvme?n1") + glob.glob("/dev/sata?"))]
    res = []
    for name, typ in devs[:24]:
        cmd = [exe, "-j", "-n", "standby", "-H", "-A"] + (["-d", typ] if typ else []) + [name]
        _, o = run_cmd(cmd, 30)
        r = parse_smartctl_json(o, name)
        if r:
            res.append(r)
    if res:
        _smart_cache.update(t=time.time(), data=res)
    else:
        _smart_cache["t"] = time.time()
    return _smart_cache["data"]


def read_temps():
    """Hottest sensor per chip from /sys/class/hwmon (CPU, board, NVMe) - disk temperatures come from SMART."""
    import glob
    out = []
    for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            with open(os.path.join(hw, "name")) as f:
                chip = f.read().strip()
        except OSError:
            chip = os.path.basename(hw)
        best = None
        for tf in glob.glob(os.path.join(hw, "temp*_input")):
            try:
                with open(tf) as f:
                    c = int(f.read().strip()) / 1000.0
            except (OSError, ValueError):
                continue
            if 0 < c < 150 and (best is None or c > best):
                best = c
        if best is not None:
            out.append({"name": chip, "c": best})
    return out


def read_failed_units():
    exe = have("systemctl")
    if not exe:
        return None
    rc, out = run_cmd([exe, "--failed", "--no-legend", "--plain", "--no-pager"], 15)
    if rc is None or rc not in (0, 1):
        return None
    return [ln.split()[0] for ln in out.splitlines() if ln.split()]


def extras():
    rep = {}
    for key, fn in (("raid", read_raid), ("ups", read_ups), ("failed_units", read_failed_units)):
        try:
            rep[key] = fn()
        except Exception:
            rep[key] = None
    try:
        smart = read_smart()
    except Exception:
        smart = []
    rep["smart"] = [{"name": x["name"], "ok": x["ok"]} for x in smart]
    try:
        temps = read_temps()
    except Exception:
        temps = []
    temps += [{"name": x["name"], "c": x["c"]} for x in smart if x.get("c") is not None]
    rep["temps"] = temps
    return rep


class Collector:
    def __init__(self):
        self.prev_cpu = read_cpu_times()
        self.prev_net = (time.time(),) + read_net_bytes()

    def collect(self, interval):
        total, idle, cores = read_cpu_times()
        pt, pi, _ = self.prev_cpu
        cpu = (1 - (idle - pi) / (total - pt)) * 100 if total > pt else None
        self.prev_cpu = (total, idle, cores)

        now = time.time()
        rx, tx = read_net_bytes()
        pn, prx, ptx = self.prev_net
        dt = now - pn
        net = {"rx_kbs": None, "tx_kbs": None}
        if dt > 0 and rx >= prx and tx >= ptx:
            net = {"rx_kbs": (rx - prx) / dt / 1024, "tx_kbs": (tx - ptx) / dt / 1024}
        self.prev_net = (now, rx, tx)

        used, mtotal, mpct = read_mem()
        try:
            load = list(os.getloadavg())
        except OSError:
            load = []
        rep = {
            "agent_version": VERSION, "hostname": socket.gethostname(), "os": os_name(), "interval": interval,
            "uptime_s": read_uptime(), "cpu": cpu, "cores": cores,
            "mem": mpct, "mem_used": used, "mem_total": mtotal, "load": load,
            "users": logged_in_users(), "net": net, "disks": list_disks(),
        }
        if _env("EXTRAS", "1") not in ("0", "false", "no"):
            rep.update(extras())
        return rep


# --------------------------------------------------------------- sender ----
def tls_context():
    """HTTPS context: TLS 1.2 or newer (1.3 when the server offers it), optional private CA, optional client certificate."""
    ca = _env("CA") or None
    ctx = ssl.create_default_context(cafile=ca)
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError):
        pass
    if _env("INSECURE", "0") in ("1", "true", "yes"):
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    cert, key = _env("CLIENT_CERT"), _env("CLIENT_KEY")
    if cert:
        ctx.load_cert_chain(cert, key or None)
    return ctx


def send(url, token, report, insecure=None):
    req = urllib.request.Request(
        url.rstrip("/") + "/api/agent/report", data=json.dumps(report).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token,
                 "User-Agent": "quaywatch-agent/" + VERSION})
    ctx = tls_context() if url.lower().startswith("https://") else None
    with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
        return r.status


def main():
    ap = argparse.ArgumentParser(description="Quaywatch agent")
    ap.add_argument("--print", action="store_true", help="print one report as JSON and exit (no server needed)")
    ap.add_argument("--once", action="store_true", help="send one report and exit")
    args = ap.parse_args()
    interval = max(5, int(_env("INTERVAL", "30")))
    col = Collector()

    if args.print:
        time.sleep(1.0)    # need two samples for CPU / network rates
        print(json.dumps(col.collect(interval), indent=2))
        return 0

    url, token = _env("URL", ""), _env("TOKEN", "")
    if not url or not token:
        print("QW_URL and QW_TOKEN must be set", file=sys.stderr)
        return 2
    print("quaywatch-agent %s -> %s every %ss" % (VERSION, url, interval), flush=True)
    time.sleep(2)
    while True:
        failed = False
        try:
            send(url, token, col.collect(interval))
        except urllib.error.HTTPError as e:
            failed = True
            print("server rejected report: HTTP %s %s" % (e.code, "(check QW_TOKEN)" if e.code == 401 else ""),
                  file=sys.stderr, flush=True)
        except Exception as e:   # network down, server restarting... just try again next round
            failed = True
            print("could not send report: %s" % e, file=sys.stderr, flush=True)
        if args.once:
            return 1 if failed else 0
        time.sleep(interval)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
