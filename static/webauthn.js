/* Passkey helpers shared by the login page and the account page. */
const WA = (() => {
  const toBuf = (s) => { s = String(s).replace(/-/g, "+").replace(/_/g, "/"); while (s.length % 4) s += "="; const b = atob(s), a = new Uint8Array(b.length); for (let i = 0; i < b.length; i++) a[i] = b.charCodeAt(i); return a.buffer; };
  const toStr = (buf) => { const a = new Uint8Array(buf); let s = ""; for (const x of a) s += String.fromCharCode(x); return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); };
  const supported = () => !!(window.PublicKeyCredential && window.isSecureContext && navigator.credentials);
  const nice = (e) => {
    if (e && e.name === "NotAllowedError") return "Cancelled or timed out - nothing was changed.";
    if (e && e.name === "InvalidStateError") return "This device already has a passkey for this account.";
    if (e && e.name === "SecurityError") return "The browser refused: passkeys only work on the exact HTTPS address you registered them on.";
    return (e && e.message) || "The passkey could not be used.";
  };
  async function create(o) {
    const pk = { ...o, challenge: toBuf(o.challenge), user: { ...o.user, id: toBuf(o.user.id) },
      excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: toBuf(c.id) })) };
    const c = await navigator.credentials.create({ publicKey: pk });
    if (!c) throw new Error("no passkey was created");
    return { id: c.id, rawId: toStr(c.rawId), type: c.type,
      response: { clientDataJSON: toStr(c.response.clientDataJSON), attestationObject: toStr(c.response.attestationObject),
        transports: c.response.getTransports ? c.response.getTransports() : [] } };
  }
  async function get(o) {
    const c = await navigator.credentials.get({ publicKey: { ...o, challenge: toBuf(o.challenge) } });
    if (!c) throw new Error("no passkey was chosen");
    const r = c.response;
    return { id: c.id, rawId: toStr(c.rawId), type: c.type,
      response: { clientDataJSON: toStr(r.clientDataJSON), authenticatorData: toStr(r.authenticatorData), signature: toStr(r.signature),
        userHandle: r.userHandle ? toStr(r.userHandle) : null } };
  }
  return { supported, create, get, nice };
})();
