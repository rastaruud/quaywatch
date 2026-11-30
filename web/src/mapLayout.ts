import type { Device } from "./types";

export interface MapNode { device: Device; depth: number; x: number; y: number }
export interface MapEdge { from: number; to: number }
export interface MapLayout { nodes: MapNode[]; edges: MapEdge[]; standalone: Device[]; width: number; height: number }

export const NODE_W = 190;
export const NODE_H = 44;
const COL_GAP = 70;
const ROW_GAP = 14;
const PAD = 12;

/** The parent of a device only counts when it exists and the chain does not lead back to the device itself. */
function validParent(d: Device, byId: Map<number, Device>): number | null {
  let pid = d.parent_id ?? null;
  if (pid === null || !byId.has(pid) || pid === d.id) return null;
  for (let cur: number | null | undefined = pid, i = 0; cur != null && i < 50; i++) {
    if (cur === d.id) return null;                       // loop: treat as a root
    cur = byId.get(cur)?.parent_id;
  }
  return pid;
}

/** Tidy tree: depth is the column, leaves get consecutive rows, a parent sits in the middle of its children. Devices with no links are returned apart. */
export function layout(devices: Device[]): MapLayout {
  const byId = new Map(devices.map((d) => [d.id, d]));
  const parent = new Map<number, number | null>(devices.map((d) => [d.id, validParent(d, byId)]));
  const kids = new Map<number, Device[]>();
  for (const d of devices) { const p = parent.get(d.id); if (p != null) kids.set(p, [...(kids.get(p) ?? []), d]); }
  const sortFn = (a: Device, b: Device) => a.name.localeCompare(b.name);
  const roots = devices.filter((d) => parent.get(d.id) == null && kids.has(d.id)).sort(sortFn);
  const standalone = devices.filter((d) => parent.get(d.id) == null && !kids.has(d.id)).sort(sortFn);
  const nodes: MapNode[] = [];
  const edges: MapEdge[] = [];
  let row = 0;
  let maxDepth = 0;
  const place = (d: Device, depth: number): number => {
    maxDepth = Math.max(maxDepth, depth);
    const ch = (kids.get(d.id) ?? []).slice().sort(sortFn);
    let y: number;
    if (!ch.length) { y = row * (NODE_H + ROW_GAP); row++; }
    else {
      const ys = ch.map((c) => { edges.push({ from: d.id, to: c.id }); return place(c, depth + 1); });
      y = (ys[0] + ys[ys.length - 1]) / 2;
    }
    nodes.push({ device: d, depth, x: depth * (NODE_W + COL_GAP), y });
    return y;
  };
  for (const r of roots) { place(r, 0); row += 0.4; }               // a little air between separate trees
  const rows = Math.max(row, 1);
  return { nodes: nodes.map((n) => ({ ...n, x: n.x + PAD, y: n.y + PAD })), edges, standalone, width: (maxDepth + 1) * (NODE_W + COL_GAP) - COL_GAP + 2 * PAD,
           height: rows * (NODE_H + ROW_GAP) + PAD };
}
