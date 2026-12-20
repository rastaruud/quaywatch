import { useEffect, useState } from "react";
import { api } from "../api";
import { Check, Field, FormModal, Hint, Modal, Btn, numOr, type Notify } from "./settings/kit";
import type { Device, Overview, Sensor } from "../types";
import { isContainer, parentsOf } from "../derive";

type Types = NonNullable<Overview["types"]>;
type Cfg = Record<string, string | number | boolean | null>;
type FieldSpec = [key: string, label: string, kind: "text" | "number" | "checkbox" | "select", options?: [string, string][]];

export const SFIELDS: Record<string, FieldSpec[]> = {
  ping: [["host", "Host (blank = device host)", "text"], ["confirm_second", "Ask a second place before reporting down (Settings › Alerts › Second place)", "checkbox"]],
  http: [["url", "URL", "text"], ["expect_status", "Expected status code (blank = any below 400)", "number"], ["keyword", "Must contain text (optional)", "text"], ["verify_tls", "Verify TLS certificate", "checkbox"], ["confirm_second", "Ask a second place before reporting down (Settings › Alerts › Second place)", "checkbox"]],
  port: [["host", "Host (blank = device host)", "text"], ["port", "Port", "number"], ["confirm_second", "Ask a second place before reporting down (Settings › Alerts › Second place)", "checkbox"]],
  docker_status: [["container", "Container name", "text"]], docker_cpu: [["container", "Container name", "text"]],
  docker_mem: [["container", "Container name", "text"]], docker_net: [["container", "Container name", "text"]],
  docker_image: [["container", "Container name", "text"]],
  ssl_cert: [["host", "Host name (blank = device host)", "text"], ["port", "Port (blank = 443)", "number"], ["verify", "Also require a trusted certificate (not self-signed)", "checkbox"]],
  domain_expiry: [["domain", "Domain name, e.g. example.com (blank = taken from the device host)", "text"]],
  disk_forecast: [["disk", "Name of the disk sensor on this device, e.g. Volume 1", "text"]],
  dns: [["name", "Name to look up, e.g. example.com", "text"], ["server", "DNS server IP, e.g. your Pi-hole (blank = the system resolver)", "text"], ["rtype", "Record type: A, AAAA or CNAME (blank = A)", "text"], ["expect", "Answer must contain one of these (optional, comma separated)", "text"]],
  inet_quality: [["host", "Test target (blank = 1.1.1.1)", "text"], ["port", "Port (blank = 443)", "number"], ["count", "Probes per check, 3–20 (blank = 10)", "number"], ["loss_warn", "Yellow at this packet loss in % (blank = 10)", "number"], ["loss_down", "Red at this packet loss in % (blank = 50)", "number"]],
  docker_log: [["container", "Container name", "text"], ["pattern", "Text or pattern to look for in the log", "text"], ["regex", "The pattern is a regular expression", "checkbox"], ["level", "Only lines of this level: warning, error (blank = all)", "text"], ["minutes", "Look back … minutes (blank = 10)", "number"]],
  docker_event: [["container", "Container name", "text"], ["kind", "What to watch", "select", [["oom", "Killed for running out of memory (OOM)"], ["restarts", "Restart loop (too many starts)"], ["image", "Image changed (the container now runs a different image)"]]], ["minutes", "Look back … minutes (blank = 1440 for OOM and image changes, 10 for restarts)", "number"], ["limit", "Restart loop: yellow at this many starts, red at twice as many (blank = 3)", "number"]],
  docker_volume: [["volume", "Volume name (name@3 for Docker host 3)", "text"]],
  file_age: [["path", "Folder or file inside the Quaywatch container (mount your backup folder), e.g. /backups", "text"], ["pattern", "Only files named … (blank = all), e.g. *.tar.gz", "text"]],
  heartbeat: [["every", "The job should check in every … minutes (blank = 60)", "number"], ["grace", "Grace before it turns red … minutes (blank = 5)", "number"]],
};
for (const t of ["docker_status", "agent_status", "ping", "http", "port"]) SFIELDS[t] = [...(SFIELDS[t] ?? []), ["sla_target", "Availability target this month in % (optional), e.g. 99.5", "text"]];
const DEFAULTS: Record<string, { interval: number; warn?: number; crit?: number }> = { file_age: { interval: 900, warn: 26, crit: 50 }, ssl_cert: { interval: 21600, warn: 21, crit: 7 }, docker_image: { interval: 43200 }, heartbeat: { interval: 60 }, domain_expiry: { interval: 86400, warn: 30, crit: 7 }, disk_forecast: { interval: 3600, warn: 14, crit: 3 }, dns: { interval: 120, warn: 200, crit: 1000 }, inet_quality: { interval: 300, warn: 100, crit: 300 }, docker_log: { interval: 60, warn: 1, crit: 20 }, docker_event: { interval: 120 }, docker_volume: { interval: 3600 } };

