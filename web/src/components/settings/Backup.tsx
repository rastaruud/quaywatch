import { useState, type ChangeEvent } from "react";
import { api } from "../../api";
import { Badge, Btn, Hint, Section, Switch, errText, useLoad, when, type Notify } from "./kit";

interface Preview { dry: boolean; origin?: string; devices_added: number; devices_updated: number; sensors_added: number; sensors_updated: number; notifications: number; rules: number; maintenance?: number; warnings?: string[]; skipped?: string[] }
const summary = (j: Preview) => `${j.dry ? "Preview: nothing changed yet" : "Imported"}${j.origin === "kuma" ? " (Uptime Kuma backup)" : ""}\n\nDevices: ${j.devices_added} new, ${j.devices_updated} updated\nSensors: ${j.sensors_added} new, ${j.sensors_updated} updated\nNotification channels: ${j.notifications}\nAlert rules: ${j.rules}${j.maintenance !== undefined ? `\nMaintenance windows: ${j.maintenance}` : ""}${j.warnings?.length ? "\n\nNotes:\n- " + j.warnings.join("\n- ") : ""}${j.skipped?.length ? "\n\nSkipped:\n- " + j.skipped.join("\n- ") : ""}`;

interface DriftItem { area: string; name: string; kind: "only_file" | "only_running" | "differs"; fields: { field: string; file: unknown; running: unknown }[] }
interface Drift { source: string; in_sync: boolean; total: number; truncated: boolean; summary: { only_file: number; only_running: number; differs: number }; items: DriftItem[] }
const KIND: Record<string, string> = { only_file: "Only in the file", only_running: "Only here (running)", differs: "Different" };
const show = (v: unknown) => (v === null || v === undefined || v === "" ? "(empty)" : typeof v === "string" ? v : JSON.stringify(v));

interface Auto { folder: string; enabled: boolean; file: string; exists: boolean; size: number; last: number | null; error: string; keep: number }

