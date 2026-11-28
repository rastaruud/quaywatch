import { useState } from "react";
import { api } from "../../api";
import { isContainer } from "../../derive";
import type { Device } from "../../types";
import { Area, Badge, Btn, Check, Field, FormModal, Hint, Intro, Loading, Modal, Section, Select, Switch, Table, bytes, copyText, errText, numOr, useLoad, type Notify } from "./kit";

interface Host { id: number; name: string; kind: "tcp" | "ssh"; address: string; tls: boolean; ssh_user: string; ssh_port: number; ssh_proxy: string; ssh_sni: string; enabled: boolean; note: string; containers: number; last_error: string; certs: { ca: boolean; cert: boolean; key: boolean } }
interface Row { name: string; size: number; used?: boolean }
interface Df {
  images: { count: number; size: number; unused: number; top: Row[] }; volumes: { count: number; size: number; unused: number; top: Row[] };
  containers: { count: number; size: number; stopped: number; top: Row[] }; build_cache: { count: number; size: number };
}
const BLANK: Omit<Host, "id" | "containers" | "last_error" | "certs"> = { name: "", kind: "tcp", address: "", tls: true, ssh_user: "root", ssh_port: 22, ssh_proxy: "", ssh_sni: "", enabled: true, note: "" };

export function HostsTab({ devices, notify, reload: reloadOverview }: { devices: Device[]; notify: Notify; reload: () => void }) {
  const { data, error, reload } = useLoad<Host[]>("/api/hosts");
  const [edit, setEdit] = useState<Host | "new" | null>(null);
  const [certs, setCerts] = useState<Host | null>(null);
  const [df, setDf] = useState<{ id: number; name: string } | null>(null);
  const [key, setKey] = useState<string | null>(null);
  if (!data) return <Loading error={error} />;
  const local = devices.filter((d) => isContainer(d) && !d.host_name).length;
  const refresh = async () => { await reload(); reloadOverview(); };
  const toggle = async (h: Host) => { try { await api(`/api/hosts/${h.id}`, "PUT", { name: h.name, kind: h.kind, address: h.address, tls: h.tls, ssh_user: h.ssh_user, ssh_port: h.ssh_port, ssh_proxy: h.ssh_proxy, ssh_sni: h.ssh_sni, enabled: !h.enabled, note: h.note }); await refresh(); } catch (e) { notify(errText(e), "err"); } };
  const test = async (h: Host) => { notify("Testing …", "ok"); try { const r = await api<{ ok: boolean; docker?: string; os?: string; arch?: string; containers?: number; error?: string }>(`/api/hosts/${h.id}/test`, "POST"); notify(r.ok ? `Connected: Docker ${r.docker} (${r.os}/${r.arch}), ${r.containers} containers` : "Failed: " + r.error, r.ok ? "ok" : "err"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  const del = async (h: Host) => { if (!window.confirm(`Remove the Docker host "${h.name}"? Its containers, sensors and history disappear from Quaywatch. Nothing is changed on the host itself.`)) return; try { await api(`/api/hosts/${h.id}`, "DELETE"); await refresh(); } catch (e) { notify(errText(e), "err"); } };
  const showKey = async () => { try { setKey((await api<{ public_key: string }>("/api/hosts/ssh-key")).public_key); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Quaywatch watches the Docker engine of this server through the mounted socket. Add more machines here to see and control their containers too: over <b>TCP with TLS</b> (Docker's remote API with client certificates) or over <b>SSH</b>, optionally tunnelled inside <b>TLS 1.3</b> through your reverse proxy (see <code>docs/tls.md</code>).</Intro>
      <div className="flex gap-2"><Btn kind="primary" onClick={() => setEdit("new")}>Add Docker host</Btn><Btn onClick={() => void showKey()}>Show Quaywatch's SSH key</Btn></div>
      <Table caption="Docker hosts" head={["Name", "Type", "Address", "Containers", "Status", "On", ""]}>
        <tr><td className="font-semibold">This server</td><td>local socket</td><td className="text-muted">/var/run/docker.sock</td><td>{local}</td><td><Badge tone="ok">local</Badge></td><td />
          <td className="text-right"><Btn onClick={() => setDf({ id: 0, name: "This server" })}>Disk usage</Btn></td></tr>
        {data.map((h) => (
          <tr key={h.id}>
            <td><span className="font-semibold">{h.name}</span>{h.note ? <div className="text-xs text-muted">{h.note}</div> : null}</td>
            <td>{h.kind === "ssh" ? "SSH" + (h.ssh_proxy ? " in TLS 1.3" : "") : h.tls ? "TCP + TLS" : "TCP (plain)"}</td>
            <td className="text-muted">{h.kind === "ssh" ? `${h.ssh_user}@${h.address}:${h.ssh_port}` : h.address}</td><td>{h.containers}</td>
            <td>{!h.enabled ? <Badge>off</Badge> : h.last_error ? <span title={h.last_error}><Badge tone="bad">error</Badge><div className="max-w-[260px] text-xs text-muted">{h.last_error.slice(0, 120)}</div></span> : <Badge tone="ok">ok</Badge>}</td>
            <td><Switch on={h.enabled} label={`Host ${h.name} enabled`} onChange={() => void toggle(h)} /></td>
            <td className="text-right"><span className="inline-flex flex-wrap justify-end gap-1.5">
              <Btn onClick={() => void test(h)}>Test</Btn><Btn onClick={() => setDf({ id: h.id, name: h.name })}>Disk usage</Btn>
              {h.kind === "tcp" && h.tls ? <Btn onClick={() => setCerts(h)}>{h.certs.ca || h.certs.cert ? "Certs" : "Certs (missing)"}</Btn> : null}
              <Btn onClick={() => setEdit(h)}>Edit</Btn><Btn kind="danger" label={`Remove ${h.name}`} onClick={() => void del(h)}>Remove</Btn></span></td>
          </tr>
        ))}
      </Table>
      <div className="grid gap-4 md:grid-cols-2">
        <Section id="h-tcp" title="Prepare a remote host: TCP + TLS"><Hint>Let the Docker daemon listen on port 2376 with <code>--tlsverify</code>, create a CA, a server and a client certificate, and paste the CA, client certificate and key under “Certs”. <code>tools/make-certs.sh</code> in this package creates them.</Hint></Section>
        <Section id="h-ssh" title="Prepare a remote host: SSH"><Hint>Create a user that may use Docker and add Quaywatch's public key to its <code>~/.ssh/authorized_keys</code>. Nothing else has to be opened except SSH. For “SSH in TLS 1.3” enter the address of your reverse proxy's stream port and the TLS name.</Hint></Section>
      </div>
      {edit ? <HostForm h={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={async (made) => { setEdit(null); await refresh(); if (made?.kind === "tcp" && made.tls) setCerts(made); else if (made?.kind === "ssh") void showKey(); }} /> : null}
      {certs ? <CertsForm h={certs} notify={notify} onClose={() => setCerts(null)} onSaved={async () => { setCerts(null); await refresh(); }} /> : null}
      {df ? <DiskUsage id={df.id} name={df.name} notify={notify} onClose={() => setDf(null)} /> : null}
      {key !== null ? (
        <Modal title="Quaywatch's SSH key" onClose={() => setKey(null)}>
          <Hint>Add this line to <code>~/.ssh/authorized_keys</code> of the SSH user on each Docker host. The private key never leaves the Quaywatch data folder. Tip: <code>restrict,command="docker system dial-stdio" ssh-ed25519 …</code> allows only the Docker connection.</Hint>
          <Area label="Public key" rows={4} readOnly value={key} />
          <div className="flex justify-end gap-2"><Btn onClick={() => void copyText(key, notify, "Public key")}>Copy</Btn><Btn kind="primary" onClick={() => setKey(null)}>Close</Btn></div>
        </Modal>
      ) : null}
    </div>
  );
}

function HostForm({ h, onClose, onSaved }: { h: Host | null; onClose: () => void; onSaved: (made?: Host) => Promise<void> }) {
  const [f, setF] = useState(h ?? BLANK);
  const set = <K extends keyof typeof BLANK>(k: K, v: (typeof BLANK)[K]) => setF({ ...f, [k]: v });
  const save = async () => {
    const body = { ...f, address: f.address, ssh_user: f.ssh_user || "root", ssh_port: f.ssh_port || 22, ssh_proxy: f.kind === "ssh" ? f.ssh_proxy : "", ssh_sni: f.kind === "ssh" ? f.ssh_sni : "" };
    const r = await (h ? api<Host>(`/api/hosts/${h.id}`, "PUT", body) : api<Host>("/api/hosts", "POST", body));
    await onSaved(h ? undefined : r);
  };
  return (
    <FormModal title={h ? "Edit Docker host" : "Add Docker host"} onClose={onClose} onSave={save} wide>
      <Field label="Name" value={f.name} onChange={(v) => set("name", v)} placeholder="NAS" />
      <Select label="Connection" value={f.kind} onChange={(v) => set("kind", v as "tcp" | "ssh")} options={[["tcp", "Docker API over TCP (TLS recommended)"], ["ssh", "SSH"]]} />
      {f.kind === "tcp" ? (
        <>
          <Field label="Address (host:port)" value={f.address} onChange={(v) => set("address", v)} placeholder="10.0.0.50:2376" />
          <Check label="Use TLS (client certificate), strongly recommended" checked={f.tls} onChange={(v) => set("tls", v)} hint="Without TLS anybody who can reach the port controls the host. Only use plain TCP in an isolated network." />
        </>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-3"><Field label="Host" value={f.address} onChange={(v) => set("address", v)} placeholder="nas.example.com" /><Field label="SSH user" value={f.ssh_user} onChange={(v) => set("ssh_user", v)} /><Field label="SSH port" type="number" min={1} max={65535} value={f.ssh_port} onChange={(v) => set("ssh_port", numOr(v, 22))} /></div>
          <details open={!!f.ssh_proxy}><summary className="cursor-pointer text-sm text-muted">SSH inside TLS 1.3 (through your reverse proxy)</summary>
            <div className="mt-2 flex flex-col gap-3"><Field label="TLS front (host:port, e.g. the proxy stream port)" value={f.ssh_proxy} onChange={(v) => set("ssh_proxy", v)} placeholder="ssh.example.com:443" /><Field label="TLS server name (SNI; blank = the host above)" value={f.ssh_sni} onChange={(v) => set("ssh_sni", v)} /></div></details>
          <Hint>Add Quaywatch's public key to the user's authorized_keys. The first connection trusts the host key and remembers it.</Hint>
        </>
      )}
      <Field label="Note (optional)" value={f.note} onChange={(v) => set("note", v)} />
      <Check label="Enabled" checked={f.enabled} onChange={(v) => set("enabled", v)} />
    </FormModal>
  );
}

function CertsForm({ h, notify, onClose, onSaved }: { h: Host; notify: Notify; onClose: () => void; onSaved: () => Promise<void> }) {
  const [ca, setCa] = useState("");
  const [cert, setCert] = useState("");
  const [key, setKey] = useState("");
  const st = (b: boolean) => (b ? "stored" : "missing");
  const save = async () => { await api(`/api/hosts/${h.id}/certs`, "PUT", { ca, cert, key }); notify("Certificates saved", "ok"); await onSaved(); };
  const clear = async () => { if (!window.confirm("Remove the stored certificates?")) return; try { await api(`/api/hosts/${h.id}/certs`, "DELETE"); await onSaved(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <FormModal title={`Certificates for ${h.name}`} onClose={onClose} onSave={save} wide>
      <Hint>Paste the PEM text. Stored files are readable only by Quaywatch and are never shown again. Leave a field empty to keep what is stored.</Hint>
      <Area label={`CA certificate (${st(h.certs.ca)})`} rows={4} value={ca} onChange={setCa} placeholder="-----BEGIN CERTIFICATE-----" />
      <Area label={`Client certificate (${st(h.certs.cert)})`} rows={4} value={cert} onChange={setCert} placeholder="-----BEGIN CERTIFICATE-----" />
      <Area label={`Client key (${st(h.certs.key)})`} rows={4} value={key} onChange={setKey} placeholder="-----BEGIN PRIVATE KEY-----" />
      <div><Btn kind="danger" onClick={() => void clear()}>Remove all</Btn></div>
    </FormModal>
  );
}

function DiskUsage({ id, name, notify, onClose }: { id: number; name: string; notify: Notify; onClose: () => void }) {
  const { data, error, reload } = useLoad<Df>("/api/docker/df" + (id ? `?host=${id}` : ""));
  const prune = async (what: string, ask: string, all = false) => {
    if (!window.confirm(ask)) return;
    try { const r = await api<{ removed: number; reclaimed: number }>("/api/docker/prune", "POST", { what, host: id || null, all_images: all }); notify(`${r.removed} removed, ${bytes(r.reclaimed)} freed`, "ok"); await reload(); } catch (e) { notify(errText(e), "err"); }
  };
  const top = (rows: Row[], label: string) => rows.length ? (
    <ul className="m-0 list-none p-0 text-xs text-muted">{rows.slice(0, 8).map((r) => <li key={r.name} className="flex justify-between gap-3 border-b border-line py-1 last:border-b-0"><span className="truncate" title={r.name}>{r.name}{r.used === false ? " (unused)" : ""}</span><span>{bytes(r.size)}</span></li>)}<li className="sr-only">{label}</li></ul>
  ) : null;
  return (
    <Modal title={`Disk usage: ${name}`} onClose={onClose} wide>
      {!data ? <Loading error={error} /> : (
        <div className="flex flex-col gap-3">
          <Section id="du-i" title="Images" aside={<span className="flex gap-1.5"><Btn onClick={() => void prune("images", "Remove untagged (dangling) images?")}>Prune dangling</Btn><Btn kind="danger" onClick={() => void prune("images", "Remove EVERY image that no container uses?", true)}>Prune all unused</Btn></span>}>
            <Hint>{data.images.count} images, {bytes(data.images.size)}, unused {bytes(data.images.unused)}</Hint>{top(data.images.top, "Largest images")}</Section>
          <Section id="du-v" title="Volumes" aside={<Btn kind="danger" onClick={() => void prune("volumes", "Remove all volumes that no container uses?\nTheir data is deleted for good.")}>Prune unused volumes</Btn>}>
            <Hint>{data.volumes.count} volumes, {bytes(data.volumes.size)}, unused {bytes(data.volumes.unused)}</Hint>{top(data.volumes.top, "Largest volumes")}</Section>
          <Section id="du-c" title="Containers" aside={<Btn kind="danger" onClick={() => void prune("containers", "Remove ALL stopped containers?")}>Prune stopped</Btn>}>
            <Hint>{data.containers.count} containers, writable layers {bytes(data.containers.size)}, {data.containers.stopped} stopped</Hint>{top(data.containers.top, "Largest writable layers")}</Section>
          <Section id="du-b" title="Build cache and networks" aside={<span className="flex gap-1.5"><Btn onClick={() => void prune("builder", "Remove the build cache?")}>Prune build cache</Btn><Btn onClick={() => void prune("networks", "Remove unused networks?")}>Prune networks</Btn></span>}>
            <Hint>{data.build_cache.count} entries, {bytes(data.build_cache.size)}</Hint></Section>
        </div>
      )}
      <div className="flex justify-end"><Btn kind="primary" onClick={onClose}>Close</Btn></div>
    </Modal>
  );
}
