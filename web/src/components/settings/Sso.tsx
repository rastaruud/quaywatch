import { useState } from "react";
import { api } from "../../api";
import { Btn, Check, Field, Intro, Loading, Section, Select, copyText, errText, useLoad, type Notify } from "./kit";

type Cfg = Record<string, string | boolean> & { redirect_uri: string; enabled: boolean; kind: string; auto_create: boolean; require_approval: boolean; link_existing: boolean; local_login: boolean; default_role: string };
const PRESETS: Record<string, { label: string; kind: string; issuer?: string; button: string; username_claim?: string; groups_claim?: string; note: string }> = {
  keycloak: { label: "Keycloak", kind: "oidc", issuer: "https://keycloak.example.com/realms/REALM", button: "Sign in with Keycloak", groups_claim: "groups", note: "Create an OpenID Connect client with client authentication on. Add a “groups” mapper to put group names in the token." },
  authentik: { label: "Authentik", kind: "oidc", issuer: "https://authentik.example.com/application/o/quaywatch/", button: "Sign in with Authentik", groups_claim: "groups", note: "Create an OAuth2/OpenID provider and an application. The issuer is shown on the provider page." },
  authelia: { label: "Authelia", kind: "oidc", issuer: "https://auth.example.com", button: "Sign in with Authelia", groups_claim: "groups", note: "Define the client under identity_providers.oidc.clients with the redirect address below and the scopes openid profile email groups." },
  entra: { label: "Microsoft Entra ID", kind: "oidc", issuer: "https://login.microsoftonline.com/TENANT-ID/v2.0", button: "Sign in with Microsoft", username_claim: "preferred_username", groups_claim: "groups", note: "App registration with the Web platform and the redirect address below." },
  google: { label: "Google", kind: "oidc", issuer: "https://accounts.google.com", button: "Sign in with Google", username_claim: "email", note: "Create an OAuth client (type: web). Limit access with “allowed e-mail domains”." },
  github: { label: "GitHub", kind: "github", button: "Sign in with GitHub", username_claim: "login", note: "GitHub accounts are public: you must list the allowed GitHub user names or e-mail domains." },
  oauth2: { label: "Other OAuth 2.0 (manual endpoints)", kind: "oauth2", button: "Sign in with SSO", note: "Enter the authorize, token and user-info addresses of your provider." },
  generic: { label: "Other OpenID Connect (discovery)", kind: "oidc", button: "Sign in with SSO", note: "The issuer address is the one that serves /.well-known/openid-configuration." },
};

export function SsoTab({ notify }: { notify: Notify }) {
  const { data, error, reload } = useLoad<Cfg>("/api/oidc");
  if (!data) return <Loading error={error} />;
  return <SsoForm key={data.redirect_uri + String(data.enabled)} c={data} notify={notify} reload={reload} />;
}

