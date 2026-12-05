import { useEffect, useState } from "react";
import { api } from "../api";
import { tileValue } from "../fmt";
import type { EventRow, History, Overview, Sensor } from "../types";
import { ago } from "../time";
import { Badge, Btn, Modal, copyText, when, type Notify } from "./settings/kit";
import { Chart } from "./Chart";
import { SensorForm } from "./Forms";
import { AckDialog } from "./AckDialog";

const RANGES = ["1h", "6h", "24h", "7d", "30d", "90d", "365d"];
const AVAIL = ["docker_status", "agent_status", "ping", "http", "port"];
const PILL: Record<string, "ok" | "warn" | "bad" | ""> = { up: "ok", warning: "warn", down: "bad", unknown: "" };
interface Uptime { d1: number | null; d7: number | null; d30: number | null }
interface Beat { url: string; examples: { cron: string; fail: string; windows: string; backup: string; borg: string; rsync: string } }
const pct = (p: number | null | undefined) => (p == null ? "–" : (p >= 99.995 ? "100" : p.toFixed(p >= 99 ? 2 : 1)) + " %");

export function SensorPage({ data, id, now, rev, notify, reload }: { data: Overview; id: number; now: number; rev: number; notify: Notify; reload: () => void }) {
  let sensor: Sensor | undefined;
  let device = data.devices[0];
  for (const d of data.devices) { const s = d.sensors.find((x) => x.id === id); if (s) { sensor = s; device = d; } }
  const admin = data.role === "admin" && !data.readonly;
  const canOp = data.role !== "viewer" && !data.readonly;
  const [range, setRange] = useState("1h");
  const [hist, setHist] = useState<History | null>(null);
  const [events, setEvents] = useState<EventRow[]>([]);
  const [up, setUp] = useState<Uptime | null>(null);
  const [beat, setBeat] = useState<Beat | null>(null);
  const [full, setFull] = useState<Sensor | null>(null);
  const [editing, setEditing] = useState(false);
  const [showBeat, setShowBeat] = useState(false);
  const [ack, setAck] = useState<"" | "ack" | "snooze">("");

  useEffect(() => {
    let live = true;
    api<History>(`/api/sensors/${id}/history?range=${range}`).then((h) => { if (live) setHist(h); }).catch(() => undefined);
    return () => { live = false; };
  }, [id, range, rev]);
  useEffect(() => {
    let live = true;
    api<EventRow[]>(`/api/events?sensor_id=${id}&limit=25`).then((e) => { if (live) setEvents(e); }).catch(() => undefined);
    api<Record<string, Uptime>>("/api/uptime").then((u) => { if (live) setUp(u[String(id)] ?? null); }).catch(() => undefined);
    return () => { live = false; };
  }, [id, rev]);
  const isBeat = sensor?.type === "heartbeat";
  useEffect(() => {
    if (!isBeat) { setBeat(null); return; }
    api<Beat>(`/api/heartbeat-info/${id}`).then(setBeat).catch(() => setBeat(null));
  }, [id, isBeat]);

  if (!sensor) return <div className="card p-5 text-sm">This sensor does not exist (any more). <a className="text-accent underline" href="#/">Back to the overview</a></div>;
  const s = sensor;
  const snoozed = !!s.snooze_until && s.snooze_until > now;
  const low = !!data.types?.[s.type]?.low;
  const lim = [s.warn != null ? `warning ${low ? "≤" : "≥"} ${s.warn}` : "", s.crit != null ? `down ${low ? "≤" : "≥"} ${s.crit}` : ""].filter(Boolean).join(" · ");

  const post = async (what: "pause" | "resume" | "check" | "ack") => {
    try { await api(`/api/sensors/${s.id}/${what}`, "POST"); notify(what === "check" ? "Check started" : "Done", "ok"); } catch (e) { notify((e as Error).message, "err"); }
    reload(); if (what === "check") window.setTimeout(reload, 1500);
  };
  const del = async () => {
    if (!window.confirm("Delete this sensor and its history?")) return;
    try { await api(`/api/sensors/${s.id}`, "DELETE"); window.location.hash = `#/device/${device.id}`; reload(); } catch (e) { notify((e as Error).message, "err"); }
  };
  const unack = async () => { try { await api(`/api/sensors/${s.id}/ack`, "DELETE"); notify("Acknowledgement removed", "ok"); reload(); } catch (e) { notify((e as Error).message, "err"); } };
  const openEdit = async () => { try { setFull(await api<Sensor>(`/api/sensors/${s.id}`)); setEditing(true); } catch (e) { notify((e as Error).message, "err"); } };

  return (
    <div className="flex flex-col gap-4">
      <nav aria-label="Breadcrumb" className="text-sm text-muted"><a className="text-accent underline" href="#/">Overview</a> › <a className="text-accent underline" href={`#/device/${device.id}`}>{device.name}</a> › {s.name}</nav>
      <header className="card flex flex-wrap items-center gap-3 p-4">
        <h2 className="m-0 text-xl font-bold">{s.name}</h2>
        {s.enabled ? <Badge tone={PILL[s.status] ?? ""}>{s.status}</Badge> : <Badge>paused</Badge>}
        <span className="text-lg font-bold">{tileValue(s)}</span>
        <span className="flex-1" />
        <div className="flex flex-wrap gap-2">
          {canOp ? <Btn onClick={() => void post("check")}>Check now</Btn> : null}
          {canOp && s.enabled && s.status !== "up" && s.status !== "unknown" && !s.ack_by ? <Btn onClick={() => setAck("ack")}>Acknowledge…</Btn> : null}
          {canOp && s.enabled && !snoozed ? <Btn onClick={() => setAck("snooze")}>Snooze…</Btn> : null}
          {canOp && (s.ack_by || snoozed) ? <Btn onClick={() => void unack()}>{snoozed ? "End snooze" : "Remove acknowledgement"}</Btn> : null}
          {canOp ? <Btn onClick={() => void post(s.enabled ? "pause" : "resume")}>{s.enabled ? "Pause" : "Resume"}</Btn> : null}
          {admin ? <Btn onClick={() => void openEdit()}>Edit</Btn> : null}
          {admin ? <Btn kind="danger" onClick={() => void del()}>Delete</Btn> : null}
        </div>
      </header>

      <dl className="card m-0 grid gap-x-6 gap-y-1 p-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
        {([["In this state since", s.since ? `${when(s.since)} (${ago(s.since, now)})` : "–"], ["Last check", s.last_check ? ago(s.last_check, now) + " ago" : "never"], ["Interval", `${s.interval} s`], ["Limits", lim || "none"]] as [string, string][])
          .map(([k, v]) => <div key={k}><dt className="text-xs text-muted">{k}</dt><dd className="m-0 font-semibold">{v}</dd></div>)}
        <div className="sm:col-span-2 lg:col-span-4 text-muted">{s.message}</div>
        {s.ack_ts ? <div className="sm:col-span-2 lg:col-span-4">✔ Acknowledged by {s.ack_by}{` · ${ago(s.ack_ts, now)} ago`}{s.ack_note ? <> · <i>{s.ack_note}</i></> : null}</div> : null}
        {snoozed ? <div className="sm:col-span-2 lg:col-span-4">💤 Snoozed until {when(s.snooze_until)}{s.ack_by ? ` by ${s.ack_by}` : ""}{!s.ack_ts && s.ack_note ? <> · <i>{s.ack_note}</i></> : null}. No notifications for this sensor until then.</div> : null}
      </dl>

      {s.runbook ? (
        <section className="card p-4 text-sm" aria-label="What to do">
          <h3 className="m-0 mb-1 text-base font-bold">What to do</h3>
          <p className="m-0 whitespace-pre-line">{s.runbook}</p>
        </section>
      ) : null}

      {up && AVAIL.includes(s.type) ? (
        <div className="card flex flex-wrap items-center gap-4 p-3 text-sm"><b>Availability</b>
          {([["24 h", up.d1], ["7 d", up.d7], ["30 d", up.d30]] as [string, number | null][]).map(([l, v]) => <span key={l}><span className="text-muted">{l} </span><b className={v == null ? "" : v < 95 ? "text-down-fg" : v < 99 ? "text-warn-fg" : "text-up-fg"}>{pct(v)}</b></span>)}
        </div>
      ) : null}

      <section className="card p-4" aria-label="History">
        <div role="tablist" aria-label="Time range" className="mb-3 flex flex-wrap gap-1">
          {RANGES.map((r) => <button key={r} role="tab" aria-selected={r === range} onClick={() => setRange(r)} className={`btn min-h-[36px] ${r === range ? "border-accent text-accent" : ""}`}>{r}</button>)}
        </div>
        {hist ? <Chart hist={hist} sensor={s} /> : <div role="status" className="text-sm text-muted">Loading…</div>}
      </section>

      {isBeat && beat ? (
        <section className="card flex flex-col gap-2 p-4 text-sm" aria-label="Check-in address">
          <h3 className="m-0 text-base font-bold">Check-in address</h3>
          <p className="m-0 text-muted">The job calls this address when it has run successfully. If nothing arrives for longer than the expected interval plus grace, the sensor turns yellow, then red.</p>
          <input readOnly value={beat.url} onFocus={(e: { target: HTMLInputElement }) => e.target.select()} aria-label="Check-in URL" className="rounded-lg border border-line bg-page px-2 py-2 font-mono text-xs" />
          <Btn onClick={() => setShowBeat(true)}>Show examples</Btn>
        </section>
      ) : null}

      <section aria-label="Recent events">
        <h3 className="mb-2 mt-0 text-base font-bold">Recent events</h3>
        <div className="card divide-y divide-line">
          {events.map((e) => <div key={e.id} className="flex flex-wrap gap-x-3 px-3 py-2 text-sm"><span className="text-muted">{when(e.ts)}</span><span>{e.old} → <b>{e.new}</b></span><span className="min-w-0 break-words text-muted">{e.message}</span></div>)}
          {!events.length ? <div className="p-4 text-sm text-muted">No state changes yet.</div> : null}
        </div>
      </section>

      {ack ? <AckDialog sensor={s} device={device.name} snoozeFirst={ack === "snooze"} notify={notify} onClose={() => setAck("")} onDone={() => { setAck(""); reload(); }} /> : null}
      {editing && full ? <SensorForm sensor={full} devices={data.devices} types={data.types ?? {}} notify={notify} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); reload(); }} /> : null}
      {showBeat && beat ? (
        <Modal title="Heartbeat examples" onClose={() => setShowBeat(false)} wide>
          {([["cron (Linux)", beat.examples.cron], ["Backup with restic: success and failure", beat.examples.backup], ["Backup with borg", beat.examples.borg], ["Backup with rsync", beat.examples.rsync], ["Report a failure", beat.examples.fail], ["Windows PowerShell", beat.examples.windows]] as [string, string][]).map(([l, t]) => (
            <div key={l}><div className="mb-1 flex items-center gap-2 text-sm font-semibold">{l}<Btn onClick={() => void copyText(t, notify, l)}>Copy</Btn></div><pre className="m-0 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-page p-2 font-mono text-xs">{t}</pre></div>
          ))}
        </Modal>
      ) : null}
    </div>
  );
}
