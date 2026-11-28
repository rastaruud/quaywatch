import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent, type ReactNode } from "react";
import { api } from "../../api";

export type Notify = (msg: string, tone: "ok" | "err") => void;
export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Load JSON once and again whenever `reload()` is called. */
export function useLoad<T>(path: string): { data: T | null; error: string; reload: () => Promise<void> } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    try { setData(await api<T>(path)); setError(""); } catch (e) { setError(errText(e)); }
  }, [path]);
  useEffect(() => { void reload(); }, [reload]);
  return { data, error, reload };
}

export function Loading({ error }: { error: string }) {
  return error ? <div role="alert" className="card p-4 text-sm text-down-fg">{error}</div> : <div role="status" className="text-sm text-muted">Loading…</div>;
}

export const Intro = ({ children }: { children: ReactNode }) => <p className="m-0 max-w-3xl text-sm text-muted">{children}</p>;
export const Hint = ({ children }: { children: ReactNode }) => <span className="text-xs text-muted">{children}</span>;

export function Section({ title, aside, children, id }: { title: string; aside?: ReactNode; children: ReactNode; id: string }) {
  return (
    <section aria-labelledby={id} className="card flex flex-col gap-3 p-5">
      <div className="flex items-center gap-3"><h2 id={id} className="m-0 flex-1 text-[15px] font-bold">{title}</h2>{aside}</div>
      {children}
    </section>
  );
}

const inputCls = "h-10 rounded-lg border border-line bg-panel px-3 text-sm";

export function Field({ label, value, onChange, hint, type = "text", placeholder, mono, readOnly, disabled, min, max }: {
  label: string; value: string | number; onChange?: (v: string) => void; hint?: ReactNode; type?: string; placeholder?: string; mono?: boolean; readOnly?: boolean; disabled?: boolean; min?: number; max?: number;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-sm">
      <span className="font-semibold">{label}</span>
      <input type={type} value={value} placeholder={placeholder} readOnly={readOnly} disabled={disabled} min={min} max={max} autoComplete={type === "password" ? "new-password" : "off"}
        onChange={(e: ChangeEvent<HTMLInputElement>) => onChange?.(e.target.value)} className={`${inputCls} ${mono ? "font-mono text-xs" : ""}`} />
      {hint ? <Hint>{hint}</Hint> : null}
    </label>
  );
}

export function Area({ label, value, onChange, rows = 3, placeholder, hint, readOnly }: { label: string; value: string; onChange?: (v: string) => void; rows?: number; placeholder?: string; hint?: ReactNode; readOnly?: boolean }) {
  return (
    <label className="flex flex-col gap-1 text-sm">
      <span className="font-semibold">{label}</span>
      <textarea rows={rows} value={value} placeholder={placeholder} readOnly={readOnly} onChange={(e: ChangeEvent<HTMLTextAreaElement>) => onChange?.(e.target.value)} className="rounded-lg border border-line bg-panel p-2 font-mono text-xs" />
      {hint ? <Hint>{hint}</Hint> : null}
    </label>
  );
}

export function Select({ label, value, onChange, options, hint, disabled }: { label: string; value: string | number; onChange: (v: string) => void; options: [string | number, string][]; hint?: ReactNode; disabled?: boolean }) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-sm">
      <span className="font-semibold">{label}</span>
      <select value={String(value)} disabled={disabled} onChange={(e: ChangeEvent<HTMLSelectElement>) => onChange(e.target.value)} className={inputCls}>
        {options.map(([v, l]) => <option key={String(v)} value={String(v)}>{l}</option>)}
      </select>
      {hint ? <Hint>{hint}</Hint> : null}
    </label>
  );
}

export function Check({ label, checked, onChange, hint, disabled }: { label: ReactNode; checked: boolean; onChange: (v: boolean) => void; hint?: ReactNode; disabled?: boolean }) {
  return (
    <label className="flex items-start gap-2 text-sm">
      <input type="checkbox" className="mt-0.5" checked={checked} disabled={disabled} onChange={(e: ChangeEvent<HTMLInputElement>) => onChange(e.target.checked)} />
      <span>{label}{hint ? <><br /><Hint>{hint}</Hint></> : null}</span>
    </label>
  );
}

/** Toggle several values of a comma list (states: down, warning, up). */
export function CheckList({ label, all, value, onChange }: { label: string; all: [string, string][]; value: string; onChange: (v: string) => void }) {
  const cur = value.split(",").map((s) => s.trim()).filter(Boolean);
  return (
    <fieldset className="m-0 flex flex-wrap gap-x-4 gap-y-1 border-0 p-0 text-sm">
      <legend className="mb-1 p-0 font-semibold">{label}</legend>
      {all.map(([k, l]) => (
        <label key={k} className="flex items-center gap-1.5"><input type="checkbox" checked={cur.includes(k)} onChange={(e: ChangeEvent<HTMLInputElement>) => onChange(all.map(([x]) => x).filter((x) => (x === k ? e.target.checked : cur.includes(x))).join(","))} />{l}</label>
      ))}
    </fieldset>
  );
}

