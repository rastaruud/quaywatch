import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import { api } from "../api";
import { isContainer } from "../derive";
import type { Device } from "../types";
import { LogSearch } from "./LogSearch";

const TAILS = [100, 300, 1000, 3000];
const LEVEL = /\b(error|err|fatal|panic|critical|exception|traceback)\b/i;
const WARN = /\b(warn|warning)\b/i;

function LogsOne({ devices, notify }: { devices: Device[]; notify: (m: string, t: "ok" | "err") => void }) {
  const list = useMemo(() => devices.filter(isContainer).sort((a, b) => a.name.localeCompare(b.name)), [devices]);
  const initial = () => decodeURIComponent((window.location.hash.split("?c=")[1] ?? "")) || "";
  const [ref, setRef] = useState(initial);
  const [tail, setTail] = useState(300);
  const [live, setLive] = useState(true);
  const [follow, setFollow] = useState(true);
  const [wrap, setWrap] = useState(true);
  const [filter, setFilter] = useState("");
  const [lines, setLines] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const busy = useRef(false);

  useEffect(() => { if (!ref && list.length) setRef(list[0].ext_id ?? ""); }, [list, ref]);

  const load = useCallback(async () => {
    if (!ref || busy.current) return;
    busy.current = true;
    try {
      const r = await api<{ lines: string[] }>(`/api/containers/${encodeURIComponent(ref)}/logs?tail=${tail}`);
      setLines(r.lines); setError("");
    } catch (e) { setError((e as Error).message); }
    finally { busy.current = false; setLoading(false); }
  }, [ref, tail]);

  useEffect(() => { setLoading(true); setLines([]); void load(); }, [load]);
  useEffect(() => {
    if (!live) return;
    const id = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(id);
  }, [live, load]);

  const shown = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return f ? lines.filter((l) => l.toLowerCase().includes(f)) : lines;
  }, [lines, filter]);

  useEffect(() => { if (follow && box.current) box.current.scrollTop = box.current.scrollHeight; }, [shown, follow]);

  const download = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/plain" }));
    a.download = `${list.find((d) => d.ext_id === ref)?.name ?? "container"}.log`;
    a.click();
    URL.revokeObjectURL(a.href);
    notify("Log downloaded", "ok");
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor="log-c">Container</label>
        <select id="log-c" value={ref} onChange={(e: ChangeEvent<HTMLSelectElement>) => setRef(e.target.value)} className="h-10 min-w-[180px] flex-1 rounded-lg border border-line bg-panel px-2 text-sm md:max-w-xs">
          {list.map((d) => <option key={d.id} value={d.ext_id ?? ""}>{d.name}{d.host_name ? ` (${d.host_name})` : ""}</option>)}
        </select>
        <label className="sr-only" htmlFor="log-t">Lines</label>
        <select id="log-t" value={tail} onChange={(e: ChangeEvent<HTMLSelectElement>) => setTail(Number(e.target.value))} className="h-10 rounded-lg border border-line bg-panel px-2 text-sm">
          {TAILS.map((n) => <option key={n} value={n}>{n} lines</option>)}
        </select>
        <input type="search" aria-label="Filter lines" placeholder="Filter lines" value={filter} onChange={(e: ChangeEvent<HTMLInputElement>) => setFilter(e.target.value)} className="h-10 min-w-[140px] flex-1 rounded-lg border border-line bg-panel px-3 text-sm md:max-w-xs" />
      </div>
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Log options">
        <button type="button" aria-pressed={live} className={`btn ${live ? "border-accent text-accent" : ""}`} onClick={() => setLive((v) => !v)}>{live ? "Live: on" : "Live: paused"}</button>
        <button type="button" aria-pressed={follow} className={`btn ${follow ? "border-accent text-accent" : ""}`} onClick={() => setFollow((v) => !v)}>Follow end</button>
        <button type="button" aria-pressed={wrap} className={`btn ${wrap ? "border-accent text-accent" : ""}`} onClick={() => setWrap((v) => !v)}>Wrap</button>
        <button type="button" className="btn" onClick={() => void load()}>Refresh</button>
        <button type="button" className="btn" disabled={!lines.length} onClick={download}>Download</button>
        <span className="ml-auto text-xs text-muted" aria-live="polite">{shown.length}{filter ? ` of ${lines.length}` : ""} lines</span>
      </div>
      {error ? <div role="alert" className="card p-4 text-sm text-down-fg">{error}</div> : null}
      <div ref={box} tabIndex={0} role="log" aria-label="Container log"
        className="card h-[60vh] overflow-auto bg-[rgb(var(--nav))] p-3 font-mono text-[12px] leading-5 text-[#d6e6ec]">
        {loading ? <div className="text-muted">Loading…</div> : null}
        {!loading && !shown.length && !error ? <div className="text-muted">No lines.</div> : null}
        {shown.map((l, i) => (
          <div key={i} className={`${wrap ? "whitespace-pre-wrap break-all" : "whitespace-pre"} ${LEVEL.test(l) ? "text-[#ff8a8a]" : WARN.test(l) ? "text-[#f5b83d]" : ""}`}>{l}</div>
        ))}
      </div>
    </div>
  );
}

export function LogsPage({ devices, notify }: { devices: Device[]; notify: (m: string, t: "ok" | "err") => void }) {
  const [tab, setTab] = useState<"one" | "all">("one");
  return (
    <div className="flex flex-col gap-3">
      <div role="group" aria-label="View" className="flex gap-1.5">
        {([["one", "One container"], ["all", "Search all containers"]] as const).map(([k, l]) => (
          <button key={k} type="button" aria-pressed={tab === k} onClick={() => setTab(k)} className={`btn min-h-[40px] ${tab === k ? "border-accent bg-accent/10 text-accent" : ""}`}>{l}</button>
        ))}
      </div>
      {tab === "one" ? <LogsOne devices={devices} notify={notify} /> : <LogSearch devices={devices} />}
    </div>
  );
}
