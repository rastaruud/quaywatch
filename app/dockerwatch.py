"""Docker event listener: reacts to start/stop/die/health changes within a second or two instead of waiting
for the next scheduled check (default 120 s). The regular checks keep running as the safety net.

One background thread per Docker host (local engine + enabled remote hosts) reads the engine's event stream.
A relevant event only makes the container's "Status" sensors due immediately (last_check = NULL); the normal
scheduler then runs the real check, so alerts, events, history and the live WebSocket signal work exactly as before.
"""
import asyncio
import json
import threading
import time

from . import cevents, common, db, hosts

# actions that can change what the Status sensor reports ("health_status: unhealthy" is matched by prefix)
ACTIONS = {"start", "stop", "die", "restart", "oom", "destroy", "pause", "unpause", "rename"}
COALESCE = 0.3        # seconds: several events of one container within this window = one recheck
TRAILING = 3.0        # a second recheck after the burst, in case the first one saw a transient state
ENABLED = common.env("DOCKER_EVENTS", "1").lower() not in ("0", "false", "no", "off")


def relevant(ev):
    """Container name for an event that matters, else None."""
    if not isinstance(ev, dict) or ev.get("Type") != "container":
        return None
    action = str(ev.get("Action") or ev.get("status") or "")
    if action not in ACTIONS and not action.startswith("health_status"):
        return None
    name = ((ev.get("Actor") or {}).get("Attributes") or {}).get("name")
    return name or None


def make_ref(name, host_id):
    return f"{name}@{host_id}" if host_id else name


def make_due(host_id, name=None):
    """Make the Status sensors of one container (or of every container of a host) due right now."""
    ids = []
    for r in db.q("SELECT id, config FROM sensors WHERE type IN ('docker_status','docker_event') AND enabled=1"):
        try:
            ref = json.loads(r["config"] or "{}").get("container", "")
        except ValueError:
            continue
        rname, sep, rhost = ref.rpartition("@")
        if sep and rhost.isdigit() and rname:
            ref_host, ref_name = int(rhost), rname
        else:
            ref_host, ref_name = None, ref
        if (ref_host or 0) != (host_id or 0):
            continue
        if name is None or ref_name == name:
            ids.append(r["id"])
    for sid in ids:
        db.x("UPDATE sensors SET last_check=NULL WHERE id=?", (sid,))
    return ids


class Watcher:
    def __init__(self):
        self.loop = None
        self.threads = {}        # host id (0 = local) -> (thread, stop event, holder)
        self.pending = set()
        self.state = {}          # host id -> "connected" | "error: ..."

    # ----- runs in the event loop
    def on_event(self, host_id, ev):
        if ev is None:                                   # (re)connected: recheck everything of that host
            make_due(host_id)
            return
        try:
            cevents.from_docker(host_id, ev)
        except Exception as e:
            print(f"[docker-events] could not store event: {e}", flush=True)
        name = relevant(ev)
        if not name:
            return
        key = (host_id, name)
        if key in self.pending:
            return
        self.pending.add(key)
        self.loop.call_later(COALESCE, self._fire, key, False)
        self.loop.call_later(TRAILING, self._fire, key, True)

    def _fire(self, key, last):
        try:
            make_due(key[0], key[1])
        except Exception as e:
            print(f"[docker-events] {e}", flush=True)
        if last:
            self.pending.discard(key)

    # ----- runs in a thread per host
    def _stream(self, host_id, stop, holder):
        backoff = 5
        first = True
        while not stop.is_set():
            try:
                client = hosts.make_client(host_id, None)       # no read timeout: the stream is idle most of the time
                holder["client"] = client
                self.state[host_id] = "connected"
                if first:
                    print(f"[docker-events] listening on {'local engine' if not host_id else 'host ' + str(host_id)}", flush=True)
                first = False
                self.loop.call_soon_threadsafe(self.on_event, host_id, None)
                backoff = 5
                for ev in client.events(decode=True, filters={"type": "container"}):
                    if stop.is_set():
                        return
                    self.loop.call_soon_threadsafe(self.on_event, host_id, ev)
            except Exception as e:
                if stop.is_set():
                    return
                self.state[host_id] = f"error: {e}"
                print(f"[docker-events] {host_id or 'local'}: {e} - retrying in {backoff} s", flush=True)
            finally:
                try:
                    c = holder.pop("client", None)
                    if c:
                        c.close()
                except Exception:
                    pass
            stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def _start(self, host_id):
        stop, holder = threading.Event(), {}
        t = threading.Thread(target=self._stream, args=(host_id, stop, holder), name=f"docker-events-{host_id}", daemon=True)
        self.threads[host_id] = (t, stop, holder)
        t.start()

    def _stop(self, host_id):
        t, stop, holder = self.threads.pop(host_id)
        stop.set()
        try:
            c = holder.get("client")
            if c:
                c.close()                                   # ends the blocking read
        except Exception:
            pass

    async def run(self):
        self.loop = asyncio.get_running_loop()
        try:
            last_prune = 0.0
            while True:
                if time.time() - last_prune > 3600:
                    last_prune = time.time()
                    try:
                        cevents.prune()
                    except Exception as e:
                        print(f"[docker-events] prune: {e}", flush=True)
                try:
                    want = {0} | {h["id"] for h in hosts.enabled_hosts()}
                except Exception:
                    want = set(self.threads) or {0}
                for hid in want - set(self.threads):
                    self._start(hid)
                for hid in set(self.threads) - want:
                    self._stop(hid)
                await asyncio.sleep(15)
        finally:
            for hid in list(self.threads):
                self._stop(hid)


watcher = Watcher()


async def run():
    if not ENABLED:
        print("[docker-events] switched off (DOCKER_EVENTS=0)", flush=True)
        return
    await watcher.run()
