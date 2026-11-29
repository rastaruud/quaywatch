import { DeviceForm } from "./Forms";
import { useMemo, useState, type ChangeEvent } from "react";
import { api } from "../api";
import { SEVERITY, isContainer, worst, type Worst } from "../derive";
import { useMyPrefs } from "../hooks";
import type { Device, Role, SavedView } from "../types";

type Notify = (msg: string, tone: "ok" | "err") => void;
type SortKey = "name" | "status" | "stack" | "host";

const DOT: Record<Worst, string> = { down: "bg-down-solid", warning: "bg-warn-solid", unknown: "bg-muted", paused: "bg-paused-solid", up: "bg-up-solid" };
const WORD: Record<Worst, string> = { down: "Down", warning: "Warning", unknown: "Unknown", paused: "Paused", up: "OK" };

interface Action { id: string; label: string; ask?: string; danger?: boolean; admin?: boolean }
const ACTIONS: Action[] = [
  { id: "pause", label: "Pause monitoring" },
  { id: "resume", label: "Resume monitoring" },
  { id: "mute", label: "Mute alerts for …", ask: "Minutes (1–43200)" },
  { id: "unmute", label: "Unmute alerts" },
  { id: "tag_add", label: "Add tag …", ask: "Tag" },
  { id: "tag_remove", label: "Remove tag …", ask: "Tag" },
  { id: "public", label: "Show on status page" },
  { id: "unpublic", label: "Hide from status page" },
  { id: "autorestart_on", label: "Auto-restart on" },
  { id: "autorestart_off", label: "Auto-restart off" },
  { id: "update_at", label: "Set auto-update time …", ask: "Time like 03:30, or the word window (empty = off)" },
  { id: "delete", label: "Delete …", ask: "", danger: true, admin: true },
];

/** "#/manage?stack=media" -> "media" (used by the stack rows on the overview). */
function stackFromHash(): string {
  const m = /[?&]stack=([^&]*)/.exec(window.location.hash);
  return m ? decodeURIComponent(m[1]) : "";
}

