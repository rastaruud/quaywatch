import { useMemo, useState } from "react";
import { fmtNum } from "../fmt";
import type { History, HistoryPoint, Sensor } from "../types";

const W = 800;
const H = 260;
const PAD = { l: 56, r: 12, t: 14, b: 28 };
const LONG = ["7d", "30d", "90d", "365d"];

/** Line graph of one sensor (two lines for network: in and out). Drawn as SVG so it scales and can be read by a screen reader. */
export function Chart({ hist: raw, sensor, against }: { hist: History; sensor: Pick<Sensor, "name" | "unit" | "warn" | "crit">; against?: { points: HistoryPoint[]; offset: number; label: string } }) {
  const [hover, setHover] = useState<number | null>(null);
  const to = Number.isFinite(raw.to) ? raw.to : Math.floor(Date.now() / 1000);
  const hist: History = { ...raw, to, from: Number.isFinite(raw.from) ? raw.from : to - 3600, bucket: raw.bucket > 0 ? raw.bucket : 60 };
  const pts = hist.points ?? [];
  const two = pts.some((p) => p.v2 != null);
  const inV = (p: HistoryPoint) => (two ? Math.max((p.v ?? 0) - (p.v2 ?? 0), 0) : (p.v as number));
  const outV = (p: HistoryPoint) => p.v2 ?? 0;
  const span = Math.max(hist.to - hist.from, 1);
  const X = (t: number) => PAD.l + ((t - hist.from) / span) * (W - PAD.l - PAD.r);
  const values = pts.filter((p) => p.v != null).flatMap((p) => (two ? [inV(p), outV(p)] : [p.v as number]));
  const refPts = (against?.points ?? []).filter((p) => p.v != null);
  const ymax = Math.max(...values, ...refPts.map((p) => p.v as number), sensor.crit ?? 0, sensor.warn ?? 0, 1) * 1.1;
  const Y = (v: number) => H - PAD.b - (v / ymax) * (H - PAD.t - PAD.b);
  const bw = Math.max(2, (hist.bucket / span) * (W - PAD.l - PAD.r));

  const line = (get: (p: HistoryPoint) => number, series: HistoryPoint[] = pts, shift = 0) => {
    let d = "";
    let prev: number | null = null;
    for (const p of series) {
      if (p.v == null) { prev = null; continue; }
      const x = X(p.t + shift) + bw / 2;
      const y = Y(get(p));
      if (prev != null && p.t - prev > hist.bucket * 3) prev = null;
      d += `${prev == null ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)} `;
      prev = p.t;
    }
    return d;
  };
  const points = useMemo(() => pts.filter((p) => p.v != null), [pts]);
  const xTicks = Array.from({ length: 6 }, (_, i) => hist.from + (span / 5) * i);
  const label = (t: number) => (LONG.includes(hist.range) ? new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" }) : new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
  const f = (v: number) => fmtNum(v, sensor.unit);
  const hp = hover != null ? points[hover] : null;
  const refAt = hp && against ? refPts.reduce<HistoryPoint | null>((b, p) => (!b || Math.abs(p.t + against.offset - hp.t) < Math.abs(b.t + against.offset - hp.t) ? p : b), null) : null;
  const refNear = refAt && hp && Math.abs(refAt.t + (against?.offset ?? 0) - hp.t) <= hist.bucket * 2 ? refAt : null;
  const latest = points.length ? points[points.length - 1] : null;
  const summary = points.length
    ? `${sensor.name}, ${hist.range}: latest ${two ? `in ${f(inV(points[points.length - 1]))}, out ${f(outV(points[points.length - 1]))}` : f(latest!.v as number)}, minimum ${f(Math.min(...values))}, maximum ${f(Math.max(...values))}.`
    : `${sensor.name}: no data in this range yet.`;

  const move = (e: { clientX: number; currentTarget: Element }) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * W;
    let best = -1;
    let dist = 1e9;
    points.forEach((p, i) => { const d = Math.abs(X(p.t) + bw / 2 - x); if (d < dist) { dist = d; best = i; } });
    setHover(best >= 0 && dist < 40 ? best : null);
  };

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={summary} className="block h-auto w-full" onPointerMove={move} onPointerLeave={() => setHover(null)}>
        {Array.from({ length: 5 }, (_, i) => {
          const v = (ymax / 4) * i;
          return (<g key={i}><line x1={PAD.l} x2={W - PAD.r} y1={Y(v)} y2={Y(v)} className="stroke-line" /><text x={PAD.l - 6} y={Y(v) + 4} textAnchor="end" className="fill-muted text-[11px]">{v >= 100 ? v.toFixed(0) : v.toFixed(1)}</text></g>);
        })}
        {xTicks.map((t, i) => <text key={i} x={X(t) + (i === 0 ? -4 : i === 5 ? 4 : 0)} y={H - 8} textAnchor={i === 0 ? "start" : i === 5 ? "end" : "middle"} className="fill-muted text-[11px]">{label(t)}</text>)}
        {pts.filter((p) => p.r > 0).map((p) => <rect key={p.t} x={X(p.t)} y={PAD.t} width={bw} height={H - PAD.t - PAD.b} className={p.r === 2 ? "fill-down-solid/25" : "fill-warn-solid/25"} />)}
        {sensor.warn != null ? <line x1={PAD.l} x2={W - PAD.r} y1={Y(sensor.warn)} y2={Y(sensor.warn)} strokeDasharray="5 4" className="stroke-warn-solid" /> : null}
        {sensor.crit != null ? <line x1={PAD.l} x2={W - PAD.r} y1={Y(sensor.crit)} y2={Y(sensor.crit)} strokeDasharray="5 4" className="stroke-down-solid" /> : null}
        <path d={line(two ? inV : (p) => p.v as number)} fill="none" strokeWidth={2} className="stroke-accent" />
        {against && refPts.length ? <path d={line((p) => p.v as number, refPts, against.offset)} fill="none" strokeWidth={2} strokeDasharray="6 4" className="stroke-muted" /> : null}
        {two ? <path d={line(outV)} fill="none" strokeWidth={2} strokeDasharray="1 0" className="stroke-update-solid" /> : null}
        {hp ? <line x1={X(hp.t) + bw / 2} x2={X(hp.t) + bw / 2} y1={PAD.t} y2={H - PAD.b} className="stroke-muted" strokeDasharray="2 3" /> : null}
        {!pts.length ? <text x={W / 2} y={H / 2} textAnchor="middle" className="fill-muted text-[13px]">No data in this range yet</text> : null}
      </svg>
      {hp ? (
        <div role="status" className="pointer-events-none absolute left-2 top-1 rounded-md border border-line bg-panel px-2 py-1 text-xs shadow">
          {new Date(hp.t * 1000).toLocaleString()} · {two ? `in ${f(inV(hp))} · out ${f(outV(hp))}` : f(hp.v as number)}{refNear && against ? ` · ${against.label}: ${f(refNear.v as number)}` : ""}
        </div>
      ) : null}
      {against ? <div className="mt-1 flex gap-4 text-xs text-muted"><span><i className="mr-1 inline-block h-0.5 w-4 bg-accent align-middle" />now</span><span><i className="mr-1 inline-block w-4 border-t-2 border-dashed border-muted align-middle" />{against.label}{refPts.length ? "" : " (no data)"}</span></div> : null}
      {two ? <div className="mt-1 flex gap-4 text-xs text-muted"><span><i className="mr-1 inline-block h-0.5 w-4 bg-accent align-middle" />in</span><span><i className="mr-1 inline-block h-0.5 w-4 bg-update-solid align-middle" />out</span></div> : null}
    </div>
  );
}
