import { useState } from "react";
import { api } from "../../api";
import { isContainer } from "../../derive";
import type { Device } from "../../types";
import { Badge, Btn, Check, CheckList, Field, FormModal, Hint, Intro, Loading, Select, Table, errText, useLoad, type Notify } from "./kit";

interface Item { id: number; name: string; container: string; action: string; days: string; time: string; enabled: boolean; last_day: string; last_result: string }
interface Listing { tz: string; now: string; items: Item[] }

const DAYS: [string, string][] = [["0", "Mon"], ["1", "Tue"], ["2", "Wed"], ["3", "Thu"], ["4", "Fri"], ["5", "Sat"], ["6", "Sun"]];
const ACTIONS: [string, string][] = [["restart", "Restart"], ["start", "Start"], ["stop", "Stop"], ["update", "Update image (with rollback)"]];
const dayText = (d: string) => (d.split(",").length === 7 ? "every day" : d.split(",").map((x) => DAYS[+x]?.[1]).join(", "));

export function SchedulesTab({ devices, notify }: { devices: Device[]; notify: Notify }) {
  const { data, error, reload } = useLoad<Listing>("/api/schedules");
  const [edit, setEdit] = useState<Item | "new" | null>(null);
  if (!data) return <Loading error={error} />;
  const del = async (i: Item) => { if (!window.confirm(`Delete the schedule "${i.name}"?`)) return; try { await api(`/api/schedules/${i.id}`, "DELETE"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  const run = async (i: Item) => { if (!window.confirm(`Run "${i.name}" now (${i.action} ${i.container})?`)) return; try { const r = await api<{ result: string }>(`/api/schedules/${i.id}/run`, "POST"); notify(`Done: ${r.result}`, "ok"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Start, stop, restart or update a container at a fixed time, for example restart a VPN container every night or stop a media server while nobody watches. Times use the server clock ({data.tz || "server time"}, now {data.now}).</Intro>
      <div><Btn kind="primary" onClick={() => setEdit("new")}>Create schedule</Btn></div>
      <Table caption="Scheduled actions" head={["Name", "What", "When", "Last run", ""]} empty={data.items.length ? undefined : "No scheduled actions yet."}>
        {data.items.map((i) => (
          <tr key={i.id}>
            <td className="font-semibold">{i.name} {i.enabled ? null : <Badge>off</Badge>}</td>
            <td>{i.action} · {i.container}</td>
            <td>{dayText(i.days)} · {i.time}</td>
            <td className="text-muted">{i.last_result ? `${i.last_day}: ${i.last_result}` : "never"}</td>
            <td className="whitespace-nowrap text-right"><Btn label={`Run ${i.name} now`} onClick={() => void run(i)}>Run now</Btn> <Btn label={`Edit ${i.name}`} onClick={() => setEdit(i)}>Edit</Btn> <Btn kind="danger" label={`Delete ${i.name}`} onClick={() => void del(i)}>Delete</Btn></td>
          </tr>
        ))}
      </Table>
      <Hint>A run that could not start on time (Quaywatch was off) is skipped after 10 minutes instead of happening hours late. Alerts of the container are silenced while it restarts, as with the buttons. Failures are reported through your notifications.</Hint>
      {edit ? <ScheduleForm item={edit === "new" ? null : edit} devices={devices} onClose={() => setEdit(null)} onSaved={async () => { setEdit(null); await reload(); }} /> : null}
    </div>
  );
}

function ScheduleForm({ item, devices, onClose, onSaved }: { item: Item | null; devices: Device[]; onClose: () => void; onSaved: () => Promise<void> }) {
  const ctrs = devices.filter(isContainer);
  const [name, setName] = useState(item?.name ?? "");
  const [ctr, setCtr] = useState(item?.container ?? ctrs[0]?.ext_id ?? "");
  const [action, setAction] = useState(item?.action ?? "restart");
  const [days, setDays] = useState(item?.days ?? "0,1,2,3,4,5,6");
  const [time, setTime] = useState(item?.time ?? "04:00");
  const [enabled, setEnabled] = useState(item?.enabled ?? true);
  const save = async () => {
    const body = { name, container: ctr, action, days, time, enabled };
    await (item ? api(`/api/schedules/${item.id}`, "PUT", body) : api("/api/schedules", "POST", body));
    await onSaved();
  };
  return (
    <FormModal title={item ? "Edit schedule" : "Create schedule"} onClose={onClose} onSave={save}>
      <Field label="Name" value={name} onChange={setName} placeholder="Nightly VPN restart" />
      <Select label="Container" value={ctr} onChange={setCtr} options={ctrs.map((d) => [d.ext_id ?? "", d.name + (d.host_name ? ` @ ${d.host_name}` : "")] as [string, string])} />
      <Select label="Action" value={action} onChange={setAction} options={ACTIONS} />
      <CheckList label="On these days" all={DAYS} value={days} onChange={setDays} />
      <Field label="At (24 hour clock, server time)" value={time} onChange={setTime} placeholder="04:00" />
      <Check label="Enabled" checked={enabled} onChange={setEnabled} />
    </FormModal>
  );
}
