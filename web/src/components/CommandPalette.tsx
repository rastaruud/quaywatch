import { useEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent as ReactKeyboardEvent } from "react";
import type { Overview } from "../types";
import { buildItems, rank, type Item } from "../palette";
import { setTheme } from "../theme";

/** Ctrl+K (or ⌘K): jump to pages, devices, sensors and stacks, or switch the theme, with the keyboard only. */
export function CommandPalette({ data }: { data: Overview }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const dlg = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const back = useRef<HTMLElement | null>(null);
  const items = useMemo(() => buildItems(data.devices, data.role ?? "viewer"), [data.devices, data.role]);
  const hits = useMemo(() => rank(items, q), [items, q]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); }
    };
    const ev = () => setOpen(true);
    window.addEventListener("keydown", key);
    window.addEventListener("qw:palette", ev);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("qw:palette", ev); };
  }, []);
  useEffect(() => {
    const d = dlg.current;
    if (!d) return;
    if (open && !d.open) { back.current = document.activeElement as HTMLElement | null; setQ(""); setSel(0); d.showModal(); input.current?.focus(); }
    if (!open && d.open) { d.close(); back.current?.focus?.(); }
  }, [open]);
  useEffect(() => setSel(0), [q]);

  const go = (it: Item | undefined) => {
    if (!it) return;
    setOpen(false);
    if (it.run) setTheme(it.run);
    else if (it.href) window.location.hash = it.href;
  };
  const onKey = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(hits.length - 1, s + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); go(hits[sel]); }
  };
  return (
    <dialog ref={dlg} aria-label="Command palette" onCancel={(e: { preventDefault(): void }) => { e.preventDefault(); setOpen(false); }}
      onClick={(e: { target: unknown }) => { if (e.target === dlg.current) setOpen(false); }}
      className="mx-auto mt-[12vh] w-[min(94vw,560px)] overflow-hidden rounded-xl border border-line bg-panel p-0 text-ink shadow-2xl backdrop:bg-black/50">
      {open ? <div className="flex flex-col">
        <input ref={input} value={q} onChange={(e: ChangeEvent<HTMLInputElement>) => setQ(e.target.value)} onKeyDown={onKey}
          role="combobox" aria-expanded="true" aria-controls="cp-list" aria-activedescendant={hits[sel] ? `cp-${hits[sel].id}` : undefined} aria-autocomplete="list"
          aria-label="Jump to a page, device, sensor or stack" placeholder="Jump to a page, device, sensor or stack…" autoComplete="off" spellCheck={false}
          className="min-h-[48px] w-full border-b border-line bg-transparent px-4 text-base outline-none placeholder:text-muted" />
        <ul id="cp-list" role="listbox" aria-label="Results" className="m-0 max-h-[50vh] list-none overflow-y-auto p-1">
          {hits.map((it, i) => (
            <li key={it.id} id={`cp-${it.id}`} role="option" aria-selected={i === sel} onMouseEnter={() => setSel(i)} onClick={() => go(it)}
              className={`flex min-h-[40px] cursor-pointer items-center gap-3 rounded-md px-3 py-1.5 text-sm ${i === sel ? "bg-page ring-1 ring-accent" : ""}`}>
              <span className="w-[68px] shrink-0 text-[11px] font-semibold uppercase tracking-wide text-muted">{it.kind}</span>
              <span className="min-w-0 flex-1 truncate font-medium">{it.label}</span>
              {it.sub ? <span className="shrink-0 truncate text-xs text-muted">{it.sub}</span> : null}
            </li>
          ))}
          {hits.length === 0 ? <li role="presentation" className="px-3 py-3 text-sm text-muted">Nothing found.</li> : null}
        </ul>
        <div className="border-t border-line px-4 py-2 text-xs text-muted">↑ ↓ choose · Enter open · Esc close<span className="sr-only" aria-live="polite">{hits.length} results</span></div>
      </div> : null}
    </dialog>
  );
}
