import { useCallback, useEffect, useMemo, useState, type ChangeEvent, type FormEvent } from "react";
import { api } from "../api";
import { worst, type Worst } from "../derive";
import { ago } from "../time";
import type { Device } from "../types";

type Notify = (msg: string, tone: "ok" | "err") => void;
interface AgentRow { id: number; name: string; device_id: number; last_seen: number | null; created: number }
interface Info {
  url: string; detected_url: string; has_ca: boolean; insecure: boolean;
  files: { name: string; sha256: string }[]; agents: { id: number; name: string; has_token: boolean; last_seen: number | null }[];
}
interface Cmds { url: string; renewed: boolean; commands: { linux: string; windows: string } }

const DOT: Record<Worst, string> = { down: "bg-down-solid", warning: "bg-warn-solid", unknown: "bg-muted", paused: "bg-paused-solid", up: "bg-up-solid" };
const ONLINE_S = 300;

export function AgentsPage({ devices, now, rev, notify, reload }: { devices: Device[]; now: number; rev: number; notify: Notify; reload: () => void }) {
  const [list, setList] = useState<AgentRow[] | null>(null);
  const [info, setInfo] = useState<Info | null>(null);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [installId, setInstallId] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      const [l, i] = await Promise.all([api<AgentRow[]>("/api/agents"), api<Info>("/api/installers")]);
      setList(l); setInfo(i); setError("");
    } catch (e) { setError((e as Error).message); }
  }, []);
  useEffect(() => { void load(); }, [load, rev]);

  const devOf = useMemo(() => new Map(devices.filter((d) => d.agent).map((d) => [d.agent!.id, d])), [devices]);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) { notify("Enter a name for the machine", "err"); return; }
    setAdding(true);
    try {
      const r = await api<{ id: number }>("/api/agents", "POST", { name: name.trim() });
      setName(""); await load(); reload(); setInstallId(r.id);
    } catch (err) { notify((err as Error).message, "err"); }
    finally { setAdding(false); }
  };
  const renew = async (a: AgentRow) => {
    if (!window.confirm(`Create a new key for "${a.name}"?\nThe machine that uses the old key stops reporting until you run the new installer on it.`)) return;
    try { await api(`/api/agents/${a.id}/token`, "POST"); await load(); setInstallId(a.id); notify("New key created", "ok"); }
    catch (err) { notify((err as Error).message, "err"); }
  };
  const remove = async (a: AgentRow) => {
    if (!window.confirm(`Delete "${a.name}" with its sensors and history?\n(The program keeps running on the machine until you uninstall it there.)`)) return;
    try { await api(`/api/agents/${a.id}`, "DELETE"); if (installId === a.id) setInstallId(null); await load(); reload(); notify("Agent deleted", "ok"); }
    catch (err) { notify((err as Error).message, "err"); }
  };

  const target = list?.find((a) => a.id === installId) ?? null;

  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 max-w-3xl text-sm text-muted">
        An agent is a small program on another machine (a Linux server, a Synology NAS or a Windows PC or server) that reports CPU, memory, disks, network and more.
        The installer you download already contains the address and this agent's key. Run it as <b>root</b> (Linux/Synology) or <b>Administrator</b> (Windows).
      </p>
      {error ? <div role="alert" className="card p-4 text-sm text-down-fg">{error}</div> : null}

      <form onSubmit={(e: FormEvent) => void add(e)} className="flex flex-wrap items-center gap-2">
        <input aria-label="Name of the new agent" placeholder="Name, e.g. Synology NAS" value={name} onChange={(e: ChangeEvent<HTMLInputElement>) => setName(e.target.value)} className="h-10 min-w-[220px] rounded-lg border border-line bg-panel px-3 text-sm" />
        <button type="submit" disabled={adding} className="btn min-h-[40px] border-accent text-accent">{adding ? "Creating…" : "Add agent"}</button>
      </form>

      <div className="card relative overflow-x-auto">
        <table className="w-full min-w-[640px] border-collapse text-sm">
          <caption className="sr-only">Agents</caption>
          <thead className="border-b border-line bg-page/60 text-left text-[13px] text-muted"><tr>
            {["Name", "Machine", "Version", "Last report", ""].map((h, i) => <th key={i} scope="col" className="px-3 py-2">{h || <span className="sr-only">Actions</span>}</th>)}
          </tr></thead>
          <tbody>
            {(list ?? []).map((a) => {
              const d = devOf.get(a.id);
              const w: Worst = d ? worst(d) : "unknown";
              const online = !!a.last_seen && now - a.last_seen < ONLINE_S;
              return (
                <tr key={a.id} className={`border-b border-line last:border-b-0 ${installId === a.id ? "bg-accent/5" : ""}`}>
                  <td className="px-3 py-2 font-semibold"><span className="inline-flex items-center gap-2"><span aria-hidden className={`h-2.5 w-2.5 rounded-full ${DOT[w]}`} />{d ? <a href={`#/device/${d.id}`} className="hover:text-accent">{a.name}</a> : a.name}</span></td>
                  <td className="px-3 py-2 text-muted">{d?.agent?.hostname ? `${d.agent.hostname} · ${d.agent.os ?? "?"}` : "not connected yet"}</td>
                  <td className="px-3 py-2 text-muted">{d?.agent?.version ? `v${d.agent.version}` : "–"}</td>
                  <td className="px-3 py-2"><span className={`rounded-full px-2 py-0.5 text-xs font-bold ${online ? "bg-up-bg text-up-fg" : a.last_seen ? "bg-warn-bg text-warn-fg" : "bg-page text-muted"}`}>{a.last_seen ? `${online ? "online · " : "offline · "}${ago(a.last_seen, now)}` : "never"}</span></td>
                  <td className="whitespace-nowrap px-3 py-2 text-right">
                    <button type="button" className="btn mr-1.5" aria-expanded={installId === a.id} onClick={() => setInstallId(installId === a.id ? null : a.id)}>Install</button>
                    <button type="button" className="btn mr-1.5" onClick={() => void renew(a)}>New key</button>
                    <button type="button" className="btn border-down-line text-down-fg" aria-label={`Delete ${a.name}`} onClick={() => void remove(a)}>Delete</button>
                  </td>
                </tr>
              );
            })}
            {list && !list.length ? <tr><td colSpan={5} className="px-3 py-6 text-center text-muted">No agents yet. Add one above.</td></tr> : null}
            {!list && !error ? <tr><td colSpan={5} className="px-3 py-6 text-center text-muted">Loading…</td></tr> : null}
          </tbody>
        </table>
      </div>

      {target ? <InstallPanel agent={target} hasToken={info?.agents.find((x) => x.id === target.id)?.has_token ?? false} notify={notify} onClose={() => setInstallId(null)} onRenewed={load} /> : null}

      {info ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <InstallerSettings info={info} notify={notify} onSaved={load} />
          <section aria-labelledby="ck" className="card p-5">
            <h2 id="ck" className="m-0 text-[15px] font-bold">Checksums</h2>
            <p className="mb-3 mt-0.5 text-[13px] text-muted">The scripts check the agent file against this SHA-256 before installing it. <a className="text-accent underline" href="/agent/SHA256SUMS" target="_blank" rel="noopener">SHA256SUMS</a></p>
            <dl className="m-0 flex flex-col gap-2">
              {info.files.map((f) => (
                <div key={f.name}><dt className="text-sm font-semibold">{f.name}</dt><dd className="m-0 break-all font-mono text-[11px] text-muted">{f.sha256}</dd></div>
              ))}
            </dl>
            <p className="mb-0 mt-3 text-xs text-muted">Agents behind a client-certificate check (mTLS): see <code>docs/tls.md</code>. The scripts accept <code>--client-cert</code> / <code>-ClientCert</code>.</p>
          </section>
        </div>
      ) : null}
    </div>
  );
}