function AutoExport({ notify }: { notify: Notify }) {
  const { data, reload } = useLoad<Auto>("/api/auto-export");
  if (!data) return null;
  const toggle = async () => { try { await api("/api/auto-export", "PUT", { enabled: !data.enabled }); await reload(); } catch (e) { notify(errText(e), "err"); } };
  const run = async () => { try { await api("/api/auto-export/run", "POST"); notify("File written", "ok"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <Section id="auto" title="Automatic YAML export" aside={<><Badge tone={data.enabled && data.folder ? "ok" : ""}>{data.enabled && data.folder ? "on" : "off"}</Badge><Switch on={data.enabled} onChange={() => void toggle()} label="Write the configuration to a folder automatically" /></>}>
      <Hint>Whenever the configuration changed, <code>quaywatch.yaml</code> is written to a folder on your server (checked every 10 minutes), plus one dated copy per day (the last {data.keep} are kept). Make that folder a Git repository and every change is in its history. Secrets are not written.</Hint>
      {data.folder ? (
        <>
          <p className="m-0 text-sm">Folder in the container: <code>{data.folder}</code>{data.exists ? <> · file {(data.size / 1024).toFixed(1)} kB{data.last ? `, changed ${when(data.last)}` : ""}</> : " · no file yet"}</p>
          {data.error ? <div role="alert" className="rounded-lg border border-down-line bg-down-bg p-2 text-sm text-down-fg">{data.error}</div> : null}
          <div><Btn onClick={() => void run()}>Write now</Btn></div>
        </>
      ) : <Hint>Not set up yet. In the stack add <code>EXPORT_DIR: /export</code> and mount a folder, for example <code>- /volume1/docker/quaywatch-config:/export</code>, then restart.</Hint>}
    </Section>
  );
}

export function BackupTab({ name, notify, reload }: { name: string; notify: Notify; reload: () => void }) {
  const [text, setText] = useState("");
  const [out, setOut] = useState("");
  const [err, setErr] = useState("");
  const [ready, setReady] = useState(false);
  const send = async (dry: boolean) => {
    const r = await fetch("/api/config/import" + (dry ? "?dry=1" : ""), { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: text });
    const j = (await r.json().catch(() => ({}))) as Preview & { detail?: string };
    if (!r.ok) throw new Error(j.detail || r.statusText);
    return j;
  };
  const pick = async (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]; setErr(""); setReady(false); setOut("");
    if (!f) return;
    try { const t = await f.text(); setText(t); const r = await fetch("/api/config/import?dry=1", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: t }); const j = (await r.json().catch(() => ({}))) as Preview & { detail?: string }; if (!r.ok) throw new Error(j.detail || r.statusText); setOut(summary(j)); setReady(true); }
    catch (x) { setErr(errText(x)); }
  };
  const [drift, setDrift] = useState<Drift | null>(null);
  const [derr, setDerr] = useState("");
  const compare = async (body: string | null) => {
    setDerr(""); setDrift(null);
    try {
      const r = await fetch("/api/config/drift", { method: body === null ? "GET" : "POST", credentials: "same-origin", headers: body === null ? {} : { "Content-Type": "application/json" }, body: body ?? undefined });
      const j = (await r.json().catch(() => ({}))) as Drift & { detail?: string };
      if (!r.ok) throw new Error(j.detail || r.statusText);
      setDrift(j);
    } catch (x) { setDerr(errText(x)); }
  };
  const pickDrift = async (e: ChangeEvent<HTMLInputElement>) => { const f = e.target.files?.[0]; if (f) await compare(await f.text()); };
  const apply = async () => { try { const j = await send(false); setOut(summary(j)); setReady(false); notify("Import done", "ok"); reload(); } catch (x) { setErr(errText(x)); } };
  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <Section id="exp" title="Export the configuration">
          <Hint>Devices, sensors and their limits, notification channels (secrets masked), alert rules, maintenance windows, Docker hosts and settings as one file. Use it to move to another server or keep a copy. The <b>YAML</b> file is the same data in a readable order, without dates or version numbers, so it fits into Git: exporting an unchanged system twice gives the same file.</Hint>
          <div className="flex flex-wrap gap-2"><a className="btn min-h-[40px] border-accent text-accent" href="/api/config/export.yaml" download>Export as YAML</a><a className="btn min-h-[40px]" href="/api/config/export" download>Export as JSON</a></div>
        </Section>
        <Section id="db" title="Database backup">
          <Hint>A consistent copy of the whole SQLite database (including history, users and sessions) while {name} keeps running. It contains sensitive data, so store it safely. To restore, stop the container and replace <code>quaywatch.db</code> in the data folder.</Hint>
          <div><a className="btn min-h-[40px]" href="/api/backup/database" download>Download database</a></div>
        </Section>
      </div>
      <AutoExport notify={notify} />
      <Section id="imp" title="Import a configuration (YAML, JSON or Uptime Kuma)">
        <Hint>Choose a YAML or JSON file from this page, or an <b>Uptime Kuma 1.x backup</b> (Kuma: Settings › Backup › Export). Existing devices with the same name are updated, new ones are added. Nothing is deleted, and you see what would happen first. From Uptime Kuma, HTTP, keyword, ping, port, DNS and push monitors become sensors (one device each); other monitor types are listed as skipped. Uptime Kuma 2 has no export file.</Hint>
        <input type="file" aria-label="Configuration file" accept=".yaml,.yml,.json,text/yaml,application/json" onChange={(e: ChangeEvent<HTMLInputElement>) => void pick(e)} className="text-sm" />
        {err ? <div role="alert" className="rounded-lg border border-down-line bg-down-bg p-2 text-sm text-down-fg">{err}</div> : null}
        {out ? <pre role="status" className="m-0 overflow-auto rounded-lg bg-page p-3 font-mono text-xs">{out}</pre> : null}
        {ready ? <div><Btn kind="primary" onClick={() => void apply()}>Apply import</Btn></div> : null}
      </Section>
      <Section id="drift" title="Compare with a configuration file (drift check)">
        <Hint>Is the running {name} still the same as the file in your Git repository? Choose a YAML or JSON export and see what was added, removed or changed since. Nothing is changed. Secrets are never compared. If the stack has <code>CONFIG_FILE: /config/quaywatch.yaml</code> (a folder mounted into the container), the second button compares with that file.</Hint>
        <input type="file" aria-label="File to compare with" accept=".yaml,.yml,.json,text/yaml,application/json" onChange={(e: ChangeEvent<HTMLInputElement>) => void pickDrift(e)} className="text-sm" />
        <div><Btn onClick={() => void compare(null)}>Compare with the file on the server</Btn></div>
        {derr ? <div role="alert" className="rounded-lg border border-down-line bg-down-bg p-2 text-sm text-down-fg">{derr}</div> : null}
        {drift ? (
          <div role="status" className="flex flex-col gap-2 text-sm">
            <p className="m-0 font-semibold">{drift.in_sync ? "In sync: nothing differs." : `${drift.total} difference${drift.total === 1 ? "" : "s"}: ${drift.summary.differs} changed, ${drift.summary.only_running} only here, ${drift.summary.only_file} only in the file.`} <span className="font-normal text-muted">({drift.source === "upload" ? "uploaded file" : drift.source})</span></p>
            {drift.items.length ? (
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {drift.items.map((i, n) => (
                  <li key={n} className="rounded-lg border border-line p-2">
                    <b>{i.name}</b> <span className="text-muted">· {i.area} · {KIND[i.kind]}</span>
                    {i.fields.map((f) => <div key={f.field} className="break-words font-mono text-xs text-muted">{f.field}: file {show(f.file)} → here {show(f.running)}</div>)}
                  </li>
                ))}
              </ul>
            ) : null}
            {drift.truncated ? <p className="m-0 text-muted">Only the first 500 differences are shown.</p> : null}
          </div>
        ) : null}
      </Section>
    </div>
  );
}
