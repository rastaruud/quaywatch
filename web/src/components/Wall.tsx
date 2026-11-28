import { useEffect, useState } from "react";
import { SEVERITY, worst, type Worst } from "../derive";
import type { Device, Overview } from "../types";
import { Wordmark } from "./ui";

const TONE: Record<Worst, string> = {
  down: "border-down-line bg-down-bg text-down-fg", warning: "border-warn-line bg-warn-bg text-warn-fg", unknown: "border-line bg-panel text-muted",
  paused: "border-paused-line bg-paused-bg text-paused-fg", up: "border-up-line bg-up-bg text-up-fg",
};
const WORD: Record<Worst, string> = { down: "Down", warning: "Warning", unknown: "Unknown", paused: "Paused", up: "OK" };
const MARK: Record<Worst, string> = { down: "✖", warning: "!", unknown: "?", paused: "❚❚", up: "✔" };

function message(d: Device): string {
  const bad = d.sensors.find((s) => s.enabled && s.status === "down") ?? d.sensors.find((s) => s.enabled && s.status === "warning");
  if (bad) return `${bad.name}: ${bad.message}`;
  const first = d.sensors.find((s) => s.enabled);
  return first?.message || `${d.sensors.length} sensor${d.sensors.length === 1 ? "" : "s"}`;
}

export function WallPage({ data }: { data: Overview }) {
  const [clock, setClock] = useState(() => new Date());
  useEffect(() => { const id = window.setInterval(() => setClock(new Date()), 1000); return () => window.clearInterval(id); }, []);
  useEffect(() => {
    const on = (e: KeyboardEvent) => { if (e.key === "Escape") window.location.hash = "#/"; };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  const devs = [...data.devices].sort((a, b) => SEVERITY[worst(a)] - SEVERITY[worst(b)] || a.name.localeCompare(b.name));
  const c = data.counts;
  return (
    <main className="flex min-h-screen flex-col bg-page p-4 md:p-6">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="m-0 text-xl font-bold"><Wordmark name={data.name} /></h1>
        {(["down", "warning", "up", "paused", "unknown"] as const).filter((k) => k === "up" || c[k]).map((k) => (
          <span key={k} className={`rounded-full border px-3 py-1 text-sm font-bold ${TONE[k]}`}>{c[k] ?? 0} {WORD[k]}</span>
        ))}
        <span className="flex-1" />
        <span className="text-2xl font-bold tabular-nums" aria-label="Time">{clock.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
        <button type="button" className="btn" onClick={() => void document.documentElement.requestFullscreen?.().catch(() => undefined)}>Full screen</button>
        <a className="btn" href="#/" title="Back (Esc)">Close</a>
      </div>
      {devs.length === 0 ? <p className="text-muted">Nothing monitored yet.</p> : (
        <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-3 p-0">
          {devs.map((d) => {
            const w = worst(d);
            return (
              <li key={d.id}>
                <a href={`#/device/${d.id}`} className={`flex h-full flex-col gap-1 rounded-xl border-2 p-3.5 ${TONE[w]}`}>
                  <span className="flex items-center gap-2 text-base font-bold"><span aria-hidden>{MARK[w]}</span><span className="truncate">{d.name}</span><span className="sr-only">{WORD[w]}</span></span>
                  {d.grp ? <span className="text-xs opacity-80">{d.grp}</span> : null}
                  <span className="line-clamp-2 text-[13px] opacity-90">{message(d)}</span>
                </a>
              </li>
            );
          })}
        </ul>
      )}
    </main>
  );
}