/** Ready-made settings for backup jobs: how often the job runs, and how late a check-in may be. */
const BACKUP_PRESETS: [string, string, number, number][] = [["Daily backup", "Backup", 1440, 180], ["Weekly backup", "Weekly backup", 10080, 720], ["Hourly job", "Hourly job", 60, 15]];
const UNIT: Record<string, string> = { file_age: "hours since the newest file was changed – yellow / red when the value is AT OR ABOVE the limit (26 / 50 fits a daily backup)", ping: "ms", http: "ms", port: "ms", docker_cpu: "% CPU", docker_mem: "% memory", docker_net: "kB/s", ssl_cert: "days left – turns yellow / red when the value is AT OR BELOW the limit", docker_image: "not used", heartbeat: "not used – the state follows the check-ins", domain_expiry: "days left – turns yellow / red when the value is AT OR BELOW the limit", disk_forecast: "days until the disk is full – yellow / red when AT OR BELOW the limit", dns: "ms for the answer", inet_quality: "ms average round trip (packet loss has its own limits above)", docker_log: "matching lines in the look-back time – yellow / red at or above the limit", docker_event: "not used – the state follows the events", docker_volume: "GB used – yellow / red at or above the limit (sizes are refreshed every 10 minutes)" };

/** Checkboxes that start unticked (all others start ticked). */
const OFF_BY_DEFAULT = new Set(["regex", "confirm_second"]);
const checked = (k: string, v: unknown) => (OFF_BY_DEFAULT.has(k) ? v === true : v !== false);

const orNull = (v: string): number | null => (v.trim() === "" || Number.isNaN(Number(v)) ? null : Number(v));

