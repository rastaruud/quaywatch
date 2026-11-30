import type { Device, Role } from "./types";

export interface Item { id: string; kind: string; label: string; sub: string; href?: string; run?: "light" | "dark" | "auto" }
const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

const PAGES: [string, string, Role][] = [
  ["Overview", "#/", "viewer"], ["Events", "#/events", "viewer"], ["Logs", "#/logs", "operator"], ["Manage", "#/manage", "operator"],
  ["Dependency map", "#/map", "viewer"], ["Agents", "#/agents", "admin"], ["Wall display", "#/wall", "viewer"], ["My account and security", "#/account", "viewer"],
];
const SETTINGS: [string, string][] = [
  ["security", "Security"], ["sso", "Single sign-on"], ["users", "Users"], ["mail", "E-mail"], ["maintenance", "Maintenance"], ["notifications", "Notifications"],
  ["keys", "API keys"], ["status", "Status page"], ["hooks", "Webhooks"], ["backup", "Backup & import"], ["hosts", "Docker hosts"], ["general", "General"],
];

/** Everything the palette can jump to, limited to what the role may open. */
export function buildItems(devices: Device[], role: Role): Item[] {
  const out: Item[] = [];
  for (const [label, href, need] of PAGES) if (RANK[role] >= RANK[need]) out.push({ id: `p${href}`, kind: "Page", label, sub: "", href });
  if (role === "admin") for (const [k, label] of SETTINGS) out.push({ id: `s${k}`, kind: "Settings", label: `Settings › ${label}`, sub: "", href: `#/settings/${k}` });
  out.push({ id: "t-light", kind: "Action", label: "Switch to light theme", sub: "", run: "light" }, { id: "t-dark", kind: "Action", label: "Switch to dark theme", sub: "", run: "dark" },
    { id: "t-auto", kind: "Action", label: "Theme follows the system", sub: "", run: "auto" });
  const stacks = new Set<string>();
  for (const d of devices) {
    if (d.source === "docker" && d.grp) stacks.add(d.grp);
    out.push({ id: `d${d.id}`, kind: d.source === "docker" ? "Container" : "Device", label: d.name, sub: [d.grp, d.host_name || d.host].filter(Boolean).join(" · "), href: `#/device/${d.id}` });
    for (const s of d.sensors) out.push({ id: `x${s.id}`, kind: "Sensor", label: `${d.name} › ${s.name}`, sub: s.enabled ? s.status : "paused", href: `#/sensor/${s.id}` });
  }
  if (RANK[role] >= 1) for (const g of [...stacks].sort()) out.push({ id: `g${g}`, kind: "Stack", label: g, sub: "start, stop, restart", href: `#/manage?stack=${encodeURIComponent(g)}` });
  return out;
}

/** Items that contain every word of the query; names that start with it first. Empty query: the pages. */
export function rank(items: Item[], query: string, limit = 12): Item[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return items.filter((i) => i.kind === "Page" || i.kind === "Settings").slice(0, limit);
  const scored: [number, Item][] = [];
  for (const it of items) {
    const hay = `${it.label} ${it.sub} ${it.kind}`.toLowerCase();
    if (!words.every((w) => hay.includes(w))) continue;
    const name = it.label.toLowerCase();
    let sc = 0;
    for (const w of words) sc += name.startsWith(w) ? 3 : name.split(/[\s›/·-]+/).some((p) => p.startsWith(w)) ? 2 : name.includes(w) ? 1 : 0;
    scored.push([sc, it]);
  }
  return scored.sort((a, b) => b[0] - a[0] || a[1].label.localeCompare(b[1].label)).slice(0, limit).map((x) => x[1]);
}
