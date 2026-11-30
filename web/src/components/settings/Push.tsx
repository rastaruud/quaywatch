import { useEffect, useState } from "react";
import { api } from "../../api";
import { Badge, Btn, Field, Hint, Section, Table, errText, useLoad, when, type Notify } from "./kit";

interface Sub { id: number; label: string; ua: string; who: string; created: number; last_ok: number | null; last_error: string; fp: string }
interface PushInfo { public_key: string; subscriptions: Sub[]; channel: { id: number; enabled: boolean; states: string } | null }

const toBytes = (b64: string) => {
  const s = (b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
};
async function fingerprint(endpoint: string): Promise<string> {
  const h = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(endpoint));
  return Array.from(new Uint8Array(h)).map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
}
const guessName = () => {
  const ua = navigator.userAgent;
  const os = /iPhone|iPad/.test(ua) ? "iPhone" : /Android/.test(ua) ? "Android phone" : /Windows/.test(ua) ? "Windows PC" : /Mac/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux PC" : "Browser";
  const br = /Firefox/.test(ua) ? "Firefox" : /Edg\//.test(ua) ? "Edge" : /Chrome/.test(ua) ? "Chrome" : /Safari/.test(ua) ? "Safari" : "";
  return br ? `${os} (${br})` : os;
};

/** What this browser can do, in plain words (null = everything needed is there). */
export function pushProblem(): string | null {
  if (!window.isSecureContext) return "This page is not opened through HTTPS. Browsers only allow notifications on https:// addresses (or localhost). Open Quaywatch through your reverse proxy, for example the Traefik address.";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    return /iPhone|iPad/.test(navigator.userAgent) ? "On an iPhone or iPad, first add Quaywatch to the home screen (Share › Add to Home Screen), open it from there, then come back to this page." : "This browser cannot receive push notifications.";
  }
  return null;
}

export function PhoneNotifications({ notify, onChanged }: { notify: Notify; onChanged?: () => void }) {
  const { data, error, reload } = useLoad<PushInfo>("/api/push");
  const [mine, setMine] = useState<string | null>(null);      // fingerprint of this browser's subscription
  const [name, setName] = useState(guessName());
  const [busy, setBusy] = useState(false);
  const problem = pushProblem();
  useEffect(() => {
    if (problem) return;
    let live = true;
    void navigator.serviceWorker.ready.then((r) => r.pushManager.getSubscription()).then(async (s) => { if (live) setMine(s ? await fingerprint(s.endpoint) : null); }).catch(() => undefined);
    return () => { live = false; };
  }, [problem, data]);
  if (!data) return <Section id="push" title="Phone notifications"><span className="text-sm text-muted">{error || "Loading…"}</span></Section>;
  const here = data.subscriptions.find((s) => s.fp === mine) ?? null;

  const enable = async () => {
    setBusy(true);
    try {
      const reg = await navigator.serviceWorker.ready;
      if ((await Notification.requestPermission()) !== "granted") throw new Error("Notifications are blocked for this site. Allow them in the browser or phone settings, then try again.");
      const old = await reg.pushManager.getSubscription();
      if (old) await old.unsubscribe();                                   // a key from an earlier installation would be rejected
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: toBytes(data.public_key) });
      const j = sub.toJSON();
      const r = await api<{ channel_created: boolean }>("/api/push/subscribe", "POST", { endpoint: j.endpoint, keys: j.keys, label: name.trim() || guessName() });
      notify(r.channel_created ? "Notifications are on. A channel “Phone notifications” was added below." : "Notifications are on for this device", "ok");
      await reload(); onChanged?.();
    } catch (e) { notify(errText(e), "err"); } finally { setBusy(false); }
  };
  const disable = async (s: Sub) => {
    setBusy(true);
    try {
      if (s.fp === mine) { const sub = await (await navigator.serviceWorker.ready).pushManager.getSubscription(); await sub?.unsubscribe(); }
      await api(`/api/push/${s.id}`, "DELETE");
      await reload();
    } catch (e) { notify(errText(e), "err"); } finally { setBusy(false); }
  };
  const test = async (s?: Sub) => {
    try {
      const r = await api<{ results: { ok: boolean; label: string; text: string }[] }>("/api/push/test", "POST", { id: s?.id ?? 0 });
      const bad = r.results.filter((x) => !x.ok);
      if (bad.length) notify(bad.map((x) => `${x.label}: ${x.text}`).join("; "), "err"); else notify("Test sent. It should appear within a few seconds.", "ok");
      await reload();
    } catch (e) { notify(errText(e), "err"); }
  };
  return (
    <Section id="push" title="Phone notifications">
      <Hint>Alerts appear on your phone or computer like any app notification, without Telegram, ntfy or another account. They travel through the push service of your browser (Google, Apple, Mozilla or Microsoft), encrypted: it only sees an unreadable message. Each device must be set up once from its own browser.</Hint>
      {problem ? <div role="note" className="rounded-lg border border-warn-line bg-warn-bg p-3 text-sm text-warn-fg">{problem}</div> : (
        <div className="flex flex-wrap items-end gap-2">
          {here ? (
            <><Badge tone="ok">on for this device: {here.label}</Badge><Btn disabled={busy} onClick={() => void disable(here)}>Turn off for this device</Btn></>
          ) : (
            <><div className="w-56"><Field label="Name of this device" value={name} onChange={setName} /></div><Btn kind="primary" disabled={busy} onClick={() => void enable()}>Turn on for this device</Btn></>
          )}
        </div>
      )}
      <Table caption="Devices that receive notifications" head={["Device", "Added by", "Last delivered", ""]} empty={data.subscriptions.length ? undefined : "No device yet."}>
        {data.subscriptions.map((s) => (
          <tr key={s.id}>
            <td className="font-semibold">{s.label}{s.fp === mine ? <> <Badge>this device</Badge></> : null}</td>
            <td className="text-muted">{s.who || "-"}</td>
            <td className={s.last_error ? "text-down-fg" : "text-muted"}>{s.last_error || when(s.last_ok)}</td>
            <td className="whitespace-nowrap text-right"><span className="inline-flex gap-1.5"><Btn onClick={() => void test(s)} label={`Send test to ${s.label}`}>Test</Btn><Btn kind="danger" onClick={() => void disable(s)} label={`Remove ${s.label}`}>Remove</Btn></span></td>
          </tr>
        ))}
      </Table>
      {data.subscriptions.length && !data.channel ? <Hint>No notification channel of type <b>webpush</b> exists yet: add one below so alerts are sent.</Hint> : null}
    </Section>
  );
}
