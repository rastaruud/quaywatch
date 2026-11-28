import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { applyTheme, getTheme, hexToRgb } from "./theme";
import type { MyPrefs, UpdateInfo, Brand, EventRow, History, HistoryPoint, LinkState, Overview } from "./types";

const POLL_NO_WS = 10_000;      // reload this often while the WebSocket is not connected
const POLL_WITH_WS = 60_000;    // safety net while it is connected
const STALE_NO_WS = 30_000;     // no successful reload for this long = stale
const STALE_WITH_WS = 45_000;   // no message (pings come every 15 s) for this long = stale

/** Re-render every `ms` so "12 min" keeps counting. Returns the current time in unix seconds. */
export function useNow(ms = 15_000): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now() / 1000), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}

/** The overview, kept fresh by the WebSocket ("changed" signals) with polling as the fallback. */
export function useOverview(): { data: Overview | null; link: LinkState; error: string; rev: number; reload: () => void } {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [wsUp, setWsUp] = useState(false);
  const [stale, setStale] = useState(false);
  const [rev, setRev] = useState(0);
  const busy = useRef(false);
  const again = useRef(false);
  const lastOk = useRef(0);
  const lastMsg = useRef(0);
  const wsUpRef = useRef(false);

  const load = useCallback(async () => {
    if (busy.current) {
      again.current = true;      // something changed while loading: load once more afterwards
      return;
    }
    busy.current = true;
    try {
      const d = await api<Overview>("/api/overview");
      setData(d);
      setRev((r) => r + 1);
      setError("");
      lastOk.current = Date.now();
      setStale(false);           // fresh data: no need to wait for the next 5 s check
    } catch (e) {
      setError(e instanceof Error ? e.message : "request failed");
    } finally {
      busy.current = false;
      if (again.current) {
        again.current = false;
        void load();
      }
    }
  }, []);

  useEffect(() => {
    let closed = false;
    let ws: WebSocket | null = null;
    let retry = 1000;
    let retryTimer = 0;

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      try {
        ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      } catch {
        retryTimer = window.setTimeout(connect, retry);
        return;
      }
      ws.onopen = () => {
        retry = 1000;
        wsUpRef.current = true;
        lastMsg.current = Date.now();
        setWsUp(true);
      };
      ws.onmessage = (ev: MessageEvent<string>) => {
        lastMsg.current = Date.now();
        try {
          const m = JSON.parse(ev.data) as { t?: string };
          if (m.t === "changed" || m.t === "hello") void load();
        } catch {
          /* ignore anything that is not our JSON */
        }
      };
      ws.onclose = () => {
        wsUpRef.current = false;
        setWsUp(false);
        if (!closed) {
          retryTimer = window.setTimeout(connect, retry);
          retry = Math.min(retry * 2, 30_000);
        }
      };
      ws.onerror = () => ws?.close();
    };

    void load();
    connect();
    const poll = window.setInterval(() => {
      if (!wsUpRef.current || Date.now() - lastOk.current > POLL_WITH_WS) void load();
    }, POLL_NO_WS);
    const watch = window.setInterval(() => {
      const fresh = wsUpRef.current ? Math.max(lastMsg.current, lastOk.current) : lastOk.current;
      setStale(Date.now() - fresh > (wsUpRef.current ? STALE_WITH_WS : STALE_NO_WS));
    }, 5000);
    const onVisible = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      closed = true;
      window.clearTimeout(retryTimer);
      window.clearInterval(poll);
      window.clearInterval(watch);
      document.removeEventListener("visibilitychange", onVisible);
      ws?.close();
    };
  }, [load]);

  const link: LinkState = stale ? "stale" : wsUp ? "live" : "polling";
  return { data, link, error, rev, reload: () => void load() };
}