function SsoForm({ c, notify, reload }: { c: Cfg; notify: Notify; reload: () => Promise<void> }) {
  const [f, setF] = useState<Cfg>(c);
  const [note, setNote] = useState("");
  const [out, setOut] = useState("");
  const s = (k: string) => String(f[k] ?? "");
  const set = (k: string, v: string | boolean) => setF({ ...f, [k]: v });
  const preset = (key: string) => {
    const p = PRESETS[key]; if (!p) return;
    setF({ ...f, kind: p.kind, ...(p.issuer ? { issuer: p.issuer } : {}), button: p.button, ...(p.username_claim ? { username_claim: p.username_claim } : {}), ...(p.groups_claim ? { groups_claim: p.groups_claim } : {}) });
    setNote(p.note);
  };
  const payload = () => { const { redirect_uri: _r, ...rest } = f; return rest; };
  const save = async () => { try { await api("/api/oidc", "PUT", payload()); notify("Saved", "ok"); await reload(); } catch (e) { notify(errText(e), "err"); } };
  const test = async () => { setOut("Contacting the provider … (save first if you changed something)"); try { setOut(JSON.stringify(await api("/api/oidc/test", "POST"), null, 2)); } catch (e) { setOut("Failed: " + errText(e)); } };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Let people sign in with an identity provider: Keycloak, Authentik, Authelia, Microsoft Entra ID, Google, GitHub or any OpenID Connect / OAuth 2.0 service. Local accounts keep working unless you turn them off under Security.</Intro>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section id="prov" title="Provider">
          <Select label="Start from a template" value="" onChange={preset} options={[["", "– choose –"], ...Object.entries(PRESETS).map(([k, p]) => [k, p.label] as [string, string])]} hint={note || undefined} />
          <Check label="Single sign-on is enabled" checked={f.enabled} onChange={(v) => set("enabled", v)} />
          <Select label="Type" value={f.kind} onChange={(v) => set("kind", v)} options={[["oidc", "OpenID Connect (discovery)"], ["github", "GitHub"], ["oauth2", "OAuth 2.0 (manual endpoints)"]]} />
          {f.kind === "oidc" ? <Field label="Issuer address" value={s("issuer")} onChange={(v) => set("issuer", v)} placeholder="https://auth.example.com/realms/home" /> : null}
          {f.kind === "oauth2" ? <><Field label="Authorize address" value={s("authorize_url")} onChange={(v) => set("authorize_url", v)} /><Field label="Token address" value={s("token_url")} onChange={(v) => set("token_url", v)} /><Field label="User-info address" value={s("userinfo_url")} onChange={(v) => set("userinfo_url", v)} /></> : null}
          <Field label="Client ID" value={s("client_id")} onChange={(v) => set("client_id", v)} />
          <Field label="Client secret" type="password" value={s("client_secret")} onChange={(v) => set("client_secret", v)} />
          <Field label="Scopes" value={s("scopes")} onChange={(v) => set("scopes", v)} />
          <Field label="Text on the sign-in button" value={s("button")} onChange={(v) => set("button", v)} />
          <div className="flex items-end gap-2"><div className="flex-1"><Field label="Redirect address to enter at the provider" value={c.redirect_uri} readOnly mono /></div><Btn onClick={() => void copyText(c.redirect_uri, notify, "Address")}>Copy</Btn></div>
          <Field label="Public address of Quaywatch (only if the redirect address above is wrong behind a proxy)" value={s("public_url")} onChange={(v) => set("public_url", v)} placeholder="https://quaywatch.example.com" />
        </Section>
        <Section id="who" title="Who may sign in, and as what">
          <Field label="User name taken from the claim" value={s("username_claim")} onChange={(v) => set("username_claim", v)} />
          <Field label="Groups claim" value={s("groups_claim")} onChange={(v) => set("groups_claim", v)} />
          <Field label="Group that becomes administrator" value={s("admin_group")} onChange={(v) => set("admin_group", v)} />
          <Field label="Group that becomes operator" value={s("operator_group")} onChange={(v) => set("operator_group", v)} />
          <Select label="Everybody else becomes" value={f.default_role} onChange={(v) => set("default_role", v)} options={[["viewer", "Viewer"], ["operator", "Operator"], ["admin", "Administrator"]]} />
          <Check label="Create an account automatically on first sign-in" checked={f.auto_create} onChange={(v) => set("auto_create", v)} />
          <Check label="…but an administrator must approve new accounts first" checked={f.require_approval} onChange={(v) => set("require_approval", v)} />
          <Check label="Link to an existing local account with the same user name or e-mail" checked={f.link_existing} onChange={(v) => set("link_existing", v)} />
          <Field label="Only these e-mail domains (comma separated, empty = any)" value={s("allowed_domains")} onChange={(v) => set("allowed_domains", v)} placeholder="example.com" />
          <Field label="Only these user names (comma separated, empty = any)" value={s("allowed_users")} onChange={(v) => set("allowed_users", v)} />
          <Check label="Keep user name + password sign-in" checked={f.local_login} onChange={(v) => set("local_login", v)} />
        </Section>
      </div>
      <div className="flex gap-2"><Btn kind="primary" onClick={() => void save()}>Save</Btn><Btn onClick={() => void test()}>Test provider</Btn></div>
      {out ? <pre role="status" className="m-0 overflow-auto rounded-lg bg-page p-3 font-mono text-xs">{out}</pre> : null}
    </div>
  );
}
