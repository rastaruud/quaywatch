import { useState, type ChangeEvent } from "react";
import { useUpdate } from "../../hooks";
import { ThemeChoice } from "../ThemeChoice";
import { api } from "../../api";
import type { Overview } from "../../types";
import { Area, Btn, Check, Field, Hint, Intro, Loading, Section, errText, numOr, useLoad, type Notify } from "./kit";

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
      <Section id="appearance" title="Appearance"><ThemeChoice /><Hint>Applies to this browser only. Everybody can also set it under My account.</Hint></Section>
      <Identity notify={notify} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section id="dials" title="Dial limits">
          <Hint>Percent. The dial turns yellow at the warning limit and red at the down limit. Load is compared against your core count. The warning limit must be below the down limit.</Hint>
          <div className="grid grid-cols-2 gap-3">{KEYS.map(([k, l]) => <Field key={k} label={l} type="number" min={1} max={100} value={f[k] ?? ""} onChange={(v) => setF({ ...f, [k]: v })} />)}</div>
          <div><Btn kind="primary" disabled={busy} onClick={() => void save()}>Save</Btn></div>
        </Section>
        <div className="flex flex-col gap-4">
          <Section id="docker" title="Docker"><Hint>New containers are found automatically every 30 seconds.</Hint><div><Btn onClick={() => void scan()}>Scan Docker now</Btn></div></Section>
          <UpdateWindow notify={notify} />
          <CertDiscovery notify={notify} reload={() => void onSaved()} />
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

interface Cand { device_id: number; device: string; host: string; port: number }

/** Devices that have an https address (from Traefik labels or typed in) but no SSL certificate sensor: add them in one go. */
function CertDiscovery({ notify, reload }: { notify: Notify; reload: () => void }) {
  const { data, error, reload: again } = useLoad<{ candidates: Cand[] }>("/api/cert-discovery");
  const [pick, setPick] = useState<Set<number> | null>(null);
  const [busy, setBusy] = useState(false);
  const list = data?.candidates ?? [];
  const chosen = pick ?? new Set(list.map((c) => c.device_id));
  const add = async () => {
    setBusy(true);
    try {
      const r = await api<{ added: unknown[] }>("/api/cert-discovery", "POST", { device_ids: [...chosen] });
      notify(`${r.added.length} certificate sensor${r.added.length === 1 ? "" : "s"} added`, "ok"); setPick(null); await again(); reload();
    } catch (e) { notify(errText(e), "err"); } finally { setBusy(false); }
  };
  return (
    <Section id="certs" title="Certificate discovery">
      <Hint>Finds devices with an https address (set by hand or taken from Traefik labels) that have no SSL certificate sensor yet. A new sensor turns yellow 21 days and red 7 days before the certificate expires.</Hint>
      {!data ? <Hint>{error || "Looking…"}</Hint> : list.length === 0 ? <Hint>Every https address already has a certificate sensor.</Hint> : (
        <>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {list.map((c) => (
              <li key={c.device_id}><Check label={`${c.device}: ${c.host}${c.port === 443 ? "" : ":" + c.port}`} checked={chosen.has(c.device_id)}
                onChange={(v) => { const n = new Set(chosen); if (v) n.add(c.device_id); else n.delete(c.device_id); setPick(n); }} /></li>
            ))}
          </ul>
          <div><Btn kind="primary" disabled={busy || chosen.size === 0} onClick={() => void add()}>Add {chosen.size} certificate sensor{chosen.size === 1 ? "" : "s"}</Btn></div>
        </>
      )}
    </Section>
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
  name: string; tagline: string; accent: string; retention_days: string; history_days: string; flap_changes: string; flap_minutes: string; group_min: string; image_skip?: string;
  defaults: { name: string; tagline: string; accent: string; retention_days: number; history_days: number; flap_changes: number; flap_minutes: number; group_min: number };
}

function Identity({ notify }: { notify: Notify }) {
  const { data, error } = useLoad<GeneralInfo>("/api/general");
  if (!data) return <Loading error={error} />;
  return <><IdentityForm info={data} notify={notify} /><NoiseForm info={data} notify={notify} /><SelfBuiltForm info={data} notify={notify} /></>;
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

function SelfBuiltForm({ info, notify }: { info: GeneralInfo; notify: Notify }) {
  const [text, setText] = useState(info.image_skip ?? "");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await api("/api/general", "PUT", { image_skip: text }); notify("Saved. The image checks of these containers are removed within a few minutes.", "ok"); } catch (e) { notify(errText(e), "err"); }
    setBusy(false);
  };
  return (
    <Section id="selfbuilt" title="Self-built containers">
      <Hint>Every container gets an “Image update” sensor that compares its image with the registry. That makes no sense for images you build yourself. Images built on this host are recognised automatically (they have no registry digest); list the others here, one container name per line, with <code>*</code> as wildcard (for example <code>code-server</code> or <code>my-*</code>). The sensors Quaywatch created for them are removed. A container label <code>quaywatch.image-check: "false"</code> does the same from compose, and <code>"true"</code> forces the check.</Hint>
      <Area label="Containers without image check" value={text} onChange={setText} rows={4} placeholder={"code-server\nrechnix"} />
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

interface Win { days: number[]; start: string; end: string; containers: number; open_now: boolean }
const DAYNAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function UpdateWindow({ notify }: { notify: Notify }) {
  const { data, error } = useLoad<Win>("/api/docker/update-window");
  if (!data) return <Loading error={error} />;
  return <WindowForm w={data} notify={notify} />;
}

function WindowForm({ w, notify }: { w: Win; notify: Notify }) {
  const [days, setDays] = useState<number[]>(w.days);
  const [start, setStart] = useState(w.start);
  const [end, setEnd] = useState(w.end);
  const save = async () => { try { await api("/api/docker/update-window", "PUT", { days, start, end }); notify("Saved", "ok"); } catch (e) { notify(errText(e), "err"); } };
  const flip = (i: number) => setDays(days.includes(i) ? days.filter((x) => x !== i) : [...days, i].sort());
  return (
    <Section id="updwin" title="Update window">
      <Hint>Containers whose automatic update is set to <b>window</b> (Manage › Set auto-update time, or the container’s Edit dialog) are updated only inside this window, and only when a newer image is waiting. Each is checked after the update; if the new container does not come up, the old one is put back. {w.containers} container{w.containers === 1 ? "" : "s"} use{w.containers === 1 ? "s" : ""} it. Server time.</Hint>
      <fieldset className="m-0 flex flex-wrap gap-x-4 gap-y-1 border-0 p-0 text-sm"><legend className="mb-1 font-semibold">Days</legend>
        {DAYNAMES.map((n, i) => <label key={n} className="flex items-center gap-1.5"><input type="checkbox" checked={days.includes(i)} onChange={() => flip(i)} />{n}</label>)}
      </fieldset>
      <div className="grid grid-cols-2 gap-3"><Field label="From" type="time" value={start} onChange={setStart} /><Field label="Until" type="time" value={end} onChange={setEnd} hint="Over midnight is fine (22:00 – 02:00)." /></div>
      <div className="flex items-center gap-3"><Btn kind="primary" onClick={() => void save()}>Save</Btn><span className="text-sm text-muted">{w.days.length ? (w.open_now ? "The window is open right now." : "The window is closed right now.") : "No day chosen: nothing is updated automatically."}</span></div>
    </Section>
  );
}
