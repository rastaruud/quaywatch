import { useEffect, useState } from "react";
import { api } from "../api";
import { Panel } from "./ui";

interface Row { name: string; now?: number | null; avg?: number | null; unit?: string; days?: number; image?: string; ref?: string; device_id?: number }
const TABS: [string, string][] = [["cpu", "CPU"], ["mem", "Memory"], ["net", "Network"], ["age", "Oldest images"]];
const fmt = (v: number | null | undefined, unit = "") => (v === null || v === undefined ? "–" : `${v.toFixed(v >= 100 ? 0 : 1)} ${unit}`.trim());

/** The containers that use the most CPU, memory or network right now (and on average over 7 days), or run the oldest images. */
export function TopList({ rev }: { rev: number }) {
  const [metric, setMetric] = useState("cpu");
  const [rows, setRows] = useState<Row[] | null>(null);
  useEffect(() => {
    let live = true;
    api<{ rows: Row[] }>(`/api/top?metric=${metric}&limit=8`).then((r) => { if (live) setRows(r.rows); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [metric, metric === "age" ? 0 : Math.floor(rev / 3)]);
  const age = metric === "age";
  return (
    <Panel id="top-h" sizeKey="top" title="Busiest containers" sub={age ? "by image age" : "now and 7-day average"}>
      <div role="group" aria-label="What to rank by" className="mb-2 flex flex-wrap gap-1.5">
        {TABS.map(([k, l]) => (
          <button key={k} type="button" aria-pressed={metric === k} onClick={() => { setRows(null); setMetric(k); }}
            className={`min-h-[32px] rounded-full border px-3 text-xs font-semibold ${metric === k ? "border-accent text-accent" : "border-line text-muted hover:text-ink"}`}>{l}</button>
        ))}
      </div>
      {rows === null ? <div className="text-sm text-muted">Loading…</div> : rows.length === 0 ? <div className="text-sm text-muted">{age ? "No running containers found." : "No measurements yet. Add CPU, memory or network sensors to containers."}</div> : (
        <table className="w-full text-sm">
          <caption className="sr-only">Top containers by {TABS.find(([k]) => k === metric)?.[1]}</caption>
          <thead><tr className="text-left text-xs text-muted"><th scope="col" className="py-1 font-semibold">Container</th><th scope="col" className="py-1 text-right font-semibold">{age ? "Age" : "Now"}</th>{age ? null : <th scope="col" className="py-1 text-right font-semibold">7 days</th>}</tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={`${r.ref ?? r.device_id}-${i}`} className="border-t border-line">
                <td className="min-w-0 max-w-[200px] truncate py-1.5" title={r.image || r.name}>{r.device_id ? <a className="hover:text-accent hover:underline" href={`#/device/${r.device_id}`}>{r.name}</a> : r.name}</td>
                <td className="py-1.5 text-right tabular-nums">{age ? `${r.days} d` : fmt(r.now, r.unit)}</td>
                {age ? null : <td className="py-1.5 text-right tabular-nums text-muted">{fmt(r.avg, r.unit)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}
