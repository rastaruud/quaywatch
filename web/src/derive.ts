import type { Device, Sensor } from "./types";

export type Kind = "down" | "warning" | "update";

export interface Issue {
  key: string;
  kind: Kind;
  device: Device;
  sensor: Sensor;
  since: number;             // unix seconds
  acked: boolean;
  dependents: string[];      // devices that use this one as their parent
}

export interface Group {
  name: string;
  /** True for a real compose stack (not the catch-all rows). */
  stack: boolean;
  up: number;
  total: number;
  worst: "down" | "warning" | "up";
}

/** Ids of everything a device depends on (older servers only send parent_id). */
export function parentsOf(d: { parent_id: number | null; parent_ids?: number[] }): number[] {
  return d.parent_ids?.length ? d.parent_ids : d.parent_id != null ? [d.parent_id] : [];
}

const RANK: Record<Kind, number> = { down: 0, warning: 1, update: 2 };

/** Everything that needs a human: down and warning sensors, plus available image updates. Muted (maintenance) devices are left out. */
export function buildIssues(devices: Device[], now: number): Issue[] {
  const children = new Map<number, string[]>();
  for (const d of devices) {
    for (const p of parentsOf(d)) children.set(p, [...(children.get(p) ?? []), d.name]);
  }
  const out: Issue[] = [];
  for (const d of devices) {
    if (d.maint) continue;
    for (const s of d.sensors) {
      if (!s.enabled) continue;
      let kind: Kind | null = null;
      if (s.type === "docker_image") {
        if (s.status === "warning") kind = "update";
      } else if (s.status === "down") kind = "down";
      else if (s.status === "warning") kind = "warning";
      if (!kind) continue;
      out.push({
        key: `${d.id}:${s.id}`,
        kind,
        device: d,
        sensor: s,
        since: s.since ?? s.last_check ?? now,
        acked: !!s.ack_ts || (!!s.snooze_until && s.snooze_until > now),
        dependents: kind === "down" ? children.get(d.id) ?? [] : [],
      });
    }
  }
  return out.sort((a, b) => Number(a.acked) - Number(b.acked) || RANK[a.kind] - RANK[b.kind] || a.since - b.since);
}

/** One row per compose stack (containers) plus one for agents and manual devices. */
export function buildGroups(devices: Device[]): Group[] {
  const map = new Map<string, Group>();
  for (const d of devices) {
    const name = d.grp ? d.grp : d.source === "docker" ? "Other containers" : "Devices and agents";
    const g = map.get(name) ?? { name, stack: !!d.grp, up: 0, total: 0, worst: "up" as const };
    for (const s of d.sensors) {
      if (!s.enabled) continue;
      g.total += 1;
      if (s.status === "up") g.up += 1;
      if (s.status === "down") g.worst = "down";
      else if (s.status === "warning" && g.worst === "up") g.worst = "warning";
    }
    map.set(name, g);
  }
  return [...map.values()].filter((g) => g.total > 0).sort((a, b) => a.name.localeCompare(b.name));
}

export function maintenanceCount(devices: Device[]): number {
  return devices.filter((d) => d.maint).length;
}

export function isContainer(d: Device): boolean {
  return d.source === "docker" && !!d.ext_id && !d.ext_id.startsWith("__host__");
}

const AVAILABILITY = ["docker_status", "agent_status", "ping", "http", "port", "docker_host"];

/** "qbittorrent" for the main availability sensor, "NAS / Volume 1" for any other sensor. */
export function issueTitle(i: Issue): string {
  const same = !i.sensor.name || i.sensor.name === i.device.name || AVAILABILITY.includes(i.sensor.type);
  return same ? i.device.name : `${i.device.name} / ${i.sensor.name}`;
}

export type Worst = "down" | "warning" | "unknown" | "paused" | "up";
export const SEVERITY: Record<Worst, number> = { down: 0, warning: 1, unknown: 2, paused: 3, up: 4 };

/** The worst state of a device's sensors (paused sensors count as paused, a device without sensors as unknown). */
export function worst(d: Device): Worst {
  const st = d.sensors.map((s) => (!s.enabled ? "paused" : s.status));
  for (const k of ["down", "warning", "unknown"] as const) if (st.includes(k)) return k;
  if (!st.length) return "unknown";
  return st.every((x) => x === "paused") ? "paused" : "up";
}
