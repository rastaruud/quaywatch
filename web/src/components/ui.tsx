import type { ReactNode } from "react";
import { useHistory } from "../hooks";
import type { Kind } from "../derive";

const PATHS = {
  home: "M3 11l9-8 9 8v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z",
  clock: "M12 8v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  logs: "M4 6h16M4 12h16M4 18h10",
  manage: "M4 6h16M4 12h16M4 18h16M8 3v6M16 9v6M10 15v6",
  agents: "M4 5h16v10H4zM8 19h8M12 15v4",
  wall: "M3 4h18v12H3zM8 20h8",
  map: "M5 5a2 2 0 1 0 0 .01M19 5a2 2 0 1 0 0 .01M12 19a2 2 0 1 0 0 .01M6.5 6.5L11 17M17.5 6.5L13 17",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12l2-1-2-3-2 1-2-1V6h-4v2l-2 1-2-1-2 3 2 1v2l-2 1 2 3 2-1 2 1v2h4v-2l2-1 2 1 2-3-2-1z",
  search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4",
  bell: "M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8M10 20a2 2 0 0 0 4 0",
  menu: "M4 7h16M4 12h16M4 17h16",
  x: "M15 9l-6 6M9 9l6 6M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0z",
  check: "M5 12l5 5 9-10",
  chevron: "M9 6l6 6-6 6",
  sun: "M12 4V2M12 22v-2M4 12H2M22 12h-2M5.6 5.6L4.2 4.2M19.8 19.8l-1.4-1.4M5.6 18.4l-1.4 1.4M19.8 4.2l-1.4 1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
  moon: "M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z",
  signout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 18, className = "" }: { name: IconName; size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={className}>
      <path d={PATHS[name]} />
    </svg>
  );
}

/** Name with the last part in the accent colour: "Quaywatch" -> Quay + watch, "MyMonitor" -> My + Monitor. */
export function Wordmark({ name, onNav = false }: { name: string; onNav?: boolean }) {
  const m = /^(.*?[a-z0-9])([A-Z].*)$/.exec(name) ?? /^(.{3,}?)(watch)$/i.exec(name);
  const accent = onNav ? "text-[#5CC6D8]" : "text-accent";
  return m ? (
    <span>
      {m[1]}
      <span className={accent}>{m[2]}</span>
    </span>
  ) : (
    <span>{name}</span>
  );
}

export const KIND: Record<Kind, { label: string; chip: string; text: string; stroke: string; bar: string }> = {
  down: { label: "Down", chip: "bg-down-bg text-down-fg", text: "text-down-fg", stroke: "stroke-down-solid", bar: "bg-down-solid" },
  warning: { label: "Warning", chip: "bg-warn-bg text-warn-fg", text: "text-warn-fg", stroke: "stroke-warn-solid", bar: "bg-warn-solid" },
  update: { label: "Update", chip: "bg-update-bg text-update-fg", text: "text-update-fg", stroke: "stroke-update-solid", bar: "bg-update-solid" },
};

export function Panel({ title, sub, children, id }: { title: string; sub?: string; children: ReactNode; id?: string }) {
  return (
    <section aria-labelledby={id} className="card min-w-0 p-5">
      <h2 id={id} className="m-0 text-[15px] font-bold">{title}</h2>
      {sub ? <div className="mb-3 mt-0.5 text-[13px] text-muted">{sub}</div> : <div className="mb-2" />}
      {children}
    </section>
  );
}

/** Last hour of one sensor as a small line; a flat line while there is no data. */
export function Spark({ sensorId, rev, kind }: { sensorId: number; rev: number; kind: Kind }) {
  const pts = useHistory(sensorId, rev);
  const ys = pts.map((p) => (p.v != null ? p.v : p.r));
  let d = "";
  if (ys.length >= 2) {
    const lo = Math.min(...ys);
    const hi = Math.max(...ys);
    const span = hi - lo || 1;
    d = ys.map((y, i) => `${((i / (ys.length - 1)) * 120).toFixed(1)},${(26 - ((y - lo) / span) * 24).toFixed(1)}`).join(" ");
  }
  return (
    <svg viewBox="0 0 120 28" preserveAspectRatio="none" className="h-7 w-full" aria-hidden="true">
      {d ? (
        <polyline points={d} fill="none" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" className={KIND[kind].stroke} vectorEffect="non-scaling-stroke" />
      ) : (
        <line x1="0" y1="14" x2="120" y2="14" strokeWidth={1.5} strokeDasharray="3 4" className="stroke-line" vectorEffect="non-scaling-stroke" />
      )}
    </svg>
  );
}
