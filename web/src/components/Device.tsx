import { useEffect, useState } from "react";
import { api } from "../api";
import { isContainer, parentsOf, worst, type Worst } from "../derive";
import { tileValue } from "../fmt";
import type { Device, Overview, Role, Sensor } from "../types";
import { ago } from "../time";
import { Badge, Btn, when, type Notify } from "./settings/kit";
import { DeviceForm, ExecDialog, MuteDialog, SensorForm } from "./Forms";
import { UpdateConfirm } from "./UpdateConfirm";

const DOT: Record<Worst, string> = { down: "bg-down-solid", warning: "bg-warn-solid", unknown: "bg-muted", paused: "bg-paused-solid", up: "bg-up-solid" };
const TILE: Record<string, string> = { up: "border-line", warning: "border-warn-line", down: "border-down-line", unknown: "border-line" };
const VAL: Record<string, string> = { up: "text-up-fg", warning: "text-warn-fg", down: "text-down-fg", unknown: "text-muted" };

interface CtrInfo { image: string; status: string; restart_count: number; ports: string[]; networks: string[]; started: string; image_created?: string | null; image_age_days?: number | null; healthcheck: boolean; exec_enabled: boolean; is_self: boolean }

export function DevicePage({ data, id, now, rev, notify, reload }: { data: Overview; id: number; now: number; rev: number; notify: Notify; reload: () => void }) {
  const device = data.devices.find((d) => d.id === id);
  const role: Role = data.role;
  const canOp = role !== "viewer" && !data.readonly;
  const admin = role === "admin" && !data.readonly;
  const [info, setInfo] = useState<CtrInfo | null>(null);
  const [dlg, setDlg] = useState<"edit" | "sensor" | "mute" | "exec" | "update" | null>(null);
  const [busy, setBusy] = useState(false);
  const ref = device && isContainer(device) ? device.ext_id : null;

  useEffect(() => {
    if (!ref) { setInfo(null); return; }
    let live = true;
    api<CtrInfo>(`/api/containers/${encodeURIComponent(ref)}/info`).then((i) => { if (live) setInfo(i); }).catch(() => { if (live) setInfo(null); });
    return () => { live = false; };
  }, [ref, rev]);

  if (!device) return <div className="card p-5 text-sm">This device does not exist (any more). <a className="text-accent underline" href="#/">Back to the overview</a></div>;
  const st = device.sensors.find((s) => s.type === "docker_status" || s.type === "agent_status");
  const running = !!st && st.enabled && (st.status === "up" || st.status === "warning");
  const parents = parentsOf(device).map((id) => data.devices.find((d) => d.id === id)).filter((d): d is Device => !!d);
  const w = worst(device);

  const act = async (what: "start" | "stop" | "restart") => {
    if ((what === "stop" || what === "restart") && !window.confirm(`${what === "stop" ? "Stop" : "Restart"} container “${ref}”?`)) return;
    setBusy(true);
    try { await api(`/api/containers/${encodeURIComponent(ref!)}/${what}`, "POST"); notify(`${ref}: ${what} done`, "ok"); } catch (e) { notify((e as Error).message, "err"); }
    setBusy(false); reload(); window.setTimeout(reload, 2500);
  };
  const update = async () => {
    setDlg(null);
    setBusy(true); notify(`Updating ${ref} … this can take a few minutes`, "ok");
    try { const r = await api<{ message: string; updated: boolean; rolled_back: boolean }>(`/api/containers/${encodeURIComponent(ref!)}/update`, "POST"); notify(r.message, r.rolled_back ? "err" : "ok"); } catch (e) { notify((e as Error).message, "err"); }
    setBusy(false); reload(); window.setTimeout(reload, 2500);
  };
  const del = async () => {
    if (!window.confirm(`Delete the device “${device.name}” with all its sensors and history?`)) return;
    try { await api(`/api/devices/${device.id}`, "DELETE"); notify("Device deleted", "ok"); window.location.hash = "#/"; reload(); } catch (e) { notify((e as Error).message, "err"); }
  };
  const endMute = async () => { try { await api(`/api/devices/${device.id}/mute`, "DELETE"); reload(); } catch (e) { notify((e as Error).message, "err"); } };

  return (
    <div className="flex flex-col gap-4">
      <nav aria-label="Breadcrumb" className="text-sm text-muted"><a className="text-accent underline" href="#/">Overview</a> › {device.name}</nav>
      <header className="card flex flex-wrap items-center gap-3 p-4">
        <span aria-hidden className={`h-3 w-3 rounded-full ${DOT[w]}`} />
        <h2 className="m-0 text-xl font-bold">{device.name}</h2>
        <span className="sr-only">Status: {w}</span>
        <span className="text-sm text-muted">{[device.host, device.source].filter(Boolean).join(" · ")}</span>
        {device.url ? <a className="text-sm text-accent underline" href={device.url} target="_blank" rel="noopener noreferrer">↗ Open</a> : null}
        <span className="flex-1" />
        <div className="flex flex-wrap gap-2">
          {ref && canOp ? (<>
            <Btn disabled={busy || running} onClick={() => void act("start")}>▶ Start</Btn>
            <Btn disabled={busy || !running} onClick={() => void act("restart")}>⟳ Restart</Btn>
            <Btn kind="danger" disabled={busy || !running} onClick={() => void act("stop")}>■ Stop</Btn>
          </>) : null}
          {ref && admin ? <Btn disabled={busy} onClick={() => setDlg("update")}>⬆ Update now</Btn> : null}
          {ref && admin && info?.exec_enabled && running ? <Btn onClick={() => setDlg("exec")}>⌨ Run command</Btn> : null}
          {ref && role !== "viewer" ? <a className="btn min-h-[40px]" href={`#/logs?c=${encodeURIComponent(ref)}`}>Logs</a> : null}
          {canOp && !device.maint ? <Btn onClick={() => setDlg("mute")}>Mute alerts…</Btn> : null}
          {admin ? <Btn onClick={() => setDlg("sensor")}>＋ Sensor</Btn> : null}
          {admin ? <Btn onClick={() => setDlg("edit")}>Edit</Btn> : null}
          {admin ? <Btn kind="danger" onClick={() => void del()}>Delete</Btn> : null}
        </div>
      </header>

      {device.maint ? (
        <div role="status" className="card flex flex-wrap items-center gap-3 border-warn-line bg-warn-bg p-3 text-sm text-warn-fg">
          <span>🔧 <b>Maintenance</b> · {device.maint.name}{device.maint.until ? ` · until ${when(device.maint.until)}` : ""}</span>
          <span className="text-muted">alerts and auto-restart are paused, checks continue</span><span className="flex-1" />
          {canOp ? <Btn onClick={() => void endMute()}>End now</Btn> : null}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2 text-xs">
        {device.grp ? <Badge>stack {device.grp}</Badge> : null}
        {device.host_name ? <Badge>host {device.host_name}</Badge> : null}
        {(device.tags ?? "").split(",").map((t) => t.trim()).filter(Boolean).map((t) => <Badge key={t}>{t}</Badge>)}
        {device.autorestart ? <Badge tone="ok">auto-restart on</Badge> : null}
        {device.auto_update ? <Badge>auto-update {device.auto_update}</Badge> : null}
        {device.public ? <Badge>on status page</Badge> : null}
        {parents.length ? <span className="text-muted">depends on {parents.map((p, i) => <span key={p.id}>{i ? ", " : ""}<a className="text-accent underline" href={`#/device/${p.id}`}>{p.name}</a></span>)}</span> : null}
      </div>

      {info ? (
        <dl className="card m-0 grid gap-x-6 gap-y-1 p-4 text-sm sm:grid-cols-2">
          {([["Image", info.image], ["Status", info.status], ["Restarts", String(info.restart_count)], ["Ports", info.ports.join(", ") || "none published"], ["Networks", info.networks.join(", ")], ["Image built", info.image_age_days === null || info.image_age_days === undefined ? "" : info.image_age_days === 0 ? "today" : `${info.image_age_days} days ago`], ["Started", info.started && !info.started.startsWith("0001") ? new Date(info.started).toLocaleString() : ""]] as [string, string][])
            .filter(([, v]) => v).map(([k, v]) => <div key={k} className="flex gap-2"><dt className="font-semibold">{k}</dt><dd className="m-0 min-w-0 break-words text-muted">{v}</dd></div>)}
          {!info.healthcheck && info.status === "running" ? <p className="m-0 text-xs text-muted sm:col-span-2">ⓘ No Docker health check defined – “running” does not prove the app works.</p> : null}
        </dl>
      ) : null}
      {device.agent ? (
        <p className="m-0 text-sm text-muted">Agent: {[device.agent.hostname, device.agent.os, device.agent.version ? `v${device.agent.version}` : ""].filter(Boolean).join(" · ")} · last report {device.agent.last_seen ? ago(device.agent.last_seen, now) : "never"}
          {admin ? <> · <a className="text-accent underline" href="#/agents">Install / key</a></> : null}</p>
      ) : null}

      <section aria-label="Sensors" className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {device.sensors.map((s) => <SensorTile key={s.id} s={s} />)}
        {!device.sensors.length ? <p className="text-sm text-muted">No sensors yet.{admin ? " Add one with “＋ Sensor”." : ""}</p> : null}
      </section>

      <Timeline id={device.id} rev={rev} now={now} />

      {dlg === "edit" ? <DeviceForm device={device} devices={data.devices} notify={notify} onClose={() => setDlg(null)} onSaved={() => { setDlg(null); reload(); }} /> : null}
      {dlg === "update" ? <UpdateConfirm name={device.name} ext={ref!} onClose={() => setDlg(null)} onConfirm={() => void update()} /> : null}
      {dlg === "sensor" ? <SensorForm deviceId={device.id} devices={data.devices} types={data.types ?? {}} notify={notify} onClose={() => setDlg(null)} onSaved={(sid) => { setDlg(null); reload(); window.location.hash = `#/sensor/${sid}`; }} /> : null}
      {dlg === "mute" ? <MuteDialog device={device} notify={notify} onClose={() => setDlg(null)} onDone={() => { setDlg(null); reload(); }} /> : null}
      {dlg === "exec" && ref ? <ExecDialog name={ref} onClose={() => setDlg(null)} /> : null}
    </div>
  );
}

interface TimelineRow { ts: number; kind: "status" | "docker"; title: string; text: string; tone: "up" | "warning" | "down" }

/** Everything that happened to this device in one list: sensor changes and (for containers) what Docker reported. */
function Timeline({ id, rev, now }: { id: number; rev: number; now: number }) {
  const [rows, setRows] = useState<TimelineRow[] | null>(null);
  const [all, setAll] = useState(false);
  useEffect(() => {
    let live = true;
    api<TimelineRow[]>(`/api/devices/${id}/timeline?limit=${all ? 200 : 25}`).then((r) => { if (live) setRows(r); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [id, rev, all]);
  const dot: Record<string, string> = { up: "bg-up-solid", warning: "bg-warn-solid", down: "bg-down-solid" };
  return (
    <section aria-labelledby="tl-h" className="card min-w-0 p-5">
      <h2 id="tl-h" className="m-0 mb-2 text-[15px] font-bold">Timeline</h2>
      {rows === null ? <p className="m-0 text-sm text-muted">Loading…</p> : rows.length === 0 ? <p className="m-0 text-sm text-muted">Nothing has happened yet.</p> : (
        <ol className="m-0 list-none p-0">
          {rows.map((r, i) => (
            <li key={`${r.ts}-${i}`} className="flex gap-3 border-t border-line py-2 text-[13px] leading-snug first:border-t-0">
              <span aria-hidden="true" className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${dot[r.tone] ?? "bg-muted"}`} />
              <time dateTime={new Date(r.ts * 1000).toISOString()} title={new Date(r.ts * 1000).toLocaleString()} className="w-14 shrink-0 text-muted">{ago(r.ts, now)}</time>
              <span className="min-w-0 flex-1"><b>{r.title}</b>{r.kind === "docker" ? <span className="ml-1.5 rounded border border-line px-1 text-[11px] text-muted">Docker</span> : null}{r.text ? <span className="block break-words text-muted">{r.text}</span> : null}</span>
            </li>
          ))}
        </ol>
      )}
      {rows && !all && rows.length >= 25 ? <button type="button" className="btn mt-2 text-xs" onClick={() => setAll(true)}>Show more</button> : null}
    </section>
  );
}

function SensorTile({ s }: { s: Sensor }) {
  const k = !s.enabled ? "unknown" : s.status;
  return (
    <a href={`#/sensor/${s.id}`} className={`card flex flex-col gap-1 border p-3 no-underline ${TILE[k] ?? "border-line"}`}>
      <span className="text-sm font-semibold text-ink">{s.name}</span>
      <span className={`text-2xl font-bold ${VAL[k] ?? "text-muted"}`}>{tileValue(s)}</span>
      <span className="truncate text-xs text-muted">{s.message}</span>
    </a>
  );
}

