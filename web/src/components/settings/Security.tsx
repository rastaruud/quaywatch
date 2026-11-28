import { useState } from "react";
import { api } from "../../api";
import { Area, Btn, Check, Hint, Intro, Loading, Section, errText, useLoad, type Notify } from "./kit";

interface Sec { require_mfa: boolean; ip_allow: string; local_login: boolean; sso_ready: boolean; your_ip: string; trusted_proxies: string[] }

export function SecurityTab({ notify }: { notify: Notify }) {
  const { data, error, reload } = useLoad<Sec>("/api/security");
  if (!data) return <Loading error={error} />;
  return <SecForm key={JSON.stringify(data)} s={data} notify={notify} reload={reload} />;
}

function SecForm({ s, notify, reload }: { s: Sec; notify: Notify; reload: () => Promise<void> }) {
  const [mfa, setMfa] = useState(s.require_mfa);
  const [ip, setIp] = useState(s.ip_allow);
  const [local, setLocal] = useState(s.local_login);
  const save = async () => {
    try { await api("/api/security", "PUT", { require_mfa: mfa, ip_allow: ip.trim(), local_login: local }); notify("Saved", "ok"); await reload(); } catch (e) { notify(errText(e), "err"); }
  };
  return (
    <div className="flex flex-col gap-4">
      <Intro>These settings decide who can sign in and from where. Check the allowed networks twice: a wrong entry locks you out of the web interface.</Intro>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section id="mfa" title="Two-factor authentication">
          <Hint>Every local account needs a rotating code from an authenticator app. People without it are taken to their account page after signing in and cannot use anything else until it is set up. Accounts from single sign-on follow their provider.</Hint>
          <Check label="Require two-factor authentication for everybody" checked={mfa} onChange={setMfa} />
        </Section>
        <Section id="net" title="Allowed networks">
          <Area label="Addresses allowed to open the web interface" rows={3} value={ip} onChange={setIp} placeholder="10.0.0.0/24" hint="Separate with commas or spaces, e.g. 10.0.0.0/24, 192.168.1.5. Empty = everybody. Agents and webhooks have their own keys and are not affected." />
          <Hint>Your address now: <code>{s.your_ip}</code>. It must be in the list, otherwise you lock yourself out.{s.trusted_proxies.length ? <> Trusted proxies: <code>{s.trusted_proxies.join(", ")}</code></> : <> Behind a reverse proxy set <code>TRUSTED_PROXIES</code> so the real client address is used.</>}</Hint>
        </Section>
        <Section id="pw" title="Password sign-in">
          <Check label="Allow sign-in with user name and password" checked={local} onChange={setLocal} disabled={!s.sso_ready} hint={s.sso_ready ? "Turn this off to force single sign-on. Keep one administrator who can still use the identity provider." : "Switching it off needs working single sign-on first (tab Single sign-on)."} />
        </Section>
      </div>
      <div><Btn kind="primary" onClick={() => void save()}>Save</Btn></div>
    </div>
  );
}