/** Add or edit one sensor. `sensor` set = edit. */
export function SensorForm({ sensor, deviceId, devices, types, onClose, onSaved, notify }: {
  sensor?: Sensor; deviceId?: number; devices: Device[]; types: Types; onClose: () => void; onSaved: (id: number, type: string) => void; notify: Notify;
}) {
  const edit = !!sensor;
  const manual = Object.entries(types).filter(([, t]) => t.manual);
  const [dev, setDev] = useState(String(sensor?.device_id ?? deviceId ?? devices[0]?.id ?? ""));
  const [type, setType] = useState(sensor?.type ?? (manual[0]?.[0] ?? "ping"));
  const [name, setName] = useState(sensor?.name ?? "");
  const [cfg, setCfg] = useState<Cfg>(sensor?.config ?? {});
  const [interval, setInterval] = useState(String(sensor?.interval ?? 60));
  const [warn, setWarn] = useState(sensor?.warn != null ? String(sensor.warn) : "");
  const [crit, setCrit] = useState(sensor?.crit != null ? String(sensor.crit) : "");
  const [runbook, setRunbook] = useState(sensor?.runbook ?? "");
  const [flap, setFlap] = useState(sensor?.flap_limit != null ? String(sensor.flap_limit) : "");
  const low = !!types[type]?.low;
  const [channels, setChannels] = useState<string[] | null>(null);
  const [chosen, setChosen] = useState<string[]>(() => { const v = (sensor?.config as Record<string, unknown> | undefined)?.notify_to; return Array.isArray(v) ? (v as string[]) : []; });
  useEffect(() => { let live = true; api<{ name: string }[]>("/api/notifications").then((r) => { if (live) setChannels(r.map((x) => x.name)); }).catch(() => undefined); return () => { live = false; }; }, []);
  const pick = (t: string) => {
    setType(t); setCfg({});
    const d = DEFAULTS[t];
    setInterval(String(d?.interval ?? 60)); setWarn(d?.warn != null ? String(d.warn) : ""); setCrit(d?.crit != null ? String(d.crit) : "");
  };
  const save = async () => {
    const config: Cfg = { ...(edit ? sensor!.config : {}) };
    for (const [k, , t, opts] of SFIELDS[type] ?? []) {
      const val = cfg[k];
      if (t === "select") config[k] = String(val || opts?.[0]?.[0] || "");
      else if (t === "checkbox") config[k] = checked(k, val);
      else if (t === "number") { if (val != null && String(val) !== "") config[k] = Number(val); else delete config[k]; }
      else if (val) config[k] = String(val); else delete config[k];
    }
    if (chosen.length) (config as Record<string, unknown>).notify_to = chosen; else delete (config as Record<string, unknown>).notify_to;
    if (type === "heartbeat") { if (config.every == null) config.every = 60; if (config.grace == null) config.grace = 5; }
    const w = orNull(warn); const c = orNull(crit);
    const nm = name.trim() || types[type]?.label || type;
    if (edit) {
      await api(`/api/sensors/${sensor!.id}`, "PUT", { name: nm, config, interval: numOr(interval, 60), warn: w, crit: c, clear_warn: w == null, clear_crit: c == null, runbook, flap_limit: flap === "" ? null : Number(flap), clear_flap: flap === "" });
      notify("Sensor saved", "ok"); onSaved(sensor!.id, type);
    } else {
      const r = await api<{ id: number }>("/api/sensors", "POST", { device_id: Number(dev), name: nm, type, config, interval: numOr(interval, 60), warn: w, crit: c, runbook, flap_limit: flap === "" ? null : Number(flap) });
      notify("Sensor added", "ok"); onSaved(r.id, type);
    }
  };
  return (
    <FormModal title={edit ? "Edit sensor" : "Add sensor"} onClose={onClose} onSave={save}>
      {edit ? null : (
        <>
          <label className="flex flex-col gap-1 text-sm"><span className="font-semibold">Device</span>
            <select value={dev} onChange={(e: { target: { value: string } }) => setDev(e.target.value)} className="rounded-lg border border-line bg-page px-2 py-2">{devices.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
          <label className="flex flex-col gap-1 text-sm"><span className="font-semibold">Type</span>
            <select value={type} onChange={(e: { target: { value: string } }) => pick(e.target.value)} className="rounded-lg border border-line bg-page px-2 py-2">{manual.map(([k, t]) => <option key={k} value={k}>{t.label}</option>)}</select></label>
        </>
      )}
      <Field label="Name" value={name} placeholder={types[type]?.label ?? ""} onChange={setName} />
      {type === "heartbeat" && !edit ? (
        <label className="flex flex-col gap-1 text-sm"><span className="font-semibold">Quick start for a backup job</span>
          <select value="" onChange={(e: { target: { value: string } }) => { const x = BACKUP_PRESETS[Number(e.target.value)]; if (x) { setName(x[1]); setCfg({ ...cfg, every: x[2], grace: x[3] }); setInterval("60"); } }} className="rounded-lg border border-line bg-page px-2 py-2">
            <option value="">Choose a preset (optional)</option>
            {BACKUP_PRESETS.map((x, i) => <option key={x[0]} value={i}>{x[0]}: every {x[2] >= 1440 ? `${x[2] / 1440} day${x[2] > 1440 ? "s" : ""}` : `${x[2]} min`}, {x[3]} min grace</option>)}
          </select>
          <span className="text-xs text-muted">After saving, open the sensor and click “Show examples” for restic, borg and rsync commands that report success and failure.</span></label>
      ) : null}
      {(SFIELDS[type] ?? []).map(([k, label, t, opts]) => t === "checkbox"
        ? <Check key={k} label={label} checked={checked(k, cfg[k])} onChange={(v) => setCfg({ ...cfg, [k]: v })} />
        : t === "select"
        ? <label key={k} className="flex flex-col gap-1 text-sm"><span className="font-semibold">{label}</span>
            <select value={String(cfg[k] || opts?.[0]?.[0] || "")} onChange={(e: { target: { value: string } }) => setCfg({ ...cfg, [k]: e.target.value })} className="rounded-lg border border-line bg-page px-2 py-2">
              {(opts ?? []).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select></label>
        : <Field key={k} label={label} type={t} value={String(cfg[k] ?? "")} onChange={(v) => setCfg({ ...cfg, [k]: v })} />)}
      <Field label="Interval (seconds)" type="number" min={5} value={interval} onChange={setInterval} />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={low ? "Warning at ≤ (yellow)" : "Warning at ≥ (yellow)"} type="number" value={warn} onChange={setWarn} />
        <Field label={low ? "Down at ≤ (red)" : "Down at ≥ (red)"} type="number" value={crit} onChange={setCrit} />
      </div>
      {UNIT[type] ? <Hint>Unit: {UNIT[type]}</Hint> : null}
      <label className="flex flex-col gap-1 text-sm"><span className="font-semibold">What to do when this goes wrong (optional)</span>
        <textarea value={runbook} maxLength={600} rows={3} onChange={(e: { target: { value: string } }) => setRunbook(e.target.value)} className="rounded-lg border border-line bg-page px-2 py-2" placeholder="Check the VPN first, then restart gluetun." />
        <span className="text-xs text-muted">Shown on the alert, in notifications and on the sensor page. {runbook.length}/600</span></label>
      {channels && channels.length ? (
        <fieldset className="flex flex-col gap-1 text-sm"><legend className="font-semibold">Send alerts to</legend>
          <span className="text-xs text-muted">Nothing ticked = every channel as usual. Tick some to send this sensor's alerts only there (for example backup problems only by e-mail).</span>
          {channels.map((c) => <Check key={c} label={c} checked={chosen.includes(c)} onChange={(v) => setChosen(v ? [...chosen, c] : chosen.filter((x) => x !== c))} />)}
        </fieldset>
      ) : null}
      <label className="flex flex-col gap-1 text-sm"><span className="font-semibold">Flapping detection</span>
        <select value={flap} onChange={(e: { target: { value: string } }) => setFlap(e.target.value)} className="rounded-lg border border-line bg-page px-2 py-2">
          <option value="">Use the general setting</option><option value="0">Never treat as flapping</option>
          {[3, 4, 6, 10, 20].map((n) => <option key={n} value={n}>Flapping after {n} changes</option>)}</select>
        <span className="text-xs text-muted">A flapping sensor sends one message instead of one per change. The time window is set in Settings › General.</span></label>
    </FormModal>
  );
}

/** Add or edit a device. */
export function DeviceForm({ device, devices, onClose, onSaved, notify }: { device?: Device; devices: Device[]; onClose: () => void; onSaved: (id: number | null) => void; notify: Notify }) {
  const edit = !!device;
  const ctr = !!device && isContainer(device);
  const [name, setName] = useState(device?.name ?? "");
  const [host, setHost] = useState(device?.host ?? "");
  const [url, setUrl] = useState(device?.url ?? "");
  const [tags, setTags] = useState(device?.tags ?? "");
  const [parents, setParents] = useState<string[]>(() => { const p = device ? parentsOf(device) : []; return p.length ? p.map(String) : [""]; });
  const [pub, setPub] = useState(!!device?.public);
  const [ar, setAr] = useState(!!device?.autorestart);
  const [ard, setArd] = useState(String(device?.ar_delay ?? 60));
  const [arm, setArm] = useState(String(device?.ar_max ?? 3));
  const [aut, setAut] = useState(device?.auto_update ?? "");
  const save = async () => {
    const body: Record<string, unknown> = { name: name.trim(), host: host.trim(), url: url.trim(), tags: tags.trim(), parent_ids: parents.filter(Boolean).map(Number), public: pub };
    if (ctr) Object.assign(body, { autorestart: ar, ar_delay: numOr(ard, 60), ar_max: numOr(arm, 3), auto_update: aut.trim() });
    if (edit) await api(`/api/devices/${device!.id}`, "PUT", body);
    else { const r = await api<{ id: number }>("/api/devices", "POST", body); onSaved(r.id); notify("Device added", "ok"); return; }
    notify("Device saved", "ok"); onSaved(null);
  };
  return (
    <FormModal title={edit ? "Edit device" : "Add device"} onClose={onClose} onSave={save}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Name" value={name} onChange={setName} />
        <Field label="Host / address" value={host} onChange={setHost} hint="For sensors without a host of their own." />
        <Field label="Web address" value={url} onChange={setUrl} placeholder="https://" hint="Shown as a link next to the name." />
        <Field label="Tags (comma separated)" value={tags} onChange={setTags} />
      </div>
      <fieldset className="m-0 flex flex-col gap-2 border-0 p-0 text-sm"><legend className="mb-1 p-0 font-semibold">Depends on</legend>
        {parents.map((p, i) => (
          <div key={i} className="flex items-center gap-2">
            <select aria-label={`Depends on ${i + 1}`} value={p} onChange={(e: { target: { value: string } }) => setParents(parents.map((x, k) => (k === i ? e.target.value : x)))} className="min-w-0 flex-1 rounded-lg border border-line bg-page px-2 py-2">
              <option value="">Nothing</option>{devices.filter((d) => d.id !== device?.id && (d.id === Number(p) || !parents.includes(String(d.id)))).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
            {parents.length > 1 ? <Btn type="button" onClick={() => setParents(parents.filter((_, k) => k !== i))} label={`Remove dependency ${i + 1}`}>Remove</Btn> : null}
          </div>
        ))}
        {parents.length < 8 && parents.every(Boolean) ? <div><Btn type="button" onClick={() => setParents([...parents, ""])}>Add another dependency</Btn></div> : null}
        <Hint>Alerts of this device are muted while any of these is down.</Hint></fieldset>
      <Check label="Show on the public status page" checked={pub} onChange={setPub} />
      {ctr ? (
        <>
          <Check label="Restart automatically when it is down" checked={ar} onChange={setAr} />
          {ar ? <div className="grid gap-3 sm:grid-cols-2"><Field label="Down for (seconds) first" type="number" min={10} max={3600} value={ard} onChange={setArd} /><Field label="Max restarts per hour" type="number" min={1} max={20} value={arm} onChange={setArm} /></div> : null}
          <Field label="Automatic update: time (HH:MM) or the word window (blank = never)" value={aut} onChange={setAut} placeholder="03:30 or window" hint={<>A time updates the container every day at that time. <b>window</b> updates it only when a newer image is waiting, and only inside the update window from Settings › General. The old container is kept until the new one works, and put back if it does not.</>} />
        </>
      ) : null}
    </FormModal>
  );
}

const MUTES: [number, string][] = [[30, "30 min"], [60, "1 hour"], [240, "4 hours"], [1440, "24 hours"], [10080, "7 days"]];
export function MuteDialog({ device, onClose, onDone, notify }: { device: Device; onClose: () => void; onDone: () => void; notify: Notify }) {
  const go = async (minutes: number) => {
    try { await api(`/api/devices/${device.id}/mute`, "POST", { minutes }); notify("Alerts muted", "ok"); onDone(); } catch (e) { notify((e as Error).message, "err"); }
  };
  return (
    <Modal title={`Mute alerts: ${device.name}`} onClose={onClose}>
      <p className="m-0 text-sm text-muted">No notifications and no auto-restart for a while. Sensors keep being checked and history is kept. For planned work at fixed times use <a className="text-accent underline" href="#/settings/maintenance" onClick={onClose}>Settings › Maintenance</a>.</p>
      <div className="flex flex-wrap gap-2">{MUTES.map(([m, l]) => <Btn key={m} onClick={() => void go(m)}>{l}</Btn>)}</div>
    </Modal>
  );
}

export function ExecDialog({ name, onClose }: { name: string; onClose: () => void }) {
  const [cmd, setCmd] = useState("");
  const [user, setUser] = useState("");
  const [out, setOut] = useState<{ output: string; exit_code: number } | null>(null);
  const run = async () => { setOut(null); setOut(await api<{ output: string; exit_code: number }>(`/api/containers/${encodeURIComponent(name)}/exec`, "POST", { cmd, user })); };
  return (
    <FormModal title={`Run a command in ${name}`} onClose={onClose} onSave={run} saveLabel="Run" wide>
      <Field label="Command" value={cmd} onChange={setCmd} placeholder="ls -la /config" hint="Runs once without a terminal and stops after 60 seconds. Quotes work like in a shell, but there are no pipes or redirects. Every command is written to the audit trail." />
      <Field label="User (optional)" value={user} onChange={setUser} placeholder="root" />
      {out ? <div><pre className="m-0 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-line bg-page p-3 font-mono text-xs">{(out.output || "(no output)") + `\n\n[exit code ${out.exit_code}]`}</pre></div> : null}
    </FormModal>
  );
}