export function ManagePage({ devices, role, notify, reload }: { devices: Device[]; role: Role; notify: Notify; reload: () => void }) {
  const [adding, setAdding] = useState(false);
  const { prefs, save: savePrefs } = useMyPrefs();
  const views = prefs.views ?? [];
  const [naming, setNaming] = useState(false);
  const [viewName, setViewName] = useState("");
  const [q, setQ] = useState("");
  const [stack, setStack] = useState(() => stackFromHash());
  const [onlyMaint, setOnlyMaint] = useState(false);
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "status", dir: 1 });
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [action, setAction] = useState("");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [stackBusy, setStackBusy] = useState("");

  const stacks = useMemo(() => [...new Set(devices.map((d) => d.grp).filter((g): g is string => !!g))].sort(), [devices]);
  const rows = useMemo(() => {
    const f = q.trim().toLowerCase();
    const list = devices.filter((d) => (!stack || d.grp === stack) && (!onlyMaint || !!d.maint) && (!f || `${d.name} ${d.tags ?? ""} ${d.grp ?? ""} ${d.host_name ?? ""}`.toLowerCase().includes(f)));
    const val = (d: Device) => sort.key === "status" ? SEVERITY[worst(d)] : sort.key === "name" ? d.name.toLowerCase() : sort.key === "stack" ? (d.grp ?? "~").toLowerCase() : (d.host_name ?? "").toLowerCase();
    return [...list].sort((a, b) => (val(a) < val(b) ? -1 : val(a) > val(b) ? 1 : a.name.localeCompare(b.name)) * sort.dir);
  }, [devices, q, stack, onlyMaint, sort]);

  const applyView = (v: SavedView) => { setQ(v.q); setStack(v.stack); setOnlyMaint(v.maint); setSort({ key: v.key, dir: v.dir }); };
  const saveView = async () => {
    const name = viewName.trim();
    if (!name) return;
    const v: SavedView = { name, q: q.trim(), stack, maint: onlyMaint, key: sort.key, dir: sort.dir };
    const next = [...views.filter((x) => x.name.toLowerCase() !== name.toLowerCase()), v].slice(-10);
    try { await savePrefs({ views: next }); setNaming(false); setViewName(""); notify(`View “${name}” saved`, "ok"); } catch { notify("Could not save the view", "err"); }
  };
  const dropView = async (name: string) => { try { await savePrefs({ views: views.filter((x) => x.name !== name) }); } catch { notify("Could not remove the view", "err"); } };

  const visibleIds = rows.map((d) => d.id);
  const allOn = visibleIds.length > 0 && visibleIds.every((i) => sel.has(i));
  const toggle = (id: number) => setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const toggleAll = () => setSel(allOn ? new Set() : new Set(visibleIds));
  const head = (key: SortKey, label: string) => (
    <th scope="col" aria-sort={sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"} className="px-3 py-2 text-left">
      <button type="button" className="min-h-[28px] px-1 font-bold hover:text-accent" onClick={() => setSort((s) => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : 1 }))}>
        {label}{sort.key === key ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
      </button>
    </th>
  );

  const act = ACTIONS.find((a) => a.id === action);
  const chosen = devices.filter((d) => sel.has(d.id));
  const run = async () => {
    if (!act || !chosen.length) return;
    if (act.ask !== undefined && act.ask !== "" && act.id !== "update_at" && !value.trim()) { notify(`${act.ask} is required`, "err"); return; }
    if (act.id === "delete" && !window.confirm(`Delete ${chosen.length} device(s) with all sensors and history? This cannot be undone.`)) return;
    setBusy(true);
    try {
      const r = await api<{ ok: number; skipped: string[] }>("/api/devices/bulk", "POST", { ids: chosen.map((d) => d.id), action: act.id, value: value.trim() });
      notify(`${act.label.replace(" …", "")}: ${r.ok} done${r.skipped.length ? `, ${r.skipped.length} skipped (${r.skipped.slice(0, 3).join(", ")}${r.skipped.length > 3 ? ", …" : ""})` : ""}`, "ok");
      setSel(new Set()); setAction(""); setValue(""); reload();
    } catch (e) { notify((e as Error).message, "err"); }
    finally { setBusy(false); }
  };

  const available = ACTIONS.filter((a) => !a.admin || role === "admin");
  const containerOnly = ["autorestart_on", "autorestart_off", "update_at"].includes(action) && chosen.some((d) => !isContainer(d));

  const runStack = async (act: "start" | "stop" | "restart" | "update") => {
    const word = { start: "Start", stop: "Stop", restart: "Restart", update: "Update" }[act];
    const hint = act === "stop" ? "Containers are stopped in reverse dependency order." : act === "update" ? "The newest images are pulled and each container is recreated, parents first. A container that does not come up is rolled back." : act === "restart" ? "Containers are stopped children first, then started parents first." : "Containers are started parents first.";
    if (!window.confirm(`${word} all containers of the stack “${stack}”?\n${hint}`)) return;
    setStackBusy(act);
    try {
      const r = await api<{ ok: number; failed: number; results: { name: string; ok: boolean; message: string }[] }>(`/api/stacks/${encodeURIComponent(stack)}/${act}`, "POST");
      const bad = r.results.filter((x) => !x.ok);
      notify(`${word} ${stack}: ${r.ok} done${r.failed ? `, ${r.failed} failed (${bad.slice(0, 2).map((x) => `${x.name}: ${x.message}`).join("; ")})` : ""}`, r.failed ? "err" : "ok");
      reload();
    } catch (e) { notify((e as Error).message, "err"); } finally { setStackBusy(""); }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <input type="search" aria-label="Filter devices" placeholder="Filter by name, tag, stack or host" value={q} onChange={(e: ChangeEvent<HTMLInputElement>) => setQ(e.target.value)} className="h-10 min-w-[200px] flex-1 rounded-lg border border-line bg-panel px-3 text-sm md:max-w-sm" />
        {stacks.length ? (
          <select aria-label="Stack" value={stack} onChange={(e: ChangeEvent<HTMLSelectElement>) => setStack(e.target.value)} className="h-10 rounded-lg border border-line bg-panel px-2 text-sm">
            <option value="">All stacks</option>
            {stacks.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        ) : null}
        {role === "admin" ? <button type="button" className="btn min-h-[40px] border-accent text-accent" onClick={() => setAdding(true)}>＋ Add device</button> : null}
        {devices.some((d) => d.maint) ? <label className="flex min-h-[40px] items-center gap-2 text-sm"><input type="checkbox" checked={onlyMaint} onChange={(e: ChangeEvent<HTMLInputElement>) => setOnlyMaint(e.target.checked)} /> Only in maintenance</label> : null}
        <span className="ml-auto text-xs text-muted" aria-live="polite">{rows.length} of {devices.length} devices · {sel.size} selected</span>
      </div>

      {stack && role !== "viewer" && rows.some((d) => isContainer(d)) ? (
        <div className="flex flex-wrap items-center gap-2 text-sm" role="group" aria-label={`Actions for the stack ${stack}`}>
          <span className="font-semibold">Whole stack “{stack}”:</span>
          {(["start", "stop", "restart"] as const).map((a) => <button key={a} type="button" className="btn min-h-[32px] py-0 text-xs" disabled={!!stackBusy} onClick={() => void runStack(a)}>{stackBusy === a ? "Working…" : { start: "▶ Start all", stop: "⏹ Stop all", restart: "↻ Restart all" }[a]}</button>)}
          {role === "admin" ? <button type="button" className="btn min-h-[32px] py-0 text-xs" disabled={!!stackBusy} onClick={() => void runStack("update")}>{stackBusy === "update" ? "Working…" : "⬆ Update all"}</button> : null}
          <span className="text-xs text-muted">in dependency order</span>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 text-sm" role="group" aria-label="Saved views">
        <span className="text-muted">Views:</span>
        {views.map((v) => (
          <span key={v.name} className="inline-flex items-center overflow-hidden rounded-full border border-line bg-panel">
            <button type="button" className="min-h-[28px] px-3 font-semibold hover:text-accent" onClick={() => applyView(v)}>{v.name}</button>
            <button type="button" className="min-h-[28px] px-2 text-muted hover:text-down-fg" aria-label={`Remove the view ${v.name}`} onClick={() => void dropView(v.name)}>×</button>
          </span>
        ))}
        {naming ? (
          <form className="inline-flex items-center gap-2" onSubmit={(e: { preventDefault: () => void }) => { e.preventDefault(); void saveView(); }}>
            <input autoFocus aria-label="Name of the view" placeholder="Name, e.g. Media problems" maxLength={40} value={viewName} onChange={(e: ChangeEvent<HTMLInputElement>) => setViewName(e.target.value)} className="h-8 w-48 rounded-lg border border-line bg-panel px-2 text-sm" />
            <button type="submit" className="btn min-h-[28px] py-0 text-xs">Save</button>
            <button type="button" className="btn min-h-[28px] py-0 text-xs" onClick={() => { setNaming(false); setViewName(""); }}>Cancel</button>
          </form>
        ) : <button type="button" className="btn min-h-[28px] py-0 text-xs" onClick={() => setNaming(true)}>Save the current filter as a view</button>}
      </div>

      <div role="region" aria-label="Actions for the selected devices" className={`card flex flex-wrap items-center gap-2 p-3 ${sel.size ? "border-accent" : "opacity-70"}`}>
        <label className="sr-only" htmlFor="mg-act">Action</label>
        <select id="mg-act" value={action} disabled={!sel.size} onChange={(e: ChangeEvent<HTMLSelectElement>) => { setAction(e.target.value); setValue(""); }} className="h-10 min-w-[200px] rounded-lg border border-line bg-panel px-2 text-sm">
          <option value="">{sel.size ? "Choose an action for the selected devices" : "Select devices first"}</option>
          {available.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
        </select>
        {act && act.ask ? <input aria-label={act.ask} placeholder={act.ask} value={value} onChange={(e: ChangeEvent<HTMLInputElement>) => setValue(e.target.value)} className="h-10 min-w-[180px] rounded-lg border border-line bg-panel px-3 text-sm" /> : null}
        {act && act.id === "update_at" ? <input aria-label="Time" placeholder="03:30 or window (empty = off)" value={value} onChange={(e: ChangeEvent<HTMLInputElement>) => setValue(e.target.value)} className="h-10 w-44 rounded-lg border border-line bg-panel px-3 text-sm" /> : null}
        <button type="button" disabled={!act || busy} onClick={() => void run()} className={`btn min-h-[40px] ${act?.danger ? "border-down-line text-down-fg" : "border-accent text-accent"}`}>{busy ? "Working…" : "Apply"}</button>
        {containerOnly ? <span className="text-xs text-muted">Only containers are changed; other devices are skipped.</span> : null}
      </div>

      <div className="card relative overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse text-sm">
          <caption className="sr-only">Devices</caption>
          <thead className="border-b border-line bg-page/60 text-[13px] text-muted">
            <tr>
              <th scope="col" className="w-12 px-1 py-0"><span className="flex h-11 w-11 items-center justify-center"><input type="checkbox" aria-label="Select all shown" checked={allOn} onChange={toggleAll} /></span></th>
              {head("name", "Name")}{head("status", "Status")}{head("stack", "Stack")}{head("host", "Host")}
              <th scope="col" className="px-3 py-2 text-left">Tags</th>
              <th scope="col" className="px-3 py-2 text-left">Flags</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((d) => {
              const w = worst(d);
              return (
                <tr key={d.id} className={`border-b border-line last:border-b-0 ${sel.has(d.id) ? "bg-accent/5" : ""}`}>
                  <td className="px-1 py-0"><span className="flex h-11 w-11 items-center justify-center"><input type="checkbox" aria-label={`Select ${d.name}`} checked={sel.has(d.id)} onChange={() => toggle(d.id)} /></span></td>
                  <td className="px-3 py-2 font-semibold"><a href={`#/device/${d.id}`} className="hover:text-accent">{d.name}</a></td>
                  <td className="px-3 py-2"><span className="inline-flex items-center gap-1.5"><span aria-hidden className={`h-2.5 w-2.5 rounded-full ${DOT[w]}`} />{WORD[w]}</span></td>
                  <td className="px-3 py-2 text-muted">{d.grp ?? ""}</td>
                  <td className="px-3 py-2 text-muted">{d.host_name ?? (d.source === "agent" ? "agent" : "local")}</td>
                  <td className="px-3 py-2">{(d.tags ?? "").split(",").filter((t) => t.trim()).map((t) => <span key={t} className="mr-1 rounded-full bg-page px-2 py-0.5 text-xs text-muted">{t.trim()}</span>)}</td>
                  <td className="px-3 py-2 text-xs text-muted">{[d.public ? "status page" : "", d.autorestart ? "auto-restart" : "", d.auto_update ? `update ${d.auto_update}` : "", d.maint ? "maintenance" : ""].filter(Boolean).join(" · ")}</td>
                </tr>
              );
            })}
            {!rows.length ? <tr><td colSpan={7} className="px-3 py-6 text-center text-muted">No devices match.</td></tr> : null}
          </tbody>
        </table>
      </div>
      {adding ? <DeviceForm devices={devices} notify={notify} onClose={() => setAdding(false)} onSaved={(id) => { setAdding(false); reload(); if (id) window.location.hash = `#/device/${id}`; }} /> : null}
    </div>
  );
}
