/** Passkey helpers (WebAuthn): the server sends base64url, the browser wants ArrayBuffers. */
const toBuf = (s: string): ArrayBuffer => {
  let t = s.replace(/-/g, "+").replace(/_/g, "/");
  while (t.length % 4) t += "=";
  const b = atob(t);
  const a = new Uint8Array(b.length);
  for (let i = 0; i < b.length; i++) a[i] = b.charCodeAt(i);
  return a.buffer;
};
const toStr = (buf: ArrayBuffer): string => {
  let s = "";
  for (const x of new Uint8Array(buf)) s += String.fromCharCode(x);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
};
export const passkeysSupported = () => !!(window.PublicKeyCredential && window.isSecureContext && navigator.credentials);
export function passkeyError(e: unknown): string {
  const n = (e as { name?: string } | null)?.name;
  if (n === "NotAllowedError") return "Cancelled or timed out – nothing was changed.";
  if (n === "InvalidStateError") return "This device already has a passkey for this account.";
  if (n === "SecurityError") return "The browser refused: passkeys only work on the exact HTTPS address you registered them on.";
  return (e as Error | null)?.message || "The passkey could not be used.";
}
interface CreateOpts { challenge: string; user: { id: string; [k: string]: unknown }; excludeCredentials?: { id: string; [k: string]: unknown }[]; [k: string]: unknown }
export async function createPasskey(o: CreateOpts): Promise<unknown> {
  const pk = { ...o, challenge: toBuf(o.challenge), user: { ...o.user, id: toBuf(o.user.id) }, excludeCredentials: (o.excludeCredentials ?? []).map((c) => ({ ...c, id: toBuf(c.id) })) };
  const c = (await navigator.credentials.create({ publicKey: pk as unknown as PublicKeyCredentialCreationOptions })) as PublicKeyCredential | null;
  if (!c) throw new Error("no passkey was created");
  const r = c.response as AuthenticatorAttestationResponse;
  return { id: c.id, rawId: toStr(c.rawId), type: c.type, response: { clientDataJSON: toStr(r.clientDataJSON), attestationObject: toStr(r.attestationObject), transports: r.getTransports ? r.getTransports() : [] } };
}
