import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { ago } from "../time";
import { createPasskey, passkeyError, passkeysSupported } from "../webauthn";
import { ThemeChoice } from "./ThemeChoice";
import { Badge, Btn, Field, FormModal, Modal, Table, copyText, errText, useLoad, when, Loading, type Notify } from "./settings/kit";

interface Me { user: string; role: string; kind: string; email?: string; source?: string; totp_enabled?: boolean; recovery_left?: number; passkeys?: number; can_password?: boolean; last_login?: number | null; must_setup_mfa?: boolean; require_mfa: boolean }
interface Sess { sid: string; ua: string; ip: string; last_seen: number; created: number; current: boolean }
interface Keys { available: boolean; passkeys: { id: number; name: string; created: number; last_used: number | null; synced?: boolean }[] }

function browserName(ua: string): string {
  const b = /Edg\//.test(ua) ? "Edge" : /OPR\//.test(ua) ? "Opera" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : /curl|python|node|wget/i.test(ua) ? "Script" : "Browser";
  const o = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "";
  return b + (o ? " on " + o : "");
}
const Box = ({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) => (
  <section aria-label={title} className="card flex flex-col gap-3 p-4"><div className="flex flex-wrap items-center gap-2"><h2 className="m-0 flex-1 text-base font-bold">{title}</h2>{aside}</div>{children}</section>
);

export function AccountPage({ now, notify }: { now: number; notify: Notify }) {
  const me = useLoad<Me>("/api/me");
  const sess = useLoad<Sess[]>("/api/me/sessions");
  const keys = useLoad<Keys>("/api/me/passkeys");
  const [dlg, setDlg] = useState<"pw" | "mfa" | "off" | "codes" | "pk" | null>(null);
  const [codes, setCodes] = useState<{ list: string[]; fresh: boolean } | null>(null);
  const reloadAll = useCallback(() => { void me.reload(); void sess.reload(); void keys.reload(); }, [me, sess, keys]);
  const m = me.data;
  useEffect(() => { document.title = "My account"; }, []);
  if (!m) return <Loading error={me.error} />;
  const isUser = m.kind === "user";
  const sso = m.source === "oidc";
  const local = m.source === "local" || m.source === "env";
  const forced = !!m.must_setup_mfa;
  const finishForced = () => { if (forced) { window.location.hash = "#/"; window.location.reload(); } else reloadAll(); };
  const k = keys.data;
  const pkWhy = keys.error ? `The passkey list could not be loaded: ${keys.error}`
    : k && !k.available ? "Passkeys are not available: the server is missing the Python package “cryptography”. Rebuild the image with docker compose build --no-cache."
    : !passkeysSupported() ? `This browser only offers passkeys on a secure address, and you opened this page on ${window.location.origin}. Open Quaywatch through its https:// address (for example the Traefik URL) to add a passkey.` : "";
  const pkReady = !!k && !pkWhy;

  const revoke = async (sid: string) => { try { await api(`/api/me/sessions/${sid}`, "DELETE"); void sess.reload(); } catch (e) { notify(errText(e), "err"); } };
  const revokeOthers = async () => { if (!window.confirm("Sign out every other session of your account?")) return; try { await api("/api/me/sessions-others", "POST"); void sess.reload(); notify("Other sessions signed out", "ok"); } catch (e) { notify(errText(e), "err"); } };
  const rename = async (id: number, cur: string) => { const n = window.prompt("New name for this passkey", cur); if (!n?.trim()) return; try { await api(`/api/me/passkeys/${id}`, "PUT", { name: n.trim() }); void keys.reload(); } catch (e) { notify(errText(e), "err"); } };
  const remove = async (id: number, name: string) => {
    if (!window.confirm(`Remove the passkey “${name}”? You can no longer sign in with it (delete it in your device's passkey list as well).`)) return;
    try { await api(`/api/me/passkeys/${id}`, "DELETE"); reloadAll(); } catch (e) { notify(errText(e), "err"); }
  };

  return (
    <div className="flex max-w-4xl flex-col gap-4">
      {forced ? <div role="alert" className="card border-warn-line bg-warn-bg p-4 text-sm text-warn-fg"><b>Two-factor authentication is required.</b> An administrator requires it for every account. Set up an authenticator app or add a passkey to continue.</div> : null}
      <Box title="Account">
        <dl className="m-0 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
          <div><dt className="text-xs text-muted">User</dt><dd className="m-0 font-semibold">{m.user}</dd></div>
          <div><dt className="text-xs text-muted">Role</dt><dd className="m-0 font-semibold">{m.role}</dd></div>
          {isUser ? <>
            <div><dt className="text-xs text-muted">Sign-in</dt><dd className="m-0">{sso ? "Single sign-on" : m.source === "env" ? "docker-compose account" : "Local account"}</dd></div>
            <div><dt className="text-xs text-muted">E-mail</dt><dd className="m-0">{m.email || "–"}</dd></div>
            <div><dt className="text-xs text-muted">Last sign-in</dt><dd className="m-0">{m.last_login ? when(m.last_login) : "–"}</dd></div></> : null}
        </dl>
      </Box>

      <Box title="Appearance"><ThemeChoice /></Box>
      <Box title="Two-factor authentication">
        {!isUser ? <p className="m-0 text-sm text-muted">Sign in with a personal account to use two-factor authentication.</p>
          : sso ? <p className="m-0 text-sm text-muted">You sign in through single sign-on. Two-factor authentication is handled by your identity provider.</p>
          : m.totp_enabled ? (<>
            <p className="m-0 text-sm"><Badge tone="ok">✔ on</Badge> A 6-digit code from your authenticator app is asked after the password. <b>{m.recovery_left}</b> recovery code{m.recovery_left === 1 ? "" : "s"} left.</p>
            <div className="flex flex-wrap items-center gap-2"><Btn onClick={() => setDlg("codes")}>New recovery codes…</Btn>
              {m.require_mfa ? <span className="text-sm text-muted">An administrator requires two-factor authentication, so it cannot be turned off.</span> : <Btn kind="danger" onClick={() => setDlg("off")}>Turn off…</Btn>}</div></>)
          : (<>
            <p className="m-0 text-sm"><Badge tone={forced ? "bad" : "warn"}>off</Badge> Protect your account with a code that changes every 30 seconds (Google Authenticator, Microsoft Authenticator, Aegis, 1Password, Bitwarden …).</p>
            <div><Btn kind="primary" onClick={() => setDlg("mfa")}>Set up two-factor authentication</Btn></div></>)}
      </Box>

      {isUser ? (
        <Box title="Passkeys" aside={<Btn kind={forced ? "primary" : ""} disabled={!pkReady} onClick={() => setDlg("pk")}>＋ Add a passkey</Btn>}>
          {pkWhy ? <p role="note" className="m-0 rounded-lg border border-warn-line bg-warn-bg p-3 text-sm text-warn-fg">{pkWhy}</p> : null}
          <Table caption="Passkeys" head={["Name", "Added", "Last used", ""]} empty={k && !k.passkeys.length ? "No passkey yet." : undefined}>
            {(k?.passkeys ?? []).map((p) => (
              <tr key={p.id}><td>🔑 {p.name}{p.synced ? <> <Badge>synced</Badge></> : null}</td><td>{when(p.created)}</td><td>{p.last_used ? `${ago(p.last_used, now)} ago` : "never"}</td>
                <td className="whitespace-nowrap text-right"><Btn onClick={() => void rename(p.id, p.name)}>Rename</Btn> <Btn kind="danger" onClick={() => void remove(p.id, p.name)}>Remove</Btn></td></tr>
            ))}
          </Table>
          <p className="m-0 text-xs text-muted">Sign in with your fingerprint, face or device PIN instead of a password. A passkey counts as two factors, so no code is asked. A passkey only works on the address it was created on.</p>
        </Box>
      ) : null}

      {isUser && m.can_password ? <Box title="Password"><div><Btn onClick={() => setDlg("pw")}>Change password…</Btn> <span className="text-sm text-muted">Your other sessions are signed out.</span></div></Box> : null}

      {isUser ? (
        <Box title="Where you are signed in" aside={(sess.data?.length ?? 0) > 1 ? <Btn kind="danger" onClick={() => void revokeOthers()}>Sign out all other sessions</Btn> : null}>
          <Table caption="Sessions" head={["Device", "Address", "Last active", "Started", ""]}>
            {(sess.data ?? []).map((x) => (
              <tr key={x.sid}><td>{browserName(x.ua)}{x.current ? <> <Badge tone="ok">this session</Badge></> : null}</td><td>{x.ip}</td><td>{ago(x.last_seen, now)}</td><td>{when(x.created)}</td>
                <td className="text-right">{x.current ? null : <Btn kind="danger" onClick={() => void revoke(x.sid)}>Sign out</Btn>}</td></tr>
            ))}
          </Table>
        </Box>
      ) : null}
      <p className="m-0 text-sm text-muted">The theme follows your device setting (light or dark).</p>

      {dlg === "pw" ? <PasswordForm onClose={() => setDlg(null)} onDone={() => { setDlg(null); notify("Password changed", "ok"); reloadAll(); }} /> : null}
      {dlg === "mfa" ? <MfaSetup local={local} onClose={() => setDlg(null)} onCodes={(list) => { setDlg(null); setCodes({ list, fresh: true }); }} /> : null}
      {dlg === "codes" ? <MfaPrompt title="New recovery codes" action="Create new codes" local={local} hint="The old codes stop working." onClose={() => setDlg(null)}
        run={async (pw, code) => { const r = await api<{ recovery_codes: string[] }>("/api/me/mfa/recovery", "POST", { password: pw, code }); setDlg(null); setCodes({ list: r.recovery_codes, fresh: false }); }} /> : null}
      {dlg === "off" ? <MfaPrompt title="Turn off two-factor authentication" action="Turn off" danger local={local} hint="Your account will be protected by the password alone." onClose={() => setDlg(null)}
        run={async (pw, code) => { await api("/api/me/mfa/disable", "POST", { password: pw, code }); setDlg(null); notify("Two-factor authentication is off", "ok"); reloadAll(); }} /> : null}
      {dlg === "pk" ? <PasskeyAdd local={local} onClose={() => setDlg(null)} onDone={() => { setDlg(null); notify("Passkey added", "ok"); finishForced(); }} /> : null}
      {codes ? (
        <Modal title={codes.fresh ? "Two-factor authentication is on" : "New recovery codes"} onClose={() => undefined}>
          <p className="m-0 text-sm">Keep these <b>recovery codes</b> somewhere safe (password manager, printout). Each works <b>once</b> if you lose your phone. They are shown <b>only now</b>{codes.fresh ? "" : "; the old codes no longer work"}.</p>
          <div className="grid grid-cols-2 gap-2 rounded-lg border border-line bg-page p-3 font-mono text-sm">{codes.list.map((c) => <span key={c}>{c}</span>)}</div>
          <div className="flex flex-wrap gap-2"><Btn onClick={() => void copyText(codes.list.join("\n"), notify, "Recovery codes")}>Copy</Btn>
            <Btn onClick={() => { const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([codes.list.join("\n") + "\n"], { type: "text/plain" })); a.download = "recovery-codes.txt"; a.click(); }}>Download .txt</Btn></div>
          <div className="flex justify-end"><Btn kind="primary" onClick={() => { setCodes(null); finishForced(); }}>I have saved them</Btn></div>
        </Modal>
      ) : null}
    </div>
  );
}

