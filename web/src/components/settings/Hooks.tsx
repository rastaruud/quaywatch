import { useState } from "react";
import { api } from "../../api";
import { isContainer } from "../../derive";
import { ago } from "../../time";
import type { Device } from "../../types";
import { Btn, Field, FormModal, Hint, Intro, Loading, Modal, Select, Table, copyText, errText, useLoad, type Notify } from "./kit";

interface Hook { id: number; name: string; container: string; action: string; last_used: number | null }

export function HooksTab({ devices, now, notify }: { devices: Device[]; now: number; notify: Notify }) {
  const { data, error, reload } = useLoad<Hook[]>("/api/hooks");
  const [form, setForm] = useState(false);
  const [made, setMade] = useState<string | null>(null);
  if (!data) return <Loading error={error} />;
  const del = async (h: Hook) => { if (!window.confirm(`Delete the webhook "${h.name}"?`)) return; try { await api(`/api/hooks/${h.id}`, "DELETE"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>A webhook is a secret address that performs <b>one action on one container</b> when it is called, for example for CI/CD (“deploy finished, restart”) or home automation. The address itself is the password.</Intro>
      <div><Btn kind="primary" onClick={() => setForm(true)}>Create webhook</Btn></div>
      <Table caption="Webhooks" head={["Name", "Container", "Action", "Last used", ""]} empty={data.length ? undefined : "No webhooks yet."}>
        {data.map((h) => (
          <tr key={h.id}><td className="font-semibold">{h.name}</td><td>{h.container}</td><td>{h.action}</td><td className="text-muted">{h.last_used ? ago(h.last_used, now) : "never"}</td>
            <td className="text-right"><Btn kind="danger" label={`Delete ${h.name}`} onClick={() => void del(h)}>Delete</Btn></td></tr>
        ))}
      </Table>
      <Hint>The address is shown only once when you create the webhook. A webhook can be used at most once every 10 seconds. Updates keep the rollback protection.</Hint>
      {form ? <HookForm devices={devices} onClose={() => setForm(false)} onMade={async (u) => { setForm(false); setMade(u); await reload(); }} /> : null}
      {made ? (
        <Modal title="Webhook created" onClose={() => setMade(null)}>
          <p className="m-0 text-sm">Copy the address now. It is shown <b>only once</b>.</p>
          <div className="flex items-end gap-2"><div className="flex-1"><Field label="Address" value={made} readOnly mono /></div><Btn onClick={() => void copyText(made, notify, "Address")}>Copy</Btn></div>
          <Field label="Example" value={`curl -fsS -X POST ${made}`} readOnly mono />
          <div className="flex justify-end"><Btn kind="primary" onClick={() => setMade(null)}>Done</Btn></div>
        </Modal>
      ) : null}
    </div>
  );
}

function HookForm({ devices, onClose, onMade }: { devices: Device[]; onClose: () => void; onMade: (url: string) => Promise<void> }) {
  const ctrs = devices.filter(isContainer);
  const [name, setName] = useState("");
  const [ctr, setCtr] = useState(ctrs[0]?.ext_id ?? "");
  const [action, setAction] = useState("restart");
  const save = async () => { const r = await api<{ path: string }>("/api/hooks", "POST", { name, container: ctr, action }); await onMade(window.location.origin + r.path); };
  return (
    <FormModal title="Create webhook" saveLabel="Create" onClose={onClose} onSave={save}>
      <Field label="Name" value={name} onChange={setName} placeholder="CI: restart app" />
      <Select label="Container" value={ctr} onChange={setCtr} options={ctrs.map((d) => [d.ext_id ?? "", d.name + (d.host_name ? ` @ ${d.host_name}` : "")] as [string, string])} />
      <Select label="Action" value={action} onChange={setAction} options={[["restart", "Restart"], ["start", "Start"], ["stop", "Stop"], ["update", "Update image (with rollback)"]]} />
    </FormModal>
  );
}
