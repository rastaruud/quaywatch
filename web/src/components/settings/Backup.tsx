import { useState, type ChangeEvent } from "react";
import { Btn, Hint, Section, errText, type Notify } from "./kit";

interface Preview { dry: boolean; origin?: string; devices_added: number; devices_updated: number; sensors_added: number; sensors_updated: number; notifications: number; rules: number; maintenance?: number; warnings?: string[]; skipped?: string[] }
const summary = (j: Preview) => `${j.dry ? "Preview: nothing changed yet" : "Imported"}${j.origin === "kuma" ? " (Uptime Kuma backup)" : ""}\n\nDevices: ${j.devices_added} new, ${j.devices_updated} updated\nSensors: ${j.sensors_added} new, ${j.sensors_updated} updated\nNotification channels: ${j.notifications}\nAlert rules: ${j.rules}${j.maintenance !== undefined ? `\nMaintenance windows: ${j.maintenance}` : ""}${j.warnings?.length ? "\n\nNotes:\n- " + j.warnings.join("\n- ") : ""}${j.skipped?.length ? "\n\nSkipped:\n- " + j.skipped.join("\n- ") : ""}`;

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
      <Section id="imp" title="Import a configuration (YAML, JSON or Uptime Kuma)">
        <Hint>Choose a YAML or JSON file from this page, or an <b>Uptime Kuma 1.x backup</b> (Kuma: Settings › Backup › Export). Existing devices with the same name are updated, new ones are added. Nothing is deleted, and you see what would happen first. From Uptime Kuma, HTTP, keyword, ping, port, DNS and push monitors become sensors (one device each); other monitor types are listed as skipped. Uptime Kuma 2 has no export file.</Hint>
        <input type="file" aria-label="Configuration file" accept=".yaml,.yml,.json,text/yaml,application/json" onChange={(e: ChangeEvent<HTMLInputElement>) => void pick(e)} className="text-sm" />
        {err ? <div role="alert" className="rounded-lg border border-down-line bg-down-bg p-2 text-sm text-down-fg">{err}</div> : null}
        {out ? <pre role="status" className="m-0 overflow-auto rounded-lg bg-page p-3 font-mono text-xs">{out}</pre> : null}
        {ready ? <div><Btn kind="primary" onClick={() => void apply()}>Apply import</Btn></div> : null}
      </Section>
    </div>
  );
}
