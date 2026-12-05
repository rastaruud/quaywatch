import { useState } from "react";
import { api } from "../../api";
import type { Device } from "../../types";
import { Area, Badge, Btn, Check, CheckList, Field, FormModal, Hint, Intro, Loading, Section, Select, Switch, Table, errText, numOr, useLoad, type Notify } from "./kit";

interface Smtp { configured: boolean; host: string; port: number; security: string; user: string; password: string; from_addr: string; verify: boolean }
interface UpdDigest { mode: string; day: number; hour: number; waiting: number }
interface Rep { mode: string; to: string; fallback_to: string; csv: boolean; pdf: boolean; last: string; next_month: string; mail_ready: boolean; hour: number }
interface Digest { mode: string; to: string; hour: number; base_url: string }
interface Rule { id: number; name: string; enabled: boolean; scope: string; scope_value: string; states: string; recipients: string; delay_min: number; cooldown_min: number; escalate_min: number; escalate_to: string; subject: string; body: string }
const PLACEHOLDERS = ["name", "device", "sensor", "old", "new", "STATE", "message", "time", "url", "value", "type", "stack", "tags", "duration", "runbook"];
const DEF_SUBJECT = "[{name}] {device} / {sensor} is {STATE}";
const DEF_BODY = "{device} / {sensor}\nStatus: {old} -> {new}\n{message}\n\nSince: {time}\n{url}";
const scopeText = (r: Rule) => ({ all: "everything", device: "device " + r.scope_value, tag: "tag " + r.scope_value, stack: "stack " + r.scope_value, type: "sensor type " + r.scope_value } as Record<string, string>)[r.scope] ?? r.scope;

