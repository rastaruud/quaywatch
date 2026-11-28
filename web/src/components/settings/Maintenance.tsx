import { useState, type ChangeEvent } from "react";
import { api } from "../../api";
import type { Device } from "../../types";
import { Badge, Btn, Check, Field, FormModal, Hint, Intro, Loading, Select, Table, errText, useLoad, type Notify } from "./kit";

interface Win { id: number; name: string; device_id: number | null; device_name: string | null; kind: "once" | "weekly"; start_ts: number | null; end_ts: number | null; days: string; start_min: number | null; end_min: number | null; enabled: boolean; auto: boolean; active: boolean }
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const p2 = (n: number) => String(n).padStart(2, "0");
const hm = (m: number) => `${p2(Math.floor(m / 60))}:${p2(m % 60)}`;
const toMin = (t: string) => { const [h, m] = (t || "0:0").split(":").map(Number); return h * 60 + m; };
const toLocal = (ts: number) => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}T${p2(d.getHours())}:${p2(d.getMinutes())}`; };
const sched = (w: Win) => w.kind === "weekly" ? `every ${w.days.split(",").filter(Boolean).map((d) => DAYS[+d]).join(", ")} · ${hm(w.start_min ?? 0)}–${hm(w.end_min ?? 0)}` : `${new Date((w.start_ts ?? 0) * 1000).toLocaleString()} → ${new Date((w.end_ts ?? 0) * 1000).toLocaleString()}`;

export function MaintenanceTab({ devices, tz, notify }: { devices: Device[]; tz: string; notify: Notify }) {
  const { data, error, reload } = useLoad<Win[]>("/api/maintenance");
  const [edit, setEdit] = useState<Win | "new" | null>(null);
  if (!data) return <Loading error={error} />;
  const del = async (w: Win) => { if (!window.confirm(w.auto ? "End this automatic window?" : "Remove this maintenance window?")) return; try { await api(`/api/maintenance/${w.id}`, "DELETE"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>During a maintenance window no notifications are sent and nothing is restarted automatically for the affected devices. Checks and history continue. Stopping or restarting a container creates an automatic window by itself.</Intro>
      <div><Btn kind="primary" onClick={() => setEdit("new")}>Add maintenance window</Btn></div>
      <Table caption="Maintenance windows" head={["Name", "Applies to", "When", "State", ""]} empty={data.length ? undefined : "No maintenance windows."}>
        {data.map((w) => (
          <tr key={w.id}>
            <td className="font-semibold">{w.name}{w.auto ? <> <Badge>automatic</Badge></> : null}</td><td>{w.device_name ?? "all devices"}</td><td className="text-muted">{sched(w)}</td>
            <td><Badge tone={w.active ? "warn" : ""}>{!w.enabled ? "off" : w.active ? "active now" : "waiting"}</Badge></td>
            <td className="whitespace-nowrap text-right"><span className="inline-flex gap-1.5">{w.auto ? null : <Btn onClick={() => setEdit(w)}>Edit</Btn>}<Btn kind="danger" onClick={() => void del(w)}>{w.auto ? "End" : "Delete"}</Btn></span></td>
          </tr>
        ))}
      </Table>
      {edit ? <WinForm w={edit === "new" ? null : edit} devices={devices} tz={tz} onClose={() => setEdit(null)} onSaved={async () => { setEdit(null); await reload(); }} /> : null}
    </div>
  );
}

function WinForm({ w, devices, tz, onClose, onSaved }: { w: Win | null; devices: Device[]; tz: string; onClose: () => void; onSaved: () => Promise<void> }) {
  const now = Date.now() / 1000;
  const [name, setName] = useState(w?.name ?? "");
  const [dev, setDev] = useState(String(w?.device_id ?? ""));
  const [kind, setKind] = useState<"once" | "weekly">(w?.kind ?? "once");
  const [from, setFrom] = useState(toLocal(w?.start_ts ?? now));
  const [to, setTo] = useState(toLocal(w?.end_ts ?? now + 7200));
  const [days, setDays] = useState(new Set((w?.days ?? "").split(",").filter(Boolean)));
  const [tf, setTf] = useState(hm(w?.start_min ?? 1320));
  const [tt, setTt] = useState(hm(w?.end_min ?? 1380));
  const [en, setEn] = useState(w?.enabled ?? true);
  const save = async () => {
    const body: Record<string, unknown> = { name: name || "Maintenance", device_id: dev ? Number(dev) : null, kind, enabled: en };
    if (kind === "once") Object.assign(body, { start_ts: new Date(from).getTime() / 1000, end_ts: new Date(to).getTime() / 1000 });
    else Object.assign(body, { days: [...days].sort().join(","), start_min: toMin(tf), end_min: toMin(tt) });
    await (w ? api(`/api/maintenance/${w.id}`, "PUT", body) : api("/api/maintenance", "POST", body));
    await onSaved();
  };
  return (
    <FormModal title={w ? "Edit maintenance window" : "Add maintenance window"} onClose={onClose} onSave={save}>
      <Field label="Name" value={name} onChange={setName} placeholder="Monthly patching" />
      <Select label="Applies to" value={dev} onChange={setDev} options={[["", "All devices"], ...devices.map((d) => [d.id, d.name] as [number, string])]} />
      <Select label="Type" value={kind} onChange={(v) => setKind(v as "once" | "weekly")} options={[["once", "One time"], ["weekly", "Repeats weekly"]]} />
      {kind === "once" ? (
        <div className="grid grid-cols-2 gap-3"><Field label="From" type="datetime-local" value={from} onChange={setFrom} /><Field label="Until" type="datetime-local" value={to} onChange={setTo} /></div>
      ) : (
        <>
          <fieldset className="m-0 flex flex-wrap gap-x-3 gap-y-1 border-0 p-0 text-sm"><legend className="mb-1 p-0 font-semibold">Days</legend>
            {DAYS.map((d, i) => <label key={d} className="flex items-center gap-1"><input type="checkbox" checked={days.has(String(i))} onChange={(e: ChangeEvent<HTMLInputElement>) => { const n = new Set(days); if (e.target.checked) n.add(String(i)); else n.delete(String(i)); setDays(n); }} />{d}</label>)}
          </fieldset>
          <div className="grid grid-cols-2 gap-3"><Field label="From (server time)" type="time" value={tf} onChange={setTf} /><Field label="Until (server time)" type="time" value={tt} onChange={setTt} /></div>
          <Hint>A window like 22:00–02:00 runs across midnight. Server time zone: {tz || "?"}.</Hint>
        </>
      )}
      <Check label="Enabled" checked={en} onChange={setEn} />
    </FormModal>
  );
}