function InstallPanel({ agent, hasToken, notify, onClose, onRenewed }: { agent: AgentRow; hasToken: boolean; notify: Notify; onClose: () => void; onRenewed: () => Promise<void> }) {
  const [tab, setTab] = useState<"linux" | "windows">("linux");
  const [cmds, setCmds] = useState<Cmds | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    setCmds(null); setProblem("");
    api<Cmds>("/api/installers/command", "POST", { agent_id: agent.id, rotate: false, url: "" }).then(setCmds).catch((e: Error) => setProblem(e.message));
  }, [agent.id, hasToken]);

  const download = async () => {
    const res = await fetch(`/api/installers/${tab}`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ agent_id: agent.id, rotate: false, url: "" }) });
    if (!res.ok) { let m = res.statusText; try { m = ((await res.json()) as { detail?: string }).detail || m; } catch { /* keep status text */ } notify(m, "err"); return; }
    const file = tab === "windows" ? "install-agent.ps1" : "install-agent.sh";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await res.blob()); a.download = file; a.click(); URL.revokeObjectURL(a.href);
    notify(`Downloaded ${file}. Now run it as ${tab === "windows" ? "Administrator" : "root"}.`, "ok");
  };
  const renew = async () => {
    if (!window.confirm("Create a new key for this agent? A machine that still uses the old key stops reporting until it is reinstalled.")) return;
    try { await api("/api/installers/command", "POST", { agent_id: agent.id, rotate: true, url: "" }); await onRenewed(); } catch (e) { notify((e as Error).message, "err"); }
  };
  const copy = async () => {
    if (!cmds) return;
    try { await navigator.clipboard.writeText(cmds.commands[tab]); notify("Command copied", "ok"); } catch { notify("Copy failed. Select the text and copy it by hand.", "err"); }
  };

  return (
    <section aria-label={`Install the agent on ${agent.name}`} className="card p-5">
      <div className="mb-3 flex items-center gap-3">
        <h2 className="m-0 flex-1 text-[15px] font-bold">Install the agent on “{agent.name}”</h2>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </div>
      {problem ? (
        <div role="alert" className="flex flex-col items-start gap-3 text-sm">
          <div className="rounded-lg border border-warn-line bg-warn-bg p-3 text-warn-fg">{problem}</div>
          <button type="button" className="btn border-accent text-accent" onClick={() => void renew()}>Create a new key</button>
        </div>
      ) : !cmds ? <div role="status" className="text-sm text-muted">Loading…</div> : (
        <>
          <div role="group" aria-label="System" className="mb-3 flex gap-1.5">
            {([["linux", "Linux / Synology"], ["windows", "Windows"]] as const).map(([k, l]) => (
              <button key={k} type="button" aria-pressed={tab === k} onClick={() => setTab(k)} className={`btn min-h-[40px] ${tab === k ? "border-accent bg-accent/10 text-accent" : ""}`}>{l}</button>
            ))}
          </div>
          <ol className="m-0 flex list-none flex-col gap-4 p-0 text-sm">
            <li>
              <b>1. Download</b> the installer. It already contains the address <code>{cmds.url}</code> and this agent's key.
              <div className="mt-2"><button type="button" className="btn min-h-[40px] border-accent text-accent" onClick={() => void download()}>Download {tab === "linux" ? "install-agent.sh" : "install-agent.ps1"}</button></div>
            </li>
            <li>
              <b>2. Run it as {tab === "linux" ? "root" : "Administrator"}</b> on the machine:
              <pre className="mb-0 mt-2 overflow-x-auto rounded-lg bg-page p-3 font-mono text-xs">{tab === "linux" ? "sudo sh install-agent.sh" : ".\\install-agent.ps1"}</pre>
              <p className="mb-0 mt-1.5 text-xs text-muted">
                {tab === "linux"
                  ? "Synology: connect over SSH, run sudo -i, then sh install-agent.sh. It needs the “Python 3” package from the Package Center."
                  : "Open PowerShell as Administrator. If scripts are blocked: powershell -ExecutionPolicy Bypass -File .\\install-agent.ps1"}
              </p>
            </li>
            <li>
              <details>
                <summary className="cursor-pointer text-muted">…or paste one command instead of downloading</summary>
                <textarea readOnly rows={tab === "linux" ? 3 : 4} aria-label="Install command" value={cmds.commands[tab]} onFocus={(e: ChangeEvent<HTMLTextAreaElement>) => (e.target as unknown as HTMLTextAreaElement).select()} className="mt-2 w-full rounded-lg border border-line bg-page p-2 font-mono text-xs" />
                <div className="mt-1.5 flex items-center gap-3"><button type="button" className="btn" onClick={() => void copy()}>Copy</button><span className="text-xs text-muted">The command contains the key. Treat it like a password.</span></div>
              </details>
            </li>
          </ol>
          <p className="mb-0 mt-4 text-xs text-muted">Afterwards the machine shows as online in the list within a minute. Status: <code>{tab === "linux" ? "sudo sh install-agent.sh --status" : ".\\install-agent.ps1 -Status"}</code> · Remove: <code>{tab === "linux" ? "sudo sh install-agent.sh --uninstall" : ".\\install-agent.ps1 -Uninstall"}</code></p>
        </>
      )}
    </section>
  );
}

