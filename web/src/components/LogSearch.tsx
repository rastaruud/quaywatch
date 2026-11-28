import { useMemo, useState, type ChangeEvent, type FormEvent } from "react";
import { api } from "../api";
import { isContainer } from "../derive";
import type { Device } from "../types";

interface Line { ts: number; level: "info" | "warning" | "error"; line: string; container: string }
interface Result { lines: Line[]; total: number; truncated: boolean; containers: Record<string, number>; errors: Record<string, string> }
const RANGES: [number, string][] = [[900, "15 minutes"], [3600, "1 hour"], [21600, "6 hours"], [86400, "24 hours"], [604800, "7 days"]];
const COLOR = { error: "text-[#ff8a8a]", warning: "text-[#f5b83d]", info: "" };

export function LogSearch({ devices }: { devices: Device[] }) {
  const list = useMemo(() => devices.filter(isContainer).sort((a, b) => a.name.localeCompare(b.name)), [devices]);
  const [q, setQ] = useState("");
  const [regex, setRegex] = useState(false);
  const [level, setLevel] = useState("all");
  const [since, setSince] = useState(3600);
  const [pick, setPick] = useState<Set<string>>(new Set());
  const [res, setRes] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const toggle = (ref: string) => setPick((s) => { const n = new Set(s); if (n.has(ref)) n.delete(ref); else n.add(ref); return n; });
  const run = async () => {
    setBusy(true); setError("");
    const qs = new URLSearchParams({ q, since: String(since), level, limit: "1000", regex: String(regex), containers: [...pick].join(",") });
    try { setRes(await api<Result>("/api/logsearch?" + qs.toString())); }
    catch (e) { setError((e as Error).message); setRes(null); }
    finally { setBusy(false); }
  };
  const nameOf = (ref: string) => list.find((d) => d.ext_id === ref)?.name ?? ref;

  return (
    <div className="flex flex-col gap-3">
      <form className="flex flex-wrap items-center gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); void run(); }}>
        <input type="search" aria-label="Search text" placeholder="Search the logs" value={q} onChange={(e: ChangeEvent<HTMLInputElement>) => setQ(e.target.value)} className="h-10 min-w-[200px] flex-1 rounded-lg border border-line bg-panel px-3 text-sm md:max-w-sm" />
        <select aria-label="Time range" value={since} onChange={(e: ChangeEvent<HTMLSelectElement>) => setSince(Number(e.target.value))} className="h-10 rounded-lg border border-line bg-panel px-2 text-sm">
          {RANGES.map(([v, l]) => <option key={v} value={v}>Last {l}</option>)}
        </select>
        <select aria-label="Level" value={level} onChange={(e: ChangeEvent<HTMLSelectElement>) => setLevel(e.target.value)} className="h-10 rounded-lg border border-line bg-panel px-2 text-sm">
          <option value="all">All levels</option><option value="warning">Warnings and errors</option><option value="error">Errors only</option>
        </select>
        <label className="flex items-center gap-1.5 text-sm"><input type="checkbox" checked={regex} onChange={(e: ChangeEvent<HTMLInputElement>) => setRegex(e.target.checked)} /> Regex</label>
        <button type="submit" disabled={busy} className="btn min-h-[40px] border-accent text-accent">{busy ? "Searching…" : "Search"}</button>
      </form>
      <details className="card p-3">
        <summary className="cursor-pointer text-sm font-semibold">Containers: {pick.size ? `${pick.size} selected` : "all running"}</summary>
        <div className="mt-2 grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-x-4 gap-y-1">
          {list.map((d) => (
            <label key={d.id} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={pick.has(d.ext_id ?? "")} onChange={() => toggle(d.ext_id ?? "")} /><span className="truncate">{d.name}</span></label>
          ))}
        </div>
        {pick.size ? <button type="button" className="btn mt-2" onClick={() => setPick(new Set())}>Clear selection</button> : null}
      </details>
      {error ? <div role="alert" className="card p-4 text-sm text-down-fg">{error}</div> : null}
      {res ? (
        <>
          <div className="text-xs text-muted" aria-live="polite">
            {res.total} matching line{res.total === 1 ? "" : "s"}{res.truncated ? ` (showing the newest ${res.lines.length})` : ""} in {Object.keys(res.containers).length} containers
            {Object.keys(res.errors).length ? ` · ${Object.keys(res.errors).length} could not be read: ${Object.entries(res.errors).slice(0, 3).map(([k, v]) => `${nameOf(k)} (${v})`).join(", ")}` : ""}
          </div>
          <div tabIndex={0} role="log" aria-label="Search results" className="card h-[55vh] overflow-auto bg-[rgb(var(--nav))] p-3 font-mono text-[12px] leading-5 text-[#d6e6ec]">
            {res.lines.length === 0 ? <div className="text-muted">No matching lines.</div> : null}
            {res.lines.map((l, i) => (
              <div key={i} className={`whitespace-pre-wrap break-all ${COLOR[l.level]}`}>
                <span className="text-muted">{new Date(l.ts * 1000).toLocaleTimeString()} </span><span className="font-bold text-accent">{nameOf(l.container)} </span>{l.line}
              </div>
            ))}
          </div>
        </>
      ) : null}
    </div>
  );
}
