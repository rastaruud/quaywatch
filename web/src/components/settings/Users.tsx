import { useState } from "react";
import { api } from "../../api";
import { ago } from "../../time";
import { Badge, Btn, Check, Field, FormModal, Hint, Intro, Loading, Select, Table, errText, useLoad, type Notify } from "./kit";

interface User { id: number; username: string; role: string; source: string; email: string | null; totp_enabled: boolean; passkeys: number; last_login: number | null; sessions: number; pending: boolean; disabled: boolean }

/** The menu is positioned on the screen (not inside the table), so the table's scroll area cannot clip it. */
function placeMenu(e: { currentTarget: HTMLDetailsElement }) {
  const d = e.currentTarget;
  if (!d.open) return;
  const menu = d.querySelector("div");
  const r = d.querySelector("summary")?.getBoundingClientRect();
  if (!menu || !r) return;
  const h = menu.offsetHeight;
  menu.style.right = `${Math.max(8, window.innerWidth - r.right)}px`;
  menu.style.top = `${r.bottom + 4 + h > window.innerHeight ? Math.max(8, r.top - h - 4) : r.bottom + 4}px`;
}

export function UsersTab({ me, now, notify }: { me: string; now: number; notify: Notify }) {
  const { data, error, reload } = useLoad<User[]>("/api/users");
  const [edit, setEdit] = useState<User | "new" | null>(null);
  if (!data) return <Loading error={error} />;
  const act = async (u: User, path: string, ask: string, verb = "POST") => {
    if (ask && !window.confirm(ask)) return;
    try { await api(`/api/users/${u.id}${path}`, verb, verb === "PUT" ? { approve: true } : undefined); await reload(); } catch (e) { notify(errText(e), "err"); }
  };
  return (
    <div className="flex flex-col gap-4">
      <Intro>Everybody gets their own account. <b>Viewer</b> can look at everything and change nothing. <b>Operator</b> can also start, stop and restart containers, acknowledge, mute and search logs. <b>Admin</b> can do everything, including settings and users. Accounts can also be created automatically by single sign-on.</Intro>
      <div><Btn kind="primary" onClick={() => setEdit("new")}>Add user</Btn></div>
      <Table caption="Users" head={["User", "Role", "Sign-in", "E-mail", "2FA", "Passkeys", "Last sign-in", "Sessions", "State", ""]}>
        {data.map((u) => (
          <tr key={u.id}>
            <td className="font-semibold">{u.username}{me === u.username ? <> <Badge>you</Badge></> : null}</td><td>{u.role}</td>
            <td>{u.source === "oidc" ? "SSO" : u.source === "env" ? "docker-compose" : "local"}</td><td className="text-muted">{u.email || "–"}</td>
            <td><Badge tone={u.totp_enabled ? "ok" : ""}>{u.totp_enabled ? "on" : "off"}</Badge></td><td><Badge tone={u.passkeys ? "ok" : ""}>{u.passkeys}</Badge></td>
            <td className="text-muted">{u.last_login ? ago(u.last_login, now) : "never"}</td><td>{u.sessions}</td>
            <td>{u.pending ? <Badge tone="warn">waiting for approval</Badge> : u.disabled ? <Badge tone="bad">disabled</Badge> : <Badge tone="ok">active</Badge>}</td>
            <td className="text-right">
              <details className="inline-block text-left" onToggle={placeMenu}><summary className="btn min-h-[40px] cursor-pointer list-none">Actions ▾</summary>
                <div className="fixed z-50 flex w-56 flex-col rounded-lg border border-line bg-panel p-1 shadow-lg">
                  {u.pending ? <MenuBtn onClick={() => void act(u, "", "", "PUT")}>Approve</MenuBtn> : null}
                  <MenuBtn onClick={() => setEdit(u)}>Edit</MenuBtn>
                  <MenuBtn disabled={!u.totp_enabled} onClick={() => void act(u, "/mfa-reset", "Remove two-factor authentication from this account? The user is signed out and can set it up again.")}>Reset 2FA</MenuBtn>
                  <MenuBtn disabled={!u.passkeys} onClick={() => void act(u, "/passkeys-reset", "Remove all passkeys of this account? The user is signed out and can add new ones.")}>Remove passkeys</MenuBtn>
                  <MenuBtn onClick={() => void act(u, "/sessions-revoke", "Sign this user out on all devices?")}>Sign out everywhere</MenuBtn>
                  <MenuBtn danger disabled={u.source === "env" || me === u.username} onClick={() => void act(u, "", `Delete the account “${u.username}”?`, "DELETE")}>Delete…</MenuBtn>
                </div>
              </details>
            </td>
          </tr>
        ))}
      </Table>
      {edit ? <UserForm u={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={async () => { setEdit(null); await reload(); }} /> : null}
    </div>
  );
}

function MenuBtn({ children, onClick, disabled, danger }: { children: string; onClick: () => void; disabled?: boolean; danger?: boolean }) {
  return <button type="button" disabled={disabled} onClick={(e: { currentTarget: HTMLElement }) => { e.currentTarget.closest("details")?.removeAttribute("open"); onClick(); }} className={`rounded-md px-3 py-2 text-left text-sm hover:bg-page disabled:opacity-40 ${danger ? "text-down-fg" : ""}`}>{children}</button>;
}

function UserForm({ u, onClose, onSaved }: { u: User | null; onClose: () => void; onSaved: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [role, setRole] = useState(u?.role ?? "viewer");
  const [mail, setMail] = useState(u?.email ?? "");
  const [pass, setPass] = useState("");
  const [dis, setDis] = useState(u?.disabled ?? false);
  const local = !u || u.source === "local";
  const env = u?.source === "env";
  const save = async () => {
    if (!u) await api("/api/users", "POST", { username: name, password: pass, role, email: mail });
    else {
      const b: Record<string, unknown> = { email: mail };
      if (!env) { b.role = role; b.disabled = dis; }
      if (local && pass) b.password = pass;
      await api(`/api/users/${u.id}`, "PUT", b);
    }
    await onSaved();
  };
  return (
    <FormModal title={u ? `Edit ${u.username}` : "Add user"} onClose={onClose} onSave={save}>
      {u ? null : <Field label="User name (letters, digits, . _ @ + -)" value={name} onChange={setName} />}
      <Select label="Role" value={role} disabled={env} onChange={setRole} options={[["viewer", "Viewer: read only"], ["operator", "Operator: can start/stop/restart"], ["admin", "Administrator"]]} />
      <Field label="E-mail (optional)" value={mail} onChange={setMail} />
      {local ? <Field label={u ? "New password (leave empty to keep, min. 10 characters)" : "Password (min. 10 characters)"} type="password" value={pass} onChange={setPass} /> : <Hint>This account has no local password.</Hint>}
      {u && !env ? <Check label="Disabled (cannot sign in)" checked={dis} onChange={setDis} /> : null}
    </FormModal>
  );
}
