import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { api } from "../api";
import { ago } from "../time";
import type { EventRow } from "../types";
import { AuditPanel } from "./Audit";
import { Icon } from "./ui";

type State = "" | "down" | "warning" | "up";
const CHIP: Record<string, string> = {
  down: "bg-down-bg text-down-fg", warning: "bg-warn-bg text-warn-fg", up: "bg-up-bg text-up-fg",
};
const LABEL: Record<string, string> = { down: "Down", warning: "Warning", up: "Back up", unknown: "Unknown" };

function Chip({ s }: { s: string }) {
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-bold ${CHIP[s] ?? "bg-page text-muted"}`}>{LABEL[s] ?? s}</span>;
}

const dayKey = (ts: number) => new Date(ts * 1000).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export function EventsPage({ rev, now, admin }: { rev: number; now: number; admin: boolean }) {
  const [tab, setTab] = useState<"events" | "audit">("events");
  const [rows, setRows] = useState<EventRow[] | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [state, setState] = useState<State>("");
  const [limit, setLimit] = useState(200);
  const last = useRef(0);

  // reload on filter change (debounced) and when the server signals a change (at most every 3 s)
  useEffect(() => {
    const wait = Math.max(q ? 300 : 0, last.current + 3000 - Date.now());
    const id = window.setTimeout(() => {
      last.current = Date.now();
      const qs = new URLSearchParams({ limit: String(limit) });
      if (q.trim()) qs.set("q", q.trim());
      if (state) qs.set("state", state);
      api<EventRow[]>("/api/events?" + qs.toString()).then((r) => { setRows(r); setError(""); }).catch((e: Error) => setError(e.message));
    }, Math.max(0, wait));
    return () => window.clearTimeout(id);
  }, [q, state, limit, rev]);

  const groups: { day: string; items: EventRow[] }[] = [];
  for (const r of rows ?? []) {
    const d = dayKey(r.ts);
    if (!groups.length || groups[groups.length - 1].day !== d) groups.push({ day: d, items: [] });
    groups[groups.length - 1].items.push(r);
  }

  if (tab === "audit") return <div className="flex flex-col gap-4"><Tabs tab={tab} set={setTab} admin={admin} /><AuditPanel rev={rev} /></div>;
  return (
    <div className="flex flex-col gap-4">
      <Tabs tab={tab} set={setTab} admin={admin} />
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[200px] flex-1 md:max-w-sm">
          <Icon name="search" size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
          <input type="search" aria-label="Search events" placeholder="Search device, sensor or message" value={q} onChange={(e: ChangeEvent<HTMLInputElement>) => setQ(e.target.value)}
            className="h-10 w-full rounded-lg border border-line bg-panel pl-9 pr-3 text-sm" />
        </div>
        <div role="group" aria-label="Filter by state" className="flex gap-1.5">
          {([["", "All"], ["down", "Down"], ["warning", "Warning"], ["up", "Back up"]] as [State, string][]).map(([v, l]) => (
            <button key={v} type="button" aria-pressed={state === v} onClick={() => setState(v)}
              className={`btn min-h-[40px] ${state === v ? "border-accent bg-accent/10 text-accent" : ""}`}>{l}</button>
          ))}
        </div>
      </div>

      {error ? <div role="alert" className="card p-4 text-sm text-down-fg">{error}</div> : null}
      {rows === null && !error ? <div role="status" className="text-sm text-muted">Loading…</div> : null}
      {rows && rows.length === 0 ? <div className="card p-6 text-center text-sm text-muted">No events{q || state ? " match these filters" : " yet"}.</div> : null}

      {groups.map((g) => (
        <section key={g.day} aria-label={g.day} className="card overflow-hidden">
          <h2 className="m-0 border-b border-line bg-page/60 px-4 py-2 text-[13px] font-bold text-muted">{g.day}</h2>
          <ul className="m-0 list-none p-0">
            {g.items.map((r) => (
              <li key={r.id} className="flex flex-col gap-1 border-b border-line px-4 py-3 last:border-b-0 md:flex-row md:items-center md:gap-4">
                <div className="flex items-center gap-2 md:w-52 md:shrink-0">
                  <Chip s={r.new} />
                  <span className="text-xs text-muted" title={clock(r.ts)}>{clock(r.ts)} · {ago(r.ts, now)}</span>
                </div>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-semibold">{r.device_name}{r.sensor_name && r.sensor_name !== r.device_name ? <span className="font-normal text-muted"> / {r.sensor_name}</span> : null}</div>
                  {r.message ? <div className="break-words text-[13px] text-muted">{r.message}</div> : null}
                </div>
                {r.old ? <div className="text-xs text-muted md:shrink-0">was <Chip s={r.old} /></div> : null}
              </li>
            ))}
          </ul>
        </section>
      ))}

      {rows && rows.length >= limit && limit < 1000 ? (
        <button type="button" className="btn self-center" onClick={() => setLimit((l) => Math.min(1000, l + 300))}>Show older events</button>
      ) : null}
    </div>
  );
}

function Tabs({ tab, set, admin }: { tab: "events" | "audit"; set: (t: "events" | "audit") => void; admin: boolean }) {
  if (!admin) return null;
  return (
    <div role="group" aria-label="View" className="flex gap-1.5">
      {([["events", "State changes"], ["audit", "Audit log"]] as const).map(([k, l]) => (
        <button key={k} type="button" aria-pressed={tab === k} onClick={() => set(k)} className={`btn min-h-[40px] ${tab === k ? "border-accent bg-accent/10 text-accent" : ""}`}>{l}</button>
      ))}
    </div>
  );
}
