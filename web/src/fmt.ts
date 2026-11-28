import type { Sensor } from "./types";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** A number with its unit, the way the sensors report it. */
export function fmtNum(value: number | null | undefined, unit: string): string {
  if (value == null) return "–";
  const v = value;
  if (unit === "%") return v.toFixed(1) + " %";
  if (unit === "ms") return (v < 10 ? v.toFixed(1) : String(Math.round(v))) + " ms";
  if (unit === "kB/s") return v >= 1024 ? (v / 1024).toFixed(2) + " MB/s" : v.toFixed(1) + " kB/s";
  if (unit === "running") return v + " running";
  if (unit === "°C") return v.toFixed(0) + " °C";
  if (unit === "days") return (Math.abs(v) < 10 ? v.toFixed(1) : String(Math.round(v))) + " days";
  return String(v);
}

export const isStatusSensor = (s: Sensor) => s.type === "docker_status" || s.type === "agent_status";

/** The big value of a sensor tile: "Running", "Update available", "12.3 %" ... */
export function tileValue(s: Sensor): string {
  if (!s.enabled) return "Paused";
  if (isStatusSensor(s)) return s.status === "up" ? (s.type === "agent_status" ? "Online" : "Running") : s.status === "unknown" ? "…" : cap(s.status);
  if (s.type === "docker_image") return s.status === "warning" ? "Update available" : s.status === "up" ? "Up to date" : "n/a";
  if (s.type === "heartbeat") return s.value == null ? "…" : s.status === "down" && /failure/.test(s.message || "") ? "Job failed" : s.value < 1 ? "just now" : Math.round(s.value) + " min ago";
  if (s.type === "agent_raid") return ({ up: "OK", warning: "Rebuilding", down: "Degraded" } as Record<string, string>)[s.status] || "…";
  if (s.type === "agent_smart") return ({ up: "Healthy", down: "FAILED" } as Record<string, string>)[s.status] || "…";
  if (s.type === "agent_services") return s.value == null ? "…" : s.value === 0 ? "None failed" : s.value + " failed";
  if (s.value == null) return s.status === "unknown" ? "…" : cap(s.status);
  return fmtNum(s.value, s.unit);
}

export const cap1 = cap;
