import { useState } from "react";
import { api } from "../../api";
import { Area, Badge, Btn, Check, Field, Hint, Intro, Loading, Section, errText, useLoad, type Notify } from "./kit";

interface Cfg { enabled: boolean; title: string; message: string; services: string[] }

export function StatusTab({ name, notify }: { name: string; notify: Notify }) {
  const { data, error, reload } = useLoad<Cfg>("/api/status-config");
  if (!data) return <Loading error={error} />;
  return <StatusForm key={JSON.stringify(data)} c={data} name={name} notify={notify} reload={reload} />;
}

function StatusForm({ c, name, notify, reload }: { c: Cfg; name: string; notify: Notify; reload: () => Promise<void> }) {
  const [en, setEn] = useState(c.enabled);
  const [title, setTitle] = useState(c.title);
  const [msg, setMsg] = useState(c.message);
  const save = async () => { try { await api("/api/status-config", "PUT", { enabled: en, title, message: msg }); notify("Saved", "ok"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>A public, read-only page for family, customers or colleagues. It shows only the devices you mark for it, with “operational / degraded / outage”, availability of the last 30 days and recent incidents. No details, no log lines, no sign-in.</Intro>
      <Section id="pub" title="Status page">
        <Check label="Publish the status page" checked={en} onChange={setEn} />
        <Field label="Title" value={title} onChange={setTitle} placeholder={`${name} status`} />
        <Area label="Message (optional, e.g. planned work)" rows={3} value={msg} onChange={setMsg} />
        <div className="flex gap-2"><Btn kind="primary" onClick={() => void save()}>Save</Btn>{c.enabled ? <a className="btn min-h-[40px]" href="/status" target="_blank" rel="noopener">Open the page</a> : null}</div>
      </Section>
      <Section id="shown" title={`Shown services (${c.services.length})`}>
        {c.services.length ? <div className="flex flex-wrap gap-1.5">{c.services.map((n) => <Badge key={n}>{n}</Badge>)}</div> : <p className="m-0 text-sm text-muted">None yet.</p>}
        <Hint>Choose them under <a className="text-accent underline" href="#/manage">Manage</a> (action “Show on status page”).</Hint>
      </Section>
    </div>
  );
}