/** Name, tagline, accent colour and logo from docker-compose (public endpoint, so the login redirect never interferes). */
export function useBrand(): Brand {
  const [brand, setBrand] = useState<Brand>({ name: "Quaywatch", logo: "/static/logo-mark.svg" });
  useEffect(() => {
    let alive = true;
    fetch("/api/brand")
      .then((r) => (r.ok ? (r.json() as Promise<Brand>) : null))
      .then((b) => { if (alive && b) setBrand(b); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    document.title = brand.name;
    const rgb = brand.accent ? hexToRgb(brand.accent) : null;
    if (rgb) document.documentElement.style.setProperty("--accent", rgb);
  }, [brand]);
  return brand;
}

/** Follow the system theme while the preference is "auto". */
export function useSystemTheme(): void {
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => { if (getTheme() === "auto") applyTheme("auto"); };
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
}

/** Latest state changes; reloaded when the overview changes, at most every 10 s. */
export function useEvents(rev: number, limit = 6): EventRow[] {
  const [rows, setRows] = useState<EventRow[]>([]);
  const last = useRef(0);
  useEffect(() => {
    if (Date.now() - last.current < 10_000 && last.current !== 0) return;
    last.current = Date.now();
    api<EventRow[]>(`/api/events?limit=${limit}`).then(setRows).catch(() => undefined);
  }, [rev, limit]);
  return rows;
}

/** Last hour of one sensor for the small graph on a card; reloaded at most every 30 s. */
export function useHistory(sensorId: number, rev: number): HistoryPoint[] {
  const [points, setPoints] = useState<HistoryPoint[]>([]);
  const last = useRef(0);
  useEffect(() => {
    if (last.current !== 0 && Date.now() - last.current < 30_000) return;
    last.current = Date.now();
    api<History>(`/api/sensors/${sensorId}/history?range=1h`).then((h) => setPoints(h.points ?? [])).catch(() => undefined);
  }, [sensorId, rev]);
  return points;
}

/** Current page from the URL hash: "#/events" -> "events", "#/" -> "overview". */
export function useRoute(): string {
  const get = () => (window.location.hash.replace(/^#\/?/, "").split(/[?/]/)[0] || "overview");
  const [r, setR] = useState(get);
  useEffect(() => {
    const on = () => setR(get());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return r;
}

/** The URL hash split into its parts: "#/device/12" -> ["device", "12"]. */
export function useHashParts(): string[] {
  const get = () => window.location.hash.replace(/^#\/?/, "").split("?")[0].split("/").filter(Boolean);
  const [p, setP] = useState(get);
  useEffect(() => {
    const on = () => setP(get());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return p;
}

/** Is a newer Quaywatch version published on GitHub?  Asked once, then every 30 minutes (the server caches for 6 hours). */
export function useUpdate(): { info: UpdateInfo | null; check: () => Promise<UpdateInfo | null> } {
  const [info, setInfo] = useState<UpdateInfo | null>(null);
  const check = useCallback(async () => {
    try { const r = await api<UpdateInfo>("/api/update/check", "POST"); setInfo(r); return r; } catch { return null; }
  }, []);
  useEffect(() => {
    let live = true;
    const get = () => { api<UpdateInfo>("/api/update").then((r) => { if (live) setInfo(r); }).catch(() => undefined); };
    get();
    const id = window.setInterval(get, 30 * 60_000);
    return () => { live = false; window.clearInterval(id); };
  }, []);
  return { info, check };
}

/** The person's own settings (hidden overview panels, saved Manage views). Stored with the account; without a personal account (open mode) in this browser. */
export function useMyPrefs(): { prefs: MyPrefs; ready: boolean; save: (patch: MyPrefs) => Promise<void> } {
  const [prefs, setPrefs] = useState<MyPrefs>({});
  const [ready, setReady] = useState(false);
  const local = useRef(false);
  useEffect(() => {
    let live = true;
    api<{ open?: boolean; kind?: string; prefs?: MyPrefs }>("/api/me")
      .then((r) => {
        if (!live) return;
        if (r.kind !== "user") { local.current = true; try { setPrefs(JSON.parse(window.localStorage.getItem("qw-prefs") ?? "{}") as MyPrefs); } catch { /* keep empty */ } }
        else setPrefs(r.prefs ?? {});
        setReady(true);
      })
      .catch(() => { if (live) setReady(true); });
    return () => { live = false; };
  }, []);
  const save = useCallback(async (patch: MyPrefs) => {
    const next = { ...prefs, ...patch };
    setPrefs(next);
    if (local.current) { try { window.localStorage.setItem("qw-prefs", JSON.stringify(next)); } catch { /* private mode */ } return; }
    const r = await api<{ prefs: MyPrefs }>("/api/me/prefs", "PUT", { prefs: patch });
    setPrefs(r.prefs);
  }, [prefs]);
  return { prefs, ready, save };
}