export function Switch({ on, onChange, label }: { on: boolean; onChange: () => void; label: string }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} onClick={onChange} className={`relative h-6 w-11 rounded-full border border-line transition-colors ${on ? "bg-up-solid" : "bg-page"}`}><span className={`absolute top-0.5 w-[18px] rounded-full bg-white shadow transition-all ${on ? "left-[22px]" : "left-0.5"}`} style={{ height: 18 }} /></button>;
}

export const Badge = ({ tone = "", children }: { tone?: "ok" | "warn" | "bad" | ""; children: ReactNode }) => (
  <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-bold ${tone === "ok" ? "bg-up-bg text-up-fg" : tone === "warn" ? "bg-warn-bg text-warn-fg" : tone === "bad" ? "bg-down-bg text-down-fg" : "bg-page text-muted"}`}>{children}</span>
);

export function Btn({ children, onClick, kind = "", disabled, type = "button", label }: { children: ReactNode; onClick?: () => void; kind?: "primary" | "danger" | ""; disabled?: boolean; type?: "button" | "submit"; label?: string }) {
  const k = kind === "primary" ? "border-accent text-accent" : kind === "danger" ? "border-down-line text-down-fg" : "";
  return <button type={type} aria-label={label} disabled={disabled} onClick={onClick} className={`btn min-h-[40px] ${k}`}>{children}</button>;
}

export function Table({ head, children, caption, empty }: { head: string[]; children: ReactNode; caption: string; empty?: string }) {
  return (
    <div className="card relative overflow-x-auto">
      <table className="w-full min-w-[560px] border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="border-b border-line bg-page/60 text-left text-[13px] text-muted"><tr>{head.map((h, i) => <th key={i} scope="col" className="px-3 py-2">{h || <span className="sr-only">Actions</span>}</th>)}</tr></thead>
        <tbody className="[&>tr]:border-b [&>tr]:border-line [&>tr:last-child]:border-b-0 [&_td]:px-3 [&_td]:py-2 [&_td]:align-middle">{children}</tbody>
      </table>
      {empty ? <div className="p-6 text-center text-sm text-muted">{empty}</div> : null}
    </div>
  );
}

/** Native <dialog>: focus trap, Esc and a labelled title come from the browser. */
export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (d && !d.open) d.showModal();
    return () => { if (d?.open) d.close(); };
  }, []);
  return (
    <dialog ref={ref} aria-labelledby="dlg-t" onCancel={(e: { preventDefault(): void }) => { e.preventDefault(); onClose(); }} onClick={(e: { target: unknown }) => { if (e.target === ref.current) onClose(); }}
      className={`m-auto max-h-[92vh] ${wide ? "w-[min(94vw,820px)]" : "w-[min(94vw,560px)]"} overflow-hidden rounded-xl border border-line bg-panel p-0 text-ink shadow-2xl backdrop:bg-black/50`}>
      <div className="flex max-h-[92vh] flex-col gap-3 p-5">
        <div className="flex shrink-0 items-center gap-3"><h2 id="dlg-t" className="m-0 flex-1 text-lg font-bold">{title}</h2><button type="button" className="btn" aria-label="Close" onClick={onClose}>✕</button></div>
        <div className="-mx-2 flex min-h-0 flex-col gap-3 overflow-y-auto px-2 py-1.5">{children}</div>
      </div>
    </dialog>
  );
}

export function FormModal({ title, onClose, onSave, saveLabel = "Save", children, wide }: {
  title: string; onClose: () => void; onSave: () => Promise<void>; saveLabel?: string; children: ReactNode; wide?: boolean;
}) {
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Modal title={title} onClose={onClose} wide={wide}>
      <form className="flex min-h-0 flex-1 flex-col gap-3" onSubmit={(e: FormEvent) => { e.preventDefault(); setBusy(true); setErr(""); onSave().catch((x) => setErr(errText(x))).finally(() => setBusy(false)); }}>
        <div className="-mx-2 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-2 py-1.5">{children}</div>
        {err ? <div role="alert" className="shrink-0 rounded-lg border border-down-line bg-down-bg p-2 text-sm text-down-fg">{err}</div> : null}
        <div className="flex shrink-0 justify-end gap-2 border-t border-line pt-3"><Btn onClick={onClose}>Cancel</Btn><Btn type="submit" kind="primary" disabled={busy}>{busy ? "Saving…" : saveLabel}</Btn></div>
      </form>
    </Modal>
  );
}

export const when = (ts: number | null | undefined) => (ts ? new Date(ts * 1000).toLocaleString() : "never");
export const numOr = (v: string, d: number) => (v.trim() === "" || Number.isNaN(Number(v)) ? d : Number(v));
export async function copyText(t: string, notify: Notify, what: string) {
  try { await navigator.clipboard.writeText(t); notify(`${what} copied`, "ok"); } catch { notify("Copy failed. Select the text and copy it by hand.", "err"); }
}
export const bytes = (n: number) => { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; let v = n; while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; } return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${u[i]}`; };
