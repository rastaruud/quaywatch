import { useState } from "react";
import { api } from "../../api";
import { PhoneNotifications } from "./Push";
import { Badge, Btn, Check, CheckList, Field, FormModal, Intro, Loading, Select, Table, errText, numOr, useLoad, type Notify } from "./kit";

interface Notif { id: number; name: string; type: string; config: Record<string, string | number | boolean | null>; states: string; enabled: boolean }
const FIELDS: Record<string, [string, string, string][]> = {
  webhook: [["url", "Webhook URL (POST JSON; Slack-compatible)", "text"]],
  discord: [["webhook_url", "Discord webhook URL", "password"]],
  telegram: [["token", "Bot token", "password"], ["chat_id", "Chat ID", "text"]],
  ntfy: [["server", "Server (blank = https://ntfy.sh)", "text"], ["topic", "Topic", "text"], ["token", "Access token (optional)", "password"]],
  gotify: [["url", "Gotify server URL", "text"], ["token", "Application token", "password"]],
  pushover: [["token", "Application token", "password"], ["user_key", "Your user key", "password"]],
  webpush: [],
  email: [["host", "SMTP host", "text"], ["port", "Port", "number"], ["user", "Username", "text"], ["password", "Password", "password"], ["from", "From address", "text"], ["to", "To address", "text"]],
};
const STATES: [string, string][] = [["down", "down"], ["warning", "warning"], ["up", "up (recovery)"]];

export function NotificationsTab({ notify }: { notify: Notify }) {
  const { data, error, reload } = useLoad<Notif[]>("/api/notifications");
  const [edit, setEdit] = useState<Notif | "new" | null>(null);
  if (!data) return <Loading error={error} />;
  const test = async (n: Notif) => { try { await api(`/api/notifications/${n.id}/test`, "POST"); notify("Test notification sent", "ok"); } catch (e) { notify(errText(e), "err"); } };
  const del = async (n: Notif) => { if (!window.confirm(`Delete the notification "${n.name}"?`)) return; try { await api(`/api/notifications/${n.id}`, "DELETE"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Sent when a sensor changes state (not during maintenance). “up” is only sent as a recovery after a warning or down. Auto-restart messages go to every channel that sends problems.</Intro>
      <PhoneNotifications notify={notify} onChanged={() => void reload()} />
      <div><Btn kind="primary" onClick={() => setEdit("new")}>Add notification</Btn></div>
      <Table caption="Notification channels" head={["Name", "Type", "Triggers", "Enabled", ""]} empty={data.length ? undefined : "None configured."}>
        {data.map((n) => (
          <tr key={n.id}>
            <td className="font-semibold">{n.name}</td><td>{n.type}</td><td>{n.states.replace(/,/g, ", ")}</td><td><Badge tone={n.enabled ? "ok" : ""}>{n.enabled ? "yes" : "no"}</Badge></td>
            <td className="whitespace-nowrap text-right"><span className="inline-flex gap-1.5"><Btn onClick={() => void test(n)}>Test</Btn><Btn onClick={() => setEdit(n)}>Edit</Btn><Btn kind="danger" onClick={() => void del(n)} label={`Delete ${n.name}`}>Delete</Btn></span></td>
          </tr>
        ))}
      </Table>
      {edit ? <NotifForm n={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={async () => { setEdit(null); await reload(); }} /> : null}
    </div>
  );
}

function NotifForm({ n, onClose, onSaved }: { n: Notif | null; onClose: () => void; onSaved: () => Promise<void> }) {
  const [name, setName] = useState(n?.name ?? "");
  const [type, setType] = useState(n?.type ?? "webhook");
  const [cfg, setCfg] = useState<Record<string, string>>(Object.fromEntries(Object.entries(n?.config ?? {}).map(([k, v]) => [k, v == null ? "" : String(v)])));
  const [states, setStates] = useState(n?.states ?? "down,warning,up");
  const [enabled, setEnabled] = useState(n?.enabled ?? true);
  const [links, setLinks] = useState(n?.config?.action_links === true);
  const save = async () => {
    const config: Record<string, string | number | boolean | null> = {};
    for (const [k, , t] of FIELDS[type]) config[k] = t === "number" ? (cfg[k]?.trim() ? numOr(cfg[k], 0) : null) : cfg[k] ?? "";
    if (links && type !== "webpush") config.action_links = true;
    const body = { name, type, config, states, enabled };
    await (n ? api(`/api/notifications/${n.id}`, "PUT", body) : api("/api/notifications", "POST", body));
    await onSaved();
  };
  return (
    <FormModal title={n ? "Edit notification" : "Add notification"} onClose={onClose} onSave={save}>
      <Field label="Name" value={name} onChange={setName} />
      <Select label="Type" value={type} onChange={setType} options={Object.keys(FIELDS).map((t) => [t, t])} />
      {type === "webpush" ? <p className="m-0 text-sm text-muted">Sends to every phone or browser listed under “Phone notifications”. It needs no settings of its own.</p> : null}
      {FIELDS[type].map(([k, label, t]) => <Field key={type + k} label={label} type={t} value={n?.type === type || cfg[k] !== undefined ? cfg[k] ?? "" : ""} onChange={(v) => setCfg({ ...cfg, [k]: v })} />)}
      {type !== "webpush" ? <Check label="Add buttons to problem alerts: Acknowledge and Restart" checked={links} onChange={setLinks}
        hint="Each alert gets two personal links that work once and expire after 6 hours. Opening a link only shows a page; the button on it does the work. Needs the public address under Settings › E-mail. Anyone who can read the alert can use them, so enable this only for channels that are private to you." /> : null}
      <CheckList label="Send on states" all={STATES} value={states} onChange={setStates} />
      <Check label="Enabled" checked={enabled} onChange={setEnabled} />
    </FormModal>
  );
}
