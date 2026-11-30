import { useMemo } from "react";
import { worst, type Worst } from "../derive";
import { layout, NODE_H, NODE_W, type MapNode } from "../mapLayout";
import type { Device, Overview } from "../types";

const FILL: Record<Worst, string> = { down: "fill-down-bg stroke-down-solid", warning: "fill-warn-bg stroke-warn-solid", unknown: "fill-panel stroke-line", paused: "fill-panel stroke-paused-solid", up: "fill-panel stroke-up-solid" };
const WORD: Record<Worst, string> = { down: "down", warning: "warning", unknown: "unknown", paused: "paused", up: "ok" };
const DOT: Record<Worst, string> = { down: "fill-down-solid", warning: "fill-warn-solid", unknown: "fill-muted", paused: "fill-paused-solid", up: "fill-up-solid" };
const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function Node({ n }: { n: MapNode }) {
  const w = worst(n.device);
  return (
    <a href={`#/device/${n.device.id}`} aria-label={`${n.device.name}, ${WORD[w]}`}>
      <g transform={`translate(${n.x} ${n.y})`}>
        <title>{`${n.device.name} (${WORD[w]})`}</title>
        <rect width={NODE_W} height={NODE_H} rx={8} strokeWidth={w === "up" ? 1.5 : 2.5} className={FILL[w]} />
        <circle cx={16} cy={NODE_H / 2} r={5} className={DOT[w]} />
        <text x={30} y={NODE_H / 2 - 2} className="fill-ink text-[13px] font-semibold">{clip(n.device.name, 22)}</text>
        <text x={30} y={NODE_H / 2 + 13} className="fill-muted text-[11px]">{clip([n.device.grp, WORD[w]].filter(Boolean).join(" · "), 28)}</text>
      </g>
    </a>
  );
}

function Tree({ devices, root, kids }: { devices: Map<number, Device>; root: Device; kids: Map<number, Device[]> }) {
  const ch = kids.get(root.id) ?? [];
  const w = worst(root);
  return (
    <li><a className="text-accent underline" href={`#/device/${root.id}`}>{root.name}</a> <span className="text-muted">({WORD[w]})</span>
      {ch.length ? <ul className="m-0 mt-1 list-disc pl-5">{ch.map((c) => <Tree key={c.id} devices={devices} root={c} kids={kids} />)}</ul> : null}
    </li>
  );
}

/** Which devices depend on which (set with "depends on" in the device settings). When a device is down, everything to its right is affected. */
export function MapPage({ data }: { data: Overview }) {
  const L = useMemo(() => layout(data.devices), [data.devices]);
  const kids = useMemo(() => {
    const m = new Map<number, Device[]>();
    const ids = new Set(L.nodes.map((n) => n.device.id));
    for (const e of L.edges) { const c = data.devices.find((d) => d.id === e.to); if (c && ids.has(e.to)) m.set(e.from, [...(m.get(e.from) ?? []), c]); }
    return m;
  }, [L, data.devices]);
  const byId = useMemo(() => new Map(data.devices.map((d) => [d.id, d])), [data.devices]);
  const pos = new Map(L.nodes.map((n) => [n.device.id, n]));
  const roots = L.nodes.filter((n) => n.depth === 0).map((n) => n.device);
  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 text-sm text-muted">Arrows point from a device to the devices that depend on it: if the left one is down, the ones on its right are affected, and their alerts are held back. A device can depend on several others; it is affected when any of them is down. Set <b>depends on</b> in a device’s settings.</p>
      {L.nodes.length === 0 ? (
        <div className="card p-4 text-sm">No dependencies are set yet. Open a device, choose <b>Edit</b> and pick what it depends on, for example the VPN container for a download client.</div>
      ) : (
        <>
          <div className="card overflow-x-auto p-2">
            <svg role="group" aria-label={`Dependency map with ${L.nodes.length} devices`} width={L.width} height={L.height} viewBox={`0 0 ${L.width} ${L.height}`} className="block max-w-none">
              <defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" className="fill-muted" /></marker></defs>
              {L.edges.map((e) => {
                const a = pos.get(e.from)!; const b = pos.get(e.to)!;
                const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2, x2 = b.x, y2 = b.y + NODE_H / 2, mx = (x1 + x2) / 2;
                return <path key={`${e.from}-${e.to}`} d={`M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2 - 2} ${y2}`} fill="none" strokeWidth={1.5} className="stroke-muted" markerEnd="url(#arr)" />;
              })}
              {L.nodes.map((n) => <Node key={n.device.id} n={n} />)}
            </svg>
          </div>
          <details className="card p-3 text-sm">
            <summary className="cursor-pointer font-semibold">Show as a list</summary>
            <ul className="m-0 mt-2 flex list-none flex-col gap-2 p-0">{roots.map((r) => <Tree key={r.id} devices={byId} root={r} kids={kids} />)}</ul>
          </details>
        </>
      )}
      {L.standalone.length ? (
        <details className="card p-3 text-sm">
          <summary className="cursor-pointer font-semibold">{L.standalone.length} device{L.standalone.length === 1 ? "" : "s"} without dependencies</summary>
          <ul className="m-0 mt-2 flex list-none flex-wrap gap-x-4 gap-y-1 p-0">{L.standalone.map((d) => <li key={d.id}><a className="text-accent underline" href={`#/device/${d.id}`}>{d.name}</a></li>)}</ul>
        </details>
      ) : null}
    </div>
  );
}