function PasswordForm({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [cur, setCur] = useState(""); const [n1, setN1] = useState(""); const [n2, setN2] = useState("");
  return (
    <FormModal title="Change password" onClose={onClose} saveLabel="Change password" onSave={async () => {
      if (n1 !== n2) throw new Error("The two new passwords are different.");
      await api("/api/me/password", "POST", { current: cur, new: n1 }); onDone();
    }}>
      <Field label="Current password" type="password" value={cur} onChange={setCur} />
      <Field label="New password (at least 10 characters)" type="password" value={n1} onChange={setN1} />
      <Field label="New password again" type="password" value={n2} onChange={setN2} />
    </FormModal>
  );
}

function MfaSetup({ local, onClose, onCodes }: { local: boolean; onClose: () => void; onCodes: (c: string[]) => void }) {
  const [pw, setPw] = useState(""); const [code, setCode] = useState("");
  const [step, setStep] = useState<{ qr_svg: string; secret: string } | null>(null);
  if (!step) {
    return (
      <FormModal title="Set up two-factor authentication" onClose={onClose} saveLabel="Continue" onSave={async () => { setStep(await api<{ qr_svg: string; secret: string }>("/api/me/mfa/setup", "POST", { password: local ? pw : "" })); }}>
        <p className="m-0 text-sm">{local ? "Step 1: confirm it is you." : "Step 1: start the set-up."}</p>
        {local ? <Field label="Your password" type="password" value={pw} onChange={setPw} /> : null}
      </FormModal>
    );
  }
  return (
    <FormModal title="Set up two-factor authentication" onClose={onClose} saveLabel="Turn on" onSave={async () => { const e = await api<{ recovery_codes: string[] }>("/api/me/mfa/enable", "POST", { code }); onCodes(e.recovery_codes); }}>
      <p className="m-0 text-sm">Step 2: scan this code with your authenticator app, or type the key in by hand.</p>
      <div className="flex flex-wrap items-center gap-4">
        <div role="img" aria-label="QR code for your authenticator app" className="h-44 w-44 shrink-0 rounded-lg bg-white p-2 [&>svg]:h-full [&>svg]:w-full" dangerouslySetInnerHTML={{ __html: step.qr_svg }} />
        <div className="min-w-0"><div className="text-xs text-muted">Key (if you cannot scan)</div><div className="break-all font-mono text-sm">{step.secret}</div><div className="mt-1 text-xs text-muted">Time-based (TOTP), 6 digits, 30 seconds, SHA-1.</div></div>
      </div>
      <Field label="Step 3: the 6-digit code the app shows now" value={code} onChange={setCode} placeholder="123456" />
    </FormModal>
  );
}

function MfaPrompt({ title, action, local, hint, danger, onClose, run }: { title: string; action: string; local: boolean; hint: string; danger?: boolean; onClose: () => void; run: (pw: string, code: string) => Promise<void> }) {
  const [pw, setPw] = useState(""); const [code, setCode] = useState("");
  return (
    <FormModal title={title} onClose={onClose} saveLabel={danger ? action : action} onSave={() => run(local ? pw : "", code)}>
      <p className="m-0 text-sm text-muted">{hint}</p>
      {local ? <Field label="Your password" type="password" value={pw} onChange={setPw} /> : null}
      <Field label="Code from the app (or a recovery code)" value={code} onChange={setCode} />
    </FormModal>
  );
}

function PasskeyAdd({ local, onClose, onDone }: { local: boolean; onClose: () => void; onDone: () => void }) {
  const [pw, setPw] = useState(""); const [name, setName] = useState("");
  return (
    <FormModal title="Add a passkey" onClose={onClose} saveLabel="Continue" onSave={async () => {
      try {
        const b = await api<{ cid: string; options: Parameters<typeof createPasskey>[0] }>("/api/me/passkeys/begin", "POST", { password: local ? pw : "" });
        const cred = await createPasskey(b.options);
        await api("/api/me/passkeys/finish", "POST", { cid: b.cid, credential: cred, name });
      } catch (e) { throw new Error(passkeyError(e)); }
      onDone();
    }}>
      <p className="m-0 text-sm text-muted">Your browser or phone will ask you to confirm with fingerprint, face or PIN. The passkey is tied to this address ({window.location.host}).</p>
      {local ? <Field label="Your password" type="password" value={pw} onChange={setPw} /> : null}
      <Field label="Name (so you can recognise it)" value={name} onChange={setName} placeholder="MyPasskey" />
    </FormModal>
  );
}
