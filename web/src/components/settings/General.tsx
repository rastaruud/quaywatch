import { useState, type ChangeEvent } from "react";
import { useUpdate } from "../../hooks";
import { api } from "../../api";
import type { Overview } from "../../types";
import { Btn, Field, Hint, Intro, Loading, Section, errText, numOr, useLoad, type Notify } from "./kit";

const KEYS = [["cpu_warn", "CPU warning"], ["cpu_crit", "CPU down"], ["mem_warn", "Memory warning"], ["mem_crit", "Memory down"], ["load_warn", "Load warning"], ["load_crit", "Load down"]] as const;

export function GeneralTab({ data, notify, reload }: { data: Overview; notify: Notify; reload: () => void }) {
  const { data: set, error, reload: reloadSet } = useLoad<Record<string, number>>("/api/settings");
  if (!set) return <Loading error={error} />;
  return <Limits key={JSON.stringify(set)} set={set} data={data} notify={notify} onSaved={async () => { await reloadSet(); reload(); }} />;
}

function Limits({ set, data, notify, onSaved }: { set: Record<string, number>; data: Overview; notify: Notify; onSaved: () => Promise<void> }) {
  const [f, setF] = useState<Record<string, string>>(Object.fromEntries(Object.entries(set).map(([k, v]) => [k, String(v)])));
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { const body: Record<string, number> = {}; for (const [k] of KEYS) body[k] = numOr(f[k] ?? "", set[k]); await api("/api/settings", "PUT", body); notify("Limits saved", "ok"); await onSaved(); } catch (e) { notify(errText(e), "err"); } finally { setBusy(false); }
  };
  const scan = async () => { try { await api("/api/discover", "POST"); notify("Docker scanned", "ok"); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Name and look, data retention, limits for the host dials, Docker discovery and information about this installation.</Intro>
      <Identity notify={notify} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section id="dials" title="Dial limits">
          <Hint>Percent. The dial turns yellow at the warning limit and red at the down limit. Load is compared against your core count. The warning limit must be below the down limit.</Hint>
          <div className="grid grid-cols-2 gap-3">{KEYS.map(([k, l]) => <Field key={k} label={l} type="number" min={1} max={100} value={f[k] ?? ""} onChange={(v) => setF({ ...f, [k]: v })} />)}</div>
          <div><Btn kind="primary" disabled={busy} onClick={() => void save()}>Save</Btn></div>
        </Section>
        <div className="flex flex-col gap-4">
          <Section id="docker" title="Docker"><Hint>New containers are found automatically every 30 seconds.</Hint><div><Btn onClick={() => void scan()}>Scan Docker now</Btn></div></Section>
          <Section id="prom" title="Prometheus / Grafana"><Hint>Create a key under <a className="text-accent underline" href="#/settings/keys">API keys</a> and scrape <code>{window.location.origin}/metrics</code>.</Hint></Section>
          <Section id="about" title="About">
            <dl className="m-0 grid grid-cols-[110px_1fr] gap-y-1 text-sm"><dt className="font-semibold">Name</dt><dd className="m-0">{data.name}</dd><dt className="font-semibold">Version</dt><dd className="m-0">{data.version}</dd><dt className="font-semibold">Server time zone</dt><dd className="m-0">{data.tz ?? "?"}</dd></dl>
            <UpdateRow notify={notify} />
            <Hint>Name, look and retention can be changed above. Whatever is empty there falls back to the value in docker-compose.yml.</Hint>
          </Section>
        </div>
      </div>
    </div>
  );
}

/** true when `latest` is a lower version than `current` */
function sameOrOlder(latest: string, current: string): boolean {
  const a = latest.split(".").map(Number), b = current.split(".").map(Number);
  for (let i = 0; i < Math.max(a.length, b.length); i++) { const x = a[i] ?? 0, y = b[i] ?? 0; if (x !== y) return x < y; }
  return false;
}

function UpdateRow({ notify }: { notify: Notify }) {
  const { info, check } = useUpdate();
  const [busy, setBusy] = useState(false);
  if (!info) return null;
  if (!info.enabled) return <Hint>Looking for new versions on GitHub is switched off (<code>UPDATE_CHECK: "0"</code>).</Hint>;
  const run = async () => {
    setBusy(true);
    const r = await check();
    setBusy(false);
    if (!r) notify("Could not ask GitHub", "err");
    else if (r.error && !r.latest) notify(`GitHub could not be reached: ${r.error}`, "err");
    else notify(r.newer ? `Version ${r.latest} is available` : "You run the newest version", "ok");
  };
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <span>{info.newer ? <b>Newer version v{info.latest} is available. Consider updating.</b> : info.latest ? (sameOrOlder(info.latest, info.current) ? `You run v${info.current}, which is newer than the one on GitHub (v${info.latest}).` : `Up to date (newest on GitHub: v${info.latest}).`) : "Not checked yet."}</span>
      {info.newer ? <a className="text-accent underline" href={info.url} target="_blank" rel="noopener noreferrer">What is new</a> : null}
      <Btn disabled={busy} onClick={() => void run()}>Check now</Btn>
    </div>
  );
}

