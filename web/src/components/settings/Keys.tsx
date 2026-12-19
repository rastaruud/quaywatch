import { useState } from "react";
import { api } from "../../api";
import { ago } from "../../time";
import { Area, Badge, Btn, Field, FormModal, Intro, Loading, Modal, Select, Table, copyText, errText, useLoad, type Notify, when } from "./kit";

interface Key { id: number; name: string; created: number; last_used: number | null; expires: number | null; ip_allow: string; scope?: string }

export function KeysTab({ now, notify }: { now: number; notify: Notify }) {
  const { data, error, reload } = useLoad<Key[]>("/api/keys");
  const [form, setForm] = useState(false);
  const [made, setMade] = useState<{ token: string; scope: string } | null>(null);
  if (!data) return <Loading error={error} />;
  const del = async (k: Key) => { if (!window.confirm(`Revoke the key "${k.name}"? Anything using it stops working.`)) return; try { await api(`/api/keys/${k.id}`, "DELETE"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>API keys give <b>read-only</b> access to the API and to <code>/metrics</code> (Prometheus). They can never start, stop or change anything. Send them as <code>Authorization: Bearer &lt;key&gt;</code>. For Home Assistant, Homepage and similar dashboards create a key with access “only /api/status”: it can read nothing but a short summary.</Intro>
      <div><Btn kind="primary" onClick={() => setForm(true)}>Create API key</Btn></div>
      <Table caption="API keys" head={["Name", "Access", "Created", "Last used", "Expires", "Only from", ""]} empty={data.length ? undefined : "No keys yet."}>
        {data.map((k) => (
          <tr key={k.id}>
            <td className="font-semibold">{k.name}</td><td>{k.scope === "status" ? <Badge tone="ok">only /api/status</Badge> : "read-only"}</td><td className="text-muted">{when(k.created)}</td><td className="text-muted">{k.last_used ? ago(k.last_used, now) : "never"}</td>
            <td>{k.expires ? (k.expires < now ? <Badge tone="bad">expired</Badge> : when(k.expires)) : "never"}</td><td className="text-muted">{k.ip_allow || "any address"}</td>
            <td className="text-right"><Btn kind="danger" label={`Revoke ${k.name}`} onClick={() => void del(k)}>Revoke</Btn></td>
          </tr>
        ))}
      </Table>
      {form ? <KeyForm onClose={() => setForm(false)} onMade={async (t, sc) => { setForm(false); setMade({ token: t, scope: sc }); await reload(); }} /> : null}
      {made ? <Created token={made.token} scope={made.scope} notify={notify} onClose={() => setMade(null)} /> : null}
    </div>
  );
}

function KeyForm({ onClose, onMade }: { onClose: () => void; onMade: (t: string, scope: string) => Promise<void> }) {
  const [scope, setScope] = useState("read");
  const [name, setName] = useState("");
  const [days, setDays] = useState("");
  const [ip, setIp] = useState("");
  const save = async () => {
    const r = await api<{ token: string }>("/api/keys", "POST", { name, expires_days: days.trim() ? Number(days) : null, ip_allow: ip, scope });
    await onMade(r.token, scope);
  };
  return (
    <FormModal title="Create API key" saveLabel="Create" onClose={onClose} onSave={save}>
      <Field label="Name (what will use it?)" value={name} onChange={setName} placeholder="prometheus" />
      <Select label="Access" value={scope} onChange={setScope} options={[["read", "Read-only: the whole API and /metrics (Prometheus, scripts)"], ["status", "Only /api/status: a short summary for dashboards (Home Assistant, Homepage)"]]} />
      <Field label="Valid for … days (empty = never expires)" type="number" min={1} max={3650} value={days} onChange={setDays} />
      <Field label="Only accept it from these addresses (optional)" value={ip} onChange={setIp} placeholder="10.0.0.5, 10.0.1.0/24" />
    </FormModal>
  );
}

function Created({ token, scope, notify, onClose }: { token: string; scope: string; notify: Notify; onClose: () => void }) {
  const host = window.location.host;
  const origin = window.location.origin;
  return (
    <Modal title="API key created" onClose={onClose} wide>
      <p className="m-0 text-sm">Copy it now. It is shown <b>only once</b>.</p>
      <div className="flex items-end gap-2"><div className="flex-1"><Field label="Key" value={token} readOnly mono /></div><Btn onClick={() => void copyText(token, notify, "Key")}>Copy key</Btn></div>
      {scope === "status" ? (
        <>
          <Area label="Home Assistant (configuration.yaml)" rows={11} readOnly value={`sensor:\n  - platform: rest\n    name: Quaywatch\n    resource: ${origin}/api/status\n    headers:\n      Authorization: Bearer ${token}\n    value_template: "{{ value_json.status }}"\n    json_attributes: [text, up, warning, down, unknown, total, problems]\n    scan_interval: 60`} />
          <Area label="Homepage (services.yaml)" rows={13} readOnly value={`- Quaywatch:\n    href: ${origin}\n    widget:\n        type: customapi\n        url: ${origin}/api/status\n        headers:\n          Authorization: Bearer ${token}\n        mappings:\n          - field: text\n            label: Status\n          - field: up\n            label: Up\n          - field: warning\n            label: Warnings\n          - field: down\n            label: Down`} />
          <Area label="curl (add ?group=media or ?device=nas to narrow it down)" rows={2} readOnly value={`curl -H "Authorization: Bearer ${token}" ${origin}/api/status`} />
        </>
      ) : null}
      {scope === "status" ? null : <Area label="Prometheus (prometheus.yml)" rows={7} readOnly value={`scrape_configs:\n  - job_name: quaywatch\n    metrics_path: /metrics\n    authorization:\n      credentials: ${token}\n    static_configs:\n      - targets: ['${host}']`} />}
      {scope === "status" ? null : <Area label="curl" rows={2} readOnly value={`curl -H "Authorization: Bearer ${token}" ${origin}/metrics`} />}
      <div className="flex justify-end"><Btn kind="primary" onClick={onClose}>Done</Btn></div>
    </Modal>
  );
}