function InstallerSettings({ info, notify, onSaved }: { info: Info; notify: Notify; onSaved: () => Promise<void> }) {
  const [url, setUrl] = useState(info.url);
  const [ca, setCa] = useState("");
  const [clear, setClear] = useState(false);
  const [insecure, setInsecure] = useState(info.insecure);
  const [busy, setBusy] = useState(false);
  const save = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true);
    try {
      await api("/api/installers", "PUT", { url: url.trim(), ca_pem: ca.trim(), clear_ca: clear, insecure });
      setCa(""); setClear(false); await onSaved(); notify("Installer settings saved", "ok");
    } catch (err) { notify((err as Error).message, "err"); }
    finally { setBusy(false); }
  };
  return (
    <section aria-labelledby="is" className="card p-5">
      <h2 id="is" className="m-0 text-[15px] font-bold">Installer settings</h2>
      <form onSubmit={(e: FormEvent) => void save(e)} className="mt-2 flex flex-col gap-3 text-sm">
        <label className="flex flex-col gap-1">
          <span className="font-semibold">Address agents connect to</span>
          <input value={url} placeholder={info.detected_url} onChange={(e: ChangeEvent<HTMLInputElement>) => setUrl(e.target.value)} className="h-10 rounded-lg border border-line bg-panel px-3" />
          <span className="text-xs text-muted">Empty = the address of this browser ({info.detected_url}). Use your public HTTPS address if agents run outside your LAN.</span>
        </label>
        <label className="flex flex-col gap-1">
          <span className="font-semibold">Private CA certificate {info.has_ca ? <span className="ml-1 rounded-full bg-up-bg px-2 py-0.5 text-xs text-up-fg">stored</span> : null}</span>
          <textarea rows={3} value={ca} onChange={(e: ChangeEvent<HTMLTextAreaElement>) => setCa(e.target.value)} placeholder={info.has_ca ? "Stored. Paste a new PEM to replace it." : "-----BEGIN CERTIFICATE-----"} className="rounded-lg border border-line bg-panel p-2 font-mono text-xs" />
          <span className="text-xs text-muted">Only needed if your HTTPS certificate is not from a public CA.</span>
        </label>
        {info.has_ca ? <label className="flex items-center gap-2"><input type="checkbox" checked={clear} onChange={(e: ChangeEvent<HTMLInputElement>) => setClear(e.target.checked)} /> Remove the stored CA certificate</label> : null}
        <label className="flex items-center gap-2"><input type="checkbox" checked={insecure} onChange={(e: ChangeEvent<HTMLInputElement>) => setInsecure(e.target.checked)} /> Do not verify the server certificate (insecure, tests only)</label>
        <div><button type="submit" disabled={busy} className="btn min-h-[40px] border-accent text-accent">{busy ? "Saving…" : "Save"}</button></div>
      </form>
    </section>
  );
}