export function MailTab({ devices, types, notify }: { devices: Device[]; types: Record<string, { label: string }>; notify: Notify }) {
  const smtp = useLoad<Smtp>("/api/smtp");
  const dig = useLoad<Digest>("/api/mail/digest");
  const rules = useLoad<Rule[]>("/api/alert-rules");
  const upd = useLoad<UpdDigest>("/api/mail/updates-digest");
  const rep = useLoad<Rep>("/api/report");
  const [edit, setEdit] = useState<Rule | "new" | null>(null);
  if (!smtp.data || !dig.data || !rules.data || !upd.data || !rep.data) return <Loading error={smtp.error || dig.error || rules.error || rep.error} />;
  const toggle = async (r: Rule) => { try { await api(`/api/alert-rules/${r.id}`, "PUT", { ...r, enabled: !r.enabled }); await rules.reload(); } catch (e) { notify(errText(e), "err"); } };
  const test = async (r: Rule) => { try { const x = await api<{ to: string }>(`/api/alert-rules/${r.id}/test`, "POST"); notify(`Test mail sent to ${x.to}`, "ok"); } catch (e) { notify(errText(e), "err"); } };
  const del = async (r: Rule) => { if (!window.confirm(`Delete the rule "${r.name}"?`)) return; try { await api(`/api/alert-rules/${r.id}`, "DELETE"); await rules.reload(); } catch (e) { notify(errText(e), "err"); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Define who gets an e-mail when, and what it says. A <b>rule</b> picks sensors (everything, one device, a tag, a stack or a sensor type), the states that trigger it, the recipients and the text. Messages stay quiet during maintenance and while a device it depends on is down.</Intro>
      <div className="grid gap-4 lg:grid-cols-2">
        <SmtpBox smtp={smtp.data} notify={notify} onSaved={smtp.reload} />
        <div className="flex flex-col gap-4">
          <BaseBox dig={dig.data} notify={notify} />
          <DigestBox dig={dig.data} notify={notify} />
          <UpdatesBox upd={upd.data} notify={notify} />
          <ReportBox rep={rep.data} notify={notify} onSaved={rep.reload} />
        </div>
      </div>
      <div className="flex items-center gap-3"><h2 className="m-0 flex-1 text-[15px] font-bold">Alert rules</h2><Btn kind="primary" onClick={() => setEdit("new")}>Add rule</Btn></div>
      <Table caption="Alert rules" head={["Rule", "Applies to", "States", "Recipients", "Timing", "On", ""]} empty={rules.data.length ? undefined : "No rules yet. Without a rule, e-mail is only sent by notification channels of type “email”."}>
        {rules.data.map((r) => (
          <tr key={r.id}>
            <td className="font-semibold">{r.name}</td><td>{scopeText(r)}</td><td>{r.states.replace(/,/g, ", ")}</td><td className="max-w-[220px] truncate" title={r.recipients}>{r.recipients.replace(/,/g, ", ")}</td>
            <td className="text-muted">{r.delay_min ? `after ${r.delay_min} min` : "immediately"}{r.cooldown_min ? ` · every ${r.cooldown_min} min at most` : ""}{r.escalate_min ? ` · escalate after ${r.escalate_min} min` : ""}</td>
            <td><Switch on={r.enabled} label={`Rule ${r.name} enabled`} onChange={() => void toggle(r)} /></td>
            <td className="whitespace-nowrap text-right"><span className="inline-flex gap-1.5"><Btn onClick={() => void test(r)}>Test</Btn><Btn onClick={() => setEdit(r)}>Edit</Btn><Btn kind="danger" label={`Delete ${r.name}`} onClick={() => void del(r)}>Delete</Btn></span></td>
          </tr>
        ))}
      </Table>
      {edit ? <RuleForm r={edit === "new" ? null : edit} devices={devices} types={types} onClose={() => setEdit(null)} onSaved={async () => { setEdit(null); await rules.reload(); }} /> : null}
    </div>
  );
}

function SmtpBox({ smtp, notify, onSaved }: { smtp: Smtp; notify: Notify; onSaved: () => Promise<void> }) {
  const [f, setF] = useState(smtp);
  const [to, setTo] = useState("");
  const set = <K extends keyof Smtp>(k: K, v: Smtp[K]) => setF({ ...f, [k]: v });
  const save = async () => { try { await api("/api/smtp", "PUT", { host: f.host, port: numOr(String(f.port), 587), security: f.security, user: f.user, password: f.password, from_addr: f.from_addr, verify: f.verify }); notify("Mail server saved", "ok"); await onSaved(); } catch (e) { notify(errText(e), "err"); } };
  const test = async () => { notify("Sending …", "ok"); try { await api("/api/smtp/test", "POST", { to }); notify("Test mail sent. Check the inbox.", "ok"); } catch (e) { notify(errText(e), "err"); } };
  return (
    <Section id="smtp" title="Mail server" aside={<Badge tone={smtp.configured ? "ok" : "warn"}>{smtp.configured ? "configured" : "not configured"}</Badge>}>
      <div className="grid grid-cols-[1fr_110px] gap-3"><Field label="SMTP server" value={f.host} onChange={(v) => set("host", v)} placeholder="smtp.example.com" /><Field label="Port" type="number" value={f.port} onChange={(v) => set("port", numOr(v, 587))} /></div>
      <Select label="Encryption" value={f.security} onChange={(v) => set("security", v)} options={[["starttls", "STARTTLS (port 587)"], ["ssl", "SSL/TLS (port 465)"], ["none", "None (port 25, not recommended)"]]} />
      <Field label="User name (if the server needs a login)" value={f.user} onChange={(v) => set("user", v)} />
      <Field label="Password" type="password" value={f.password} onChange={(v) => set("password", v)} />
      <Field label="Sender address" value={f.from_addr} onChange={(v) => set("from_addr", v)} placeholder="Quaywatch <monitor@example.com>" />
      <Check label="Verify the server's certificate" checked={f.verify} onChange={(v) => set("verify", v)} />
      <div><Btn kind="primary" onClick={() => void save()}>Save</Btn></div>
      <div className="flex flex-wrap items-end gap-2"><div className="min-w-[200px] flex-1"><Field label="Send a test mail to" value={to} onChange={setTo} placeholder="you@example.com" /></div><Btn onClick={() => void test()}>Send test</Btn></div>
    </Section>
  );
}

function BaseBox({ dig, notify }: { dig: Digest; notify: Notify }) {
  const [u, setU] = useState(dig.base_url);
  const save = async () => { try { await api("/api/mail/base-url", "PUT", { base_url: u }); notify("Saved", "ok"); } catch (e) { notify(errText(e), "err"); } };
  return (
    <Section id="base" title="Links in mails">
      <Field label="Public address" value={u} onChange={setU} placeholder="https://quaywatch.example.com" hint="Mails contain a link to the sensor. Enter the address you open Quaywatch with." />
      <div><Btn kind="primary" onClick={() => void save()}>Save</Btn></div>
    </Section>
  );
}

function DigestBox({ dig, notify }: { dig: Digest; notify: Notify }) {
  const [mode, setMode] = useState(dig.mode);
  const [to, setTo] = useState(dig.to);
  const [hour, setHour] = useState(dig.hour);
  const save = async () => { try { await api("/api/mail/digest", "PUT", { mode, to, hour }); notify("Saved", "ok"); } catch (e) { notify(errText(e), "err"); } };
  const test = async () => { notify("Sending …", "ok"); try { await api("/api/mail/digest-test", "POST", { to }); notify("Sample sent", "ok"); } catch (e) { notify(errText(e), "err"); } };
  return (
    <Section id="digest" title="Summary mail">
      <Hint>A regular overview: current state, outages and availability of the last days.</Hint>
      <Select label="Send" value={mode} onChange={setMode} options={[["off", "Never"], ["daily", "Every day"], ["weekly", "Every Monday"]]} />
      <Field label="Recipients (comma separated)" value={to} onChange={setTo} placeholder="you@example.com, team@example.com" />
      <Select label="At (server time)" value={hour} onChange={(v) => setHour(Number(v))} options={Array.from({ length: 24 }, (_, h) => [h, `${String(h).padStart(2, "0")}:00`] as [number, string])} />
      <div className="flex gap-2"><Btn kind="primary" onClick={() => void save()}>Save</Btn><Btn onClick={() => void test()}>Send a sample now</Btn></div>
    </Section>
  );
}

function UpdatesBox({ upd, notify }: { upd: UpdDigest; notify: Notify }) {
  const [mode, setMode] = useState(upd.mode);
  const [day, setDay] = useState(upd.day);
  const [hour, setHour] = useState(upd.hour);
  const save = async () => { try { await api("/api/mail/updates-digest", "PUT", { mode, day, hour }); notify("Saved", "ok"); } catch (e) { notify(errText(e), "err"); } };
  const now = async () => { try { const r = await api<{ sent: boolean; message: string }>("/api/mail/updates-digest/send", "POST"); notify(r.sent ? `Sent: ${r.message}` : r.message, "ok"); } catch (e) { notify(errText(e), "err"); } };
  const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
  return (
    <Section id="updates-digest" title="Weekly image update list">
      <Hint>One message with all containers that have a newer image waiting ({upd.waiting} right now), instead of looking at the Updates chip. It goes to every notification channel (ntfy, Telegram …) and, when mail is set up, to the summary-mail recipients above. Nothing is sent when no update is waiting.</Hint>
      <Select label="Send" value={mode} onChange={setMode} options={[["off", "Never"], ["weekly", "Once a week"]]} />
      {mode === "weekly" ? (
        <div className="grid grid-cols-2 gap-3">
          <Select label="On" value={day} onChange={(v) => setDay(Number(v))} options={days.map((d, i) => [i, d] as [number, string])} />
          <Select label="At (server time)" value={hour} onChange={(v) => setHour(Number(v))} options={Array.from({ length: 24 }, (_, h) => [h, `${String(h).padStart(2, "0")}:00`] as [number, string])} />
        </div>
      ) : null}
      <div className="flex gap-2"><Btn kind="primary" onClick={() => void save()}>Save</Btn><Btn onClick={() => void now()}>Send the list now</Btn></div>
    </Section>
  );
}

function lastMonths(n: number): [string, string][] {
  const out: [string, string][] = [];
  const d = new Date(); d.setDate(1);
  for (let i = 0; i < n; i++) {
    d.setMonth(d.getMonth() - 1);
    const ym = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    out.push([ym, d.toLocaleString("en", { month: "long", year: "numeric" })]);
  }
  return out;
}

function ReportBox({ rep, notify, onSaved }: { rep: Rep; notify: Notify; onSaved: () => Promise<void> }) {
  const [mode, setMode] = useState(rep.mode);
  const [to, setTo] = useState(rep.to);
  const [csv, setCsv] = useState(rep.csv);
  const [pdf, setPdf] = useState(rep.pdf);
  const months = lastMonths(12);
  const [month, setMonth] = useState(months[0][0]);
  const save = async () => { try { await api("/api/report", "PUT", { mode, to, csv, pdf }); notify("Saved", "ok"); await onSaved(); } catch (e) { notify(errText(e), "err"); } };
  const send = async () => { try { const r = await api<{ month: string; to: string[] }>("/api/report/send", "POST", { month }); notify(`Report for ${r.month} sent to ${r.to.join(", ")}`, "ok"); } catch (e) { notify(errText(e), "err"); } };
  return (
    <Section id="monthly-report" title="Monthly availability report">
      <Hint>Availability of every ping, web, port, container and agent sensor for a whole month, with incidents and estimated downtime. Sent on the 1st at {String(rep.hour).padStart(2, "0")}:00 server time (or later in the first week if Quaywatch was not running). Warnings count as available. Months before this version existed are estimated from hourly data and marked “~”.</Hint>
      {!rep.mail_ready ? <Hint>No mail server is set up yet. Fill in the mail server box first.</Hint> : null}
      <Select label="Send" value={mode} onChange={setMode} options={[["off", "Never"], ["monthly", "Every month"]]} />
      <Field label="Recipients (blank = the summary-mail recipients)" value={to} onChange={setTo} placeholder={rep.fallback_to || "you@example.com"} />
      <div className="flex flex-wrap gap-4"><Check label="PDF attachment" checked={pdf} onChange={setPdf} /><Check label="CSV attachment" checked={csv} onChange={setCsv} /></div>
      <div className="flex flex-wrap gap-2"><Btn kind="primary" onClick={() => void save()}>Save</Btn></div>
      <div className="flex flex-wrap items-end gap-2 border-t border-line pt-3">
        <Select label="Month" value={month} onChange={setMonth} options={months} />
        <a className="btn min-h-[40px]" href={`/api/report/download?month=${month}&format=pdf`}>Download PDF</a>
        <a className="btn min-h-[40px]" href={`/api/report/download?month=${month}&format=csv`}>Download CSV</a>
        <Btn onClick={() => void send()}>Mail it now</Btn>
      </div>
    </Section>
  );
}

function RuleForm({ r, devices, types, onClose, onSaved }: { r: Rule | null; devices: Device[]; types: Record<string, { label: string }>; onClose: () => void; onSaved: () => Promise<void> }) {
  const [f, setF] = useState<Omit<Rule, "id">>(r ?? { name: "", enabled: true, scope: "all", scope_value: "", states: "down,warning,up", recipients: "", delay_min: 0, cooldown_min: 0, escalate_min: 0, escalate_to: "", subject: "", body: "" });
  const set = <K extends keyof Rule>(k: K, v: Rule[K]) => setF({ ...f, [k]: v });
  const stacks = [...new Set(devices.map((d) => d.grp).filter((g): g is string => !!g))].sort();
  const save = async () => { await (r ? api(`/api/alert-rules/${r.id}`, "PUT", f) : api("/api/alert-rules", "POST", f)); await onSaved(); };
  const sc = f.scope;
  return (
    <FormModal title={r ? "Edit alert rule" : "Add alert rule"} onClose={onClose} onSave={save} wide>
      <Field label="Name" value={f.name} onChange={(v) => set("name", v)} placeholder="Production problems" />
      <div className="grid gap-3 sm:grid-cols-2">
        <Select label="Applies to" value={sc} onChange={(v) => setF({ ...f, scope: v, scope_value: "" })} options={[["all", "Everything"], ["device", "One device"], ["tag", "Devices with a tag"], ["stack", "A compose stack"], ["type", "A sensor type"]]} />
        {sc === "device" ? <Select label="Device" value={f.scope_value} onChange={(v) => set("scope_value", v)} options={[["", "– choose –"], ...devices.map((d) => [d.name, d.name] as [string, string])]} />
          : sc === "stack" ? <Select label="Stack" value={f.scope_value} onChange={(v) => set("scope_value", v)} options={[["", "– choose –"], ...stacks.map((s) => [s, s] as [string, string])]} />
          : sc === "type" ? <Select label="Sensor type" value={f.scope_value} onChange={(v) => set("scope_value", v)} options={[["", "– choose –"], ...Object.entries(types).map(([k, t]) => [k, t.label] as [string, string])]} />
          : sc === "tag" ? <Field label="Tag" value={f.scope_value} onChange={(v) => set("scope_value", v)} placeholder="prod" /> : <span />}
      </div>
      <CheckList label="Send when a sensor changes to" all={[["down", "down"], ["warning", "warning"], ["up", "up (recovery)"]]} value={f.states} onChange={(v) => set("states", v)} />
      <Field label="Recipients (comma separated)" value={f.recipients} onChange={(v) => set("recipients", v)} placeholder="you@example.com, oncall@example.com" />
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Only if it lasts … min" type="number" min={0} max={1440} value={f.delay_min} onChange={(v) => set("delay_min", numOr(v, 0))} />
        <Field label="At most one mail per … min" type="number" min={0} max={10080} value={f.cooldown_min} onChange={(v) => set("cooldown_min", numOr(v, 0))} />
      </div>
      <Hint>“Only if it lasts” avoids mails for short blips. A recovery mail is only sent after a problem mail was sent.</Hint>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Escalate after … min (0 = off)" type="number" min={0} max={10080} value={f.escalate_min} onChange={(v) => set("escalate_min", numOr(v, 0))} />
        <Field label="…to these recipients" value={f.escalate_to} onChange={(v) => set("escalate_to", v)} />
      </div>
      <Field label="Subject" value={f.subject} onChange={(v) => set("subject", v)} placeholder={DEF_SUBJECT} />
      <Area label="Text" rows={7} value={f.body} onChange={(v) => set("body", v)} placeholder={DEF_BODY} hint={<>Placeholders: {PLACEHOLDERS.map((p) => <code key={p} className="mr-1">{`{${p}}`}</code>)}. Empty fields use the defaults shown in grey.</>} />
      <Check label="Enabled" checked={f.enabled} onChange={(v) => set("enabled", v)} />
    </FormModal>
  );
}
