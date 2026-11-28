import { useState } from "react";
import { api } from "../../api";
import { Area, Badge, Btn, Check, Field, Hint, Intro, Loading, Section, Select, copyText, errText, useLoad, type Notify } from "./kit";

interface Cfg { enabled: boolean; title: string; message: string; services: string[]; access: string; link: string }

export function StatusTab({ name, notify }: { name: string; notify: Notify }) {
  const { data, error, reload } = useLoad<Cfg>("/api/status-config");
  if (!data) return <Loading error={error} />;
  return <StatusForm key={JSON.stringify(data)} c={data} name={name} notify={notify} reload={reload} />;
}

function StatusForm({ c, name, notify, reload }: { c: Cfg; name: string; notify: Notify; reload: () => Promise<void> }) {
  const [en, setEn] = useState(c.enabled);
  const [title, setTitle] = useState(c.title);
  const [msg, setMsg] = useState(c.message);
  const [access, setAccess] = useState(c.access);
  const save = async (rotate = false) => { try { await api("/api/status-config", "PUT", { enabled: en, title, message: msg, access, rotate_key: rotate }); notify(rotate ? "New link created - the old one no longer works" : "Saved", "ok"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>A public, read-only page for family, customers or colleagues. It shows only the devices you mark for it, with “operational / degraded / outage”, availability of the last 30 days and recent incidents. No details, no log lines, no sign-in.</Intro>
      <Section id="pub" title="Status page">
        <Check label="Publish the status page" checked={en} onChange={setEn} />
        <Field label="Title" value={title} onChange={setTitle} placeholder={`${name} Status`} />
        <Area label="Message (optional, e.g. planned work)" rows={3} value={msg} onChange={setMsg} />
        <Select label="Who can see it" value={access} onChange={setAccess} options={[["open", "Anybody who can reach this address"], ["link", "Only people who have the secret link"]]}
          hint={access === "link" ? "The page answers “not found” without the right key in the address, so it does not show up for anybody guessing." : "Choose this if Quaywatch is reachable from the internet and the page is only meant for a few people."} />
        {c.enabled && c.access === "link" ? (
          <div className="flex flex-col gap-1 text-sm"><span className="font-semibold">Secret link</span>
            <div className="flex flex-wrap items-center gap-2">
              <input readOnly value={c.link} aria-label="Secret link" onFocus={(e: { target: HTMLInputElement }) => e.target.select()} className="min-w-0 flex-1 rounded-lg border border-line bg-page px-2 py-2 font-mono text-xs" />
              <Btn onClick={() => void copyText(c.link, notify, "Link")}>Copy</Btn>
              <Btn onClick={() => { if (window.confirm("Create a new link? Everybody who has the old one loses access.")) void save(true); }}>New link</Btn>
            </div>
          </div>
        ) : null}
        <div className="flex gap-2"><Btn kind="primary" onClick={() => void save()}>Save</Btn>{c.enabled ? <a className="btn min-h-[40px]" href={c.link || "/status"} target="_blank" rel="noopener">Open the page</a> : null}</div>
      </Section>
      <Section id="shown" title={`Shown services (${c.services.length})`}>
        {c.services.length ? <div className="flex flex-wrap gap-1.5">{c.services.map((n) => <Badge key={n}>{n}</Badge>)}</div> : <p className="m-0 text-sm text-muted">None yet.</p>}
        <Hint>Choose them under <a className="text-accent underline" href="#/manage">Manage</a> (action “Show on status page”).</Hint>
      </Section>
    </div>
  );
}