interface GeneralInfo {
  name: string; tagline: string; accent: string; retention_days: string; history_days: string; flap_changes: string; flap_minutes: string; group_min: string;
  defaults: { name: string; tagline: string; accent: string; retention_days: number; history_days: number; flap_changes: number; flap_minutes: number; group_min: number };
}

function Identity({ notify }: { notify: Notify }) {
  const { data, error } = useLoad<GeneralInfo>("/api/general");
  if (!data) return <Loading error={error} />;
  return <><IdentityForm info={data} notify={notify} /><NoiseForm info={data} notify={notify} /></>;
}

function IdentityForm({ info, notify }: { info: GeneralInfo; notify: Notify }) {
  const [f, setF] = useState({ name: info.name, tagline: info.tagline, accent: info.accent, retention_days: info.retention_days, history_days: info.history_days });
  const [busy, setBusy] = useState(false);
  const d = info.defaults;
  const save = async () => {
    setBusy(true);
    try {
      await api("/api/general", "PUT", f);
      notify("Saved", "ok");
      window.setTimeout(() => window.location.reload(), 600);       // the name and colour are read once at start
    } catch (e) { notify(errText(e), "err"); setBusy(false); }
  };
  const colour = /^#[0-9a-fA-F]{6}$/.test(f.accent) ? f.accent : d.accent || "#1B7F92";
  return (
    <Section id="identity" title="Name, look and data retention">
      <Hint>Leave a field empty to use the value from docker-compose.yml (shown as placeholder).</Hint>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Name" value={f.name} placeholder={d.name} onChange={(v) => setF({ ...f, name: v })} hint="Shown in the header, the browser tab, e-mails and notifications." />
        <Field label="Tagline" value={f.tagline} placeholder={d.tagline} onChange={(v) => setF({ ...f, tagline: v })} hint="Line under the name on the sign-in page." />
        <div className="flex items-end gap-3">
          <div className="flex-1"><Field label="Accent colour" value={f.accent} placeholder={d.accent || "#1B7F92"} onChange={(v) => setF({ ...f, accent: v })} hint="Six-digit hex like #2A9DB0. Choose a fairly dark colour so text stays readable." /></div>
          <input type="color" aria-label="Pick the accent colour" value={colour} onChange={(e: ChangeEvent<HTMLInputElement>) => setF({ ...f, accent: e.target.value.toUpperCase() })} className="mb-6 h-10 w-12 cursor-pointer rounded border border-line bg-panel p-1" />
        </div>
        <div className="hidden md:block" />
        <Field label="Keep readings (days)" type="number" min={1} max={3650} value={f.retention_days} placeholder={String(d.retention_days)} onChange={(v) => setF({ ...f, retention_days: v })} hint="Raw measurements for the short graphs." />
        <Field label="Keep long-term history (days)" type="number" min={7} max={3650} value={f.history_days} placeholder={String(d.history_days)} onChange={(v) => setF({ ...f, history_days: v })} hint="Hourly averages for the 30-day and longer graphs." />
      </div>
      <div><Btn kind="primary" disabled={busy} onClick={() => void save()}>Save</Btn></div>
    </Section>
  );
}

function NoiseForm({ info, notify }: { info: GeneralInfo; notify: Notify }) {
  const [f, setF] = useState({ flap_changes: info.flap_changes, flap_minutes: info.flap_minutes, group_min: info.group_min });
  const [busy, setBusy] = useState(false);
  const d = info.defaults;
  const save = async () => {
    setBusy(true);
    try { await api("/api/general", "PUT", f); notify("Saved", "ok"); } catch (e) { notify(errText(e), "err"); }
    setBusy(false);
  };
  return (
    <Section id="noise" title="Fewer alerts">
      <Hint>Two ways to keep alerts useful. A sensor that keeps switching between OK and problem sends one message ("flapping") instead of one per change; many problems at the same moment (a host going down, a network outage) arrive as one summary. Empty fields use the default shown.</Hint>
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Flapping: changes" type="number" min={0} max={50} value={f.flap_changes} placeholder={String(d.flap_changes)} onChange={(v) => setF({ ...f, flap_changes: v })} hint="State changes that make a sensor flap. 0 = off." />
        <Field label="Flapping: within minutes" type="number" min={5} max={240} value={f.flap_minutes} placeholder={String(d.flap_minutes)} onChange={(v) => setF({ ...f, flap_minutes: v })} />
        <Field label="Group alerts from" type="number" min={0} max={50} value={f.group_min} placeholder={String(d.group_min)} onChange={(v) => setF({ ...f, group_min: v })} hint="This many alerts within 15 seconds become one summary. 0 = off." />
      </div>
      <div><Btn kind="primary" disabled={busy} onClick={() => void save()}>Save</Btn></div>
    </Section>
  );
}
