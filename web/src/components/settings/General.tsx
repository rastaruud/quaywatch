import { useState } from "react";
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
      <Intro>Limits for the host dials, Docker discovery and information about this installation.</Intro>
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
            <Hint>The display name comes from the <code>NAME</code> environment variable (docker-compose.yml).</Hint>
          </Section>
        </div>
      </div>
    </div>
  );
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
      <span>{info.newer ? <b>Newer version v{info.latest} is available. Consider updating.</b> : info.latest ? `Up to date (newest on GitHub: v${info.latest}).` : "Not checked yet."}</span>
      {info.newer ? <a className="text-accent underline" href={info.url} target="_blank" rel="noopener noreferrer">What is new</a> : null}
      <Btn disabled={busy} onClick={() => void run()}>Check now</Btn>
    </div>
  );
}
