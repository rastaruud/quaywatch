import { parentsOf } from "./derive";
import type { Device } from "./types";

export interface MapNode { device: Device; depth: number; x: number; y: number }
export interface MapEdge { from: number; to: number }
export interface MapLayout { nodes: MapNode[]; edges: MapEdge[]; standalone: Device[]; width: number; height: number }

export const NODE_W = 190;
export const NODE_H = 44;
const COL_GAP = 70;
const ROW_GAP = 14;
const STEP = NODE_H + ROW_GAP;
const PAD = 12;

/** Every parent -> child link whose parent exists. Links that lie on a loop are dropped (the server refuses loops, but old data could contain one). */
export function links(devices: Device[]): MapEdge[] {
  const byId = new Map(devices.map((d) => [d.id, d]));
  const up = new Map<number, number[]>(devices.map((d) => [d.id, parentsOf(d).filter((p) => p !== d.id && byId.has(p))]));
  const above = (from: number, target: number): boolean => {      // is `target` somewhere above `from`?
    const seen = new Set<number>(); const todo = [...(up.get(from) ?? [])];
    while (todo.length) {
      const c = todo.pop()!;
      if (c === target) return true;
      if (seen.has(c)) continue;
      seen.add(c);
      todo.push(...(up.get(c) ?? []));
    }
    return false;
  };
  const out: MapEdge[] = [];
  for (const d of devices) for (const p of up.get(d.id) ?? []) if (!above(p, d.id)) out.push({ from: p, to: d.id });
  return out;
}

/** Layered layout: the column is the longest chain of parents above a device, rows are ordered so that a device sits near the middle of its parents and its children. Devices with no links are returned apart. */
export function layout(devices: Device[]): MapLayout {
  const edges = links(devices);
  const ups = new Map<number, number[]>(); const downs = new Map<number, number[]>();
  for (const e of edges) { ups.set(e.to, [...(ups.get(e.to) ?? []), e.from]); downs.set(e.from, [...(downs.get(e.from) ?? []), e.to]); }
  const byId = new Map(devices.map((d) => [d.id, d]));
  const sortFn = (a: Device, b: Device) => a.name.localeCompare(b.name);
  const linked = devices.filter((d) => ups.has(d.id) || downs.has(d.id)).sort(sortFn);
  const standalone = devices.filter((d) => !ups.has(d.id) && !downs.has(d.id)).sort(sortFn);

  const depth = new Map<number, number>();
  const dep = (id: number): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    const v = (ups.get(id) ?? []).reduce((m, p) => Math.max(m, dep(p) + 1), 0);   // links() removed loops, so this ends
    depth.set(id, v);
    return v;
  };
  for (const d of linked) dep(d.id);
  const cols: Device[][] = [];
  for (const d of linked) { const c = depth.get(d.id)!; (cols[c] ??= []).push(d); }
  const y = new Map<number, number>();
  cols.forEach((col) => col.forEach((d, i) => y.set(d.id, i * STEP)));

  /** Move a column's devices as near as possible to the row `want` gives them: ordered by that wish, never overlapping. */
  const settle = (col: Device[], want: (d: Device) => number) => {
    const order = col.map((d) => ({ d, w: want(d) })).sort((a, b) => a.w - b.w || sortFn(a.d, b.d));
    let floor = -Infinity;
    for (const { d, w } of order) { const v = Math.max(w, floor); y.set(d.id, v); floor = v + STEP; }
  };
  const mean = (ids: number[], fallback: number) => (ids.length ? ids.reduce((s, i) => s + (y.get(i) ?? 0), 0) / ids.length : fallback);
  for (let round = 0; round < 3; round++) {
    for (let c = 1; c < cols.length; c++) settle(cols[c], (d) => mean(ups.get(d.id) ?? [], y.get(d.id)!));
    for (let c = cols.length - 2; c >= 0; c--) settle(cols[c], (d) => mean(downs.get(d.id) ?? [], y.get(d.id)!));
  }
  let top = Infinity; let bottom = 0;
  for (const d of linked) { top = Math.min(top, y.get(d.id)!); bottom = Math.max(bottom, y.get(d.id)!); }
  if (!linked.length) top = 0;
  const nodes: MapNode[] = linked.map((d) => ({ device: byId.get(d.id)!, depth: depth.get(d.id)!, x: depth.get(d.id)! * (NODE_W + COL_GAP) + PAD, y: y.get(d.id)! - top + PAD }));
  return { nodes, edges, standalone, width: Math.max(cols.length, 1) * (NODE_W + COL_GAP) - COL_GAP + 2 * PAD, height: bottom - top + NODE_H + 2 * PAD };
}
