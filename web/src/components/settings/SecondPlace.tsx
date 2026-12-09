import { useState } from "react";
import { api } from "../../api";
import { ago } from "../../time";
import { Badge, Btn, Field, FormModal, Hint, Intro, Loading, Section, Switch, Table, copyText, errText, useLoad, type Notify } from "./kit";

interface Info { enabled: boolean; secret: string; url: string; probes: { id: number; name: string; url: string; created: number }[] }

export function SecondPlaceTab({ now, notify }: { now: number; notify: Notify }) {
  const { data, error, reload } = useLoad<Info>("/api/second-place");
  const [add, setAdd] = useState(false);
  if (!data) return <Loading error={error} />;
  const fail = (e: unknown) => notify(errText(e), "err");
  const toggle = async () => { try { await api("/api/second-place", "PUT", { enabled: !data.enabled }); await reload(); } catch (e) { fail(e); } };
  const renew = async () => { if (!window.confirm("Create a new key? Every Quaywatch that uses the old key stops getting answers.")) return; try { await api("/api/second-place/key", "POST"); await reload(); } catch (e) { fail(e); } };
  const del = async (id: number, name: string) => { if (!window.confirm(`Remove "${name}"?`)) return; try { await api(`/api/second-place/probes/${id}`, "DELETE"); await reload(); } catch (e) { fail(e); } };
  const test = async (id: number) => { try { const r = await api<{ message: string }>(`/api/second-place/probes/${id}/test`, "POST"); notify(r.message, "ok"); } catch (e) { fail(e); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>A sensor can be told to ask a <b>second place</b> before it reports “down”: another Quaywatch somewhere else checks the same target. Down from both places is really down. Reachable from there means the problem is probably on your side, and the sensor shows yellow instead of red. Turn it on per sensor (ping, port and web checks) with “Ask a second place before reporting down”.</Intro>
      <Section id="sp-ask" title="Places to ask" aside={<Btn kind="primary" onClick={() => setAdd(true)}>Add a second place</Btn>}>
        <Table caption="Second places" head={["Name", "Address", "Added", ""]} empty={data.probes.length ? undefined : "None yet. Sensors with the option keep reporting as before."}>
          {data.probes.map((p) => (
            <tr key={p.id}><td className="font-semibold">{p.name}</td><td className="break-all text-muted">{p.url}</td><td className="text-muted">{ago(p.created, now)}</td>
              <td className="whitespace-nowrap text-right"><Btn label={`Test ${p.name}`} onClick={() => void test(p.id)}>Test</Btn> <Btn kind="danger" label={`Remove ${p.name}`} onClick={() => void del(p.id, p.name)}>Remove</Btn></td></tr>
          ))}
        </Table>
      </Section>
      <Section id="sp-serve" title="Be a second place for another Quaywatch" aside={<><Badge tone={data.enabled ? "ok" : ""}>{data.enabled ? "on" : "off"}</Badge><Switch on={data.enabled} onChange={() => void toggle()} label="Answer requests from other Quaywatch installations" /></>}>
        {data.enabled ? (
          <>
            <div className="flex items-end gap-2"><div className="flex-1"><Field label="Address to enter there" value={data.url.replace(/\/api\/probe$/, "")} readOnly mono /></div><Btn onClick={() => void copyText(data.url.replace(/\/api\/probe$/, ""), notify, "Address")}>Copy</Btn></div>
            <div className="flex items-end gap-2"><div className="flex-1"><Field label="Key to enter there" value={data.secret} readOnly mono /></div><Btn onClick={() => void copyText(data.secret, notify, "Key")}>Copy</Btn><Btn kind="danger" onClick={() => void renew()}>New key</Btn></div>
          </>
        ) : null}
        <Hint>Whoever has the key can make this Quaywatch connect to an address and see whether it answers (ping, port or web request, nothing else, at most 60 a minute). Switch it on only if you need it, and use a key per installation by renewing it when you stop using one.</Hint>
      </Section>
      {add ? <AddForm onClose={() => setAdd(false)} onSaved={async () => { setAdd(false); await reload(); }} /> : null}
    </div>
  );
}

function AddForm({ onClose, onSaved }: { onClose: () => void; onSaved: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState("");
  const save = async () => { await api("/api/second-place/probes", "POST", { name, url, secret }); await onSaved(); };
  return (
    <FormModal title="Add a second place" saveLabel="Add" onClose={onClose} onSave={save}>
      <Field label="Name" value={name} onChange={setName} placeholder="VPS in Frankfurt" />
      <Field label="Address of the other Quaywatch" value={url} onChange={setUrl} placeholder="https://qw.example.org" />
      <Field label="Key (shown on its Second place page)" value={secret} onChange={setSecret} mono />
    </FormModal>
  );
}
