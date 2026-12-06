import { useMemo, useRef, useState, type ChangeEvent } from "react";
import { api } from "../api";
import { buildGroups, isContainer, issueTitle, type Issue } from "../derive";
import { useEvents, useMyPrefs, useUpdate } from "../hooks";
import { ago, dur } from "../time";
import type { Hideable, LinkState, Overview, Sensor } from "../types";
import { MaintPanel } from "./MaintPanel";
import { TopList } from "./TopList";
import { AckDialog } from "./AckDialog";
import { UpdateConfirm } from "./UpdateConfirm";
import { UpdateNotice } from "./UpdateNotice";
import { Icon, KIND, Panel, Spark } from "./ui";

type Notify = (msg: string, tone: "ok" | "err") => void;

/** Make sure a message ends like a sentence, so more text can follow. */
const sentence = (t: string) => (/[.!?]$/.test(t.trim()) ? t.trim() : t.trim() + ".");

function Chip({ label, n, tone, active, onClick, hideOnPhoneWhenZero = false }: {
  label: string; n: number; tone: string; active?: boolean; onClick?: () => void; hideOnPhoneWhenZero?: boolean;
}) {
  const cls = `flex min-w-0 flex-1 flex-col items-center rounded-xl border px-1 py-1.5 text-[11px] font-semibold md:flex-none md:flex-row md:gap-2 md:rounded-full md:px-3.5 md:text-[13px] md:min-h-[36px] min-h-[28px] ${tone} ${active ? "ring-2 ring-accent" : ""} ${hideOnPhoneWhenZero && n === 0 ? "hidden md:flex" : ""}`;
  const inner = (
    <>
      <b className="order-first text-base font-bold md:order-last md:text-[13px]">{n}</b>
      <span>{label}</span>
    </>
  );
  return onClick ? (
    <button type="button" onClick={onClick} aria-pressed={active} className={cls}>{inner}</button>
  ) : (
    <span className={cls}>{inner}</span>
  );
}

function useAct(notify: Notify, reload: () => void) {
  const [busy, setBusy] = useState("");
  const run = async (id: string, label: string, path: string, confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    setBusy(id);
    try {
      await api(path, "POST");
      notify(`${label}: done`, "ok");
      reload();
    } catch (e) {
      notify(`${label} failed: ${e instanceof Error ? e.message : "error"}`, "err");
    } finally {
      setBusy("");
    }
  };
  return { busy, run };
}

function Actions({ issue, canAct, notify, reload }: { issue: Issue; canAct: boolean; notify: Notify; reload: () => void }) {
  const { busy, run } = useAct(notify, reload);
  const [dlg, setDlg] = useState<"" | "ack" | "update">("");
  const d = issue.device;
  const ref = d.ext_id ? encodeURIComponent(d.ext_id) : "";
  const k = issue.key;
  return (
    <div className="flex flex-wrap gap-2">
      {canAct && issue.kind !== "update" && !issue.acked ? (
        <button type="button" className="btn" disabled={busy !== ""} onClick={() => setDlg("ack")}>Acknowledge…</button>
      ) : null}
      {canAct && issue.kind !== "update" && isContainer(d) ? (
        <button type="button" className="btn" disabled={busy !== ""} onClick={() => void run(`rs${k}`, "Restart", `/api/containers/${ref}/restart`, `Restart ${d.name}?`)}>
          {busy === `rs${k}` ? "…" : "Restart"}
        </button>
      ) : null}
      {canAct && issue.kind === "update" && isContainer(d) ? (
        <button type="button" className="btn" disabled={busy !== ""} onClick={() => setDlg("update")}>
          {busy === `up${k}` ? "Updating…" : "Update now"}
        </button>
      ) : null}
      <a className="btn" href={`#/device/${d.id}`}>Details</a>
      {dlg === "ack" ? <AckDialog sensor={issue.sensor} device={d.name} notify={notify} onClose={() => setDlg("")} onDone={() => { setDlg(""); reload(); }} /> : null}
      {dlg === "update" ? <UpdateConfirm name={d.name} ext={d.ext_id ?? ""} onClose={() => setDlg("")} onConfirm={() => { setDlg(""); void run(`up${k}`, "Update", `/api/containers/${ref}/update`); }} /> : null}
    </div>
  );
}

function Banner({ issue, now, canAct, notify, reload }: { issue: Issue; now: number; canAct: boolean; notify: Notify; reload: () => void }) {
  const deps = issue.dependents;
  return (
    <section role="alert" className="flex flex-wrap items-center gap-4 rounded-xl border border-l-[6px] border-down-line border-l-down-solid bg-down-bg p-4 md:px-5 md:py-[18px]">
      <Icon name="x" size={28} className="shrink-0 text-down-fg" />
      <div className="min-w-0 flex-1 basis-[260px]">
        <div className="text-base font-bold text-down-fg md:text-lg">
          {issueTitle(issue)} is down{" "}
          <span className="font-medium">· since {dur(now - issue.since)}</span>
        </div>
        <div className="mt-0.5 text-sm text-down-fg">
          {sentence(issue.sensor.message || "No details")}
          {deps.length > 0 ? ` ${deps.length === 1 ? "This device depends on it" : `${deps.length} devices depend on it`}: ${deps.slice(0, 4).join(", ")}${deps.length > 4 ? " …" : ""}.` : ""}
        </div>
        {issue.sensor.runbook ? <div className="mt-1.5 whitespace-pre-line rounded-lg border border-down-line bg-page/60 px-3 py-2 text-sm text-ink"><b>What to do:</b> {issue.sensor.runbook}</div> : null}
      </div>
      <Actions issue={issue} canAct={canAct} notify={notify} reload={reload} />
    </section>
  );
}

function IssueCard({ issue, now, rev, canAct, notify, reload }: { issue: Issue; now: number; rev: number; canAct: boolean; notify: Notify; reload: () => void }) {
  const k = KIND[issue.kind];
  const d = issue.device;
  const sub = [d.grp, d.host_name, d.source === "agent" ? "agent" : d.source === "docker" ? "container" : ""].filter(Boolean).join(" · ");
  return (
    <article className="card flex min-w-0 basis-[280px] flex-1 flex-col gap-2 p-4">
      <div className="flex items-center gap-2 text-xs font-bold">
        <span className={`rounded-md px-2 py-0.5 ${k.chip}`}>{k.label}</span>
        <span className="font-medium text-muted">{dur(now - issue.since)}</span>
        {issue.acked ? <span className="rounded-md border border-line px-2 py-0.5 font-medium text-muted">{issue.sensor.snooze_until && issue.sensor.snooze_until > now ? "Snoozed" : "Acknowledged"}{issue.sensor.ack_by ? ` by ${issue.sensor.ack_by}` : ""}</span> : null}
        {issue.acked && issue.sensor.ack_note ? <span className="min-w-0 truncate font-medium italic text-muted" title={issue.sensor.ack_note}>{issue.sensor.ack_note}</span> : null}
      </div>
      <div className="text-base font-bold">{issueTitle(issue)}</div>
      {sub ? <div className="text-[13px] text-muted">{sub}</div> : null}
      <div className="text-[13px] leading-snug">{issue.sensor.message || "No details."}</div>
      {issue.sensor.runbook ? <div className="whitespace-pre-line rounded-lg border border-line bg-page px-3 py-2 text-[13px] leading-snug"><b>What to do:</b> {issue.sensor.runbook}</div> : null}
      <Spark sensorId={issue.sensor.id} rev={rev} kind={issue.kind} />
      <Actions issue={issue} canAct={canAct} notify={notify} reload={reload} />
    </article>
  );
}


const SPLIT_KEY = "qw.size.split";
function useSplit() {
  const box = useRef<HTMLDivElement>(null);
  const [pct, setPct] = useState<number>(() => { try { const v = Number(localStorage.getItem(SPLIT_KEY)); return v >= 25 && v <= 80 ? v : 60; } catch { return 60; } });
  const set = (v: number | null) => { const n = v == null ? 60 : Math.max(25, Math.min(80, Math.round(v))); setPct(n); try { if (v == null) localStorage.removeItem(SPLIT_KEY); else localStorage.setItem(SPLIT_KEY, String(n)); } catch { /* storage not available */ } };
  return { box, pct, set };
}

/** Vertical drag bar between "Stacks and devices" and "Recent changes" (large screens only). */
function Splitter({ split }: { split: ReturnType<typeof useSplit> }) {
  const onDown = (e: { preventDefault(): void; clientX: number }) => {
    e.preventDefault();
    const move = (ev: PointerEvent) => { const r = split.box.current?.getBoundingClientRect(); if (r && r.width > 0) split.set(((ev.clientX - r.left - 9) / (r.width - 18)) * 100); };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  };
  const onKey = (e: { key: string; shiftKey: boolean; preventDefault(): void }) => {
    const step = e.shiftKey ? 10 : 3;
    if (e.key === "ArrowLeft") { e.preventDefault(); split.set(split.pct - step); }
    else if (e.key === "ArrowRight") { e.preventDefault(); split.set(split.pct + step); }
    else if (e.key === "Escape" || e.key === "Home") { e.preventDefault(); split.set(null); }
  };
  return (
    <div role="separator" aria-orientation="vertical" tabIndex={0} aria-valuemin={25} aria-valuemax={80} aria-valuenow={split.pct} aria-label="Resize the two panels (arrow keys, Escape resets)" title="Drag to resize, double click to reset"
      onPointerDown={onDown} onKeyDown={onKey} onDoubleClick={() => split.set(null)}
      className="group hidden cursor-col-resize touch-none items-center justify-center rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent lg:flex">
      <span aria-hidden="true" className="h-12 w-1 rounded bg-line group-hover:bg-muted" />
    </div>
  );
}

export function OverviewPage({ data, issues, rev, now, link, notify, reload }: {
  data: Overview; issues: Issue[]; rev: number; now: number; link: LinkState; notify: Notify; reload: () => void;
}) {
  const canAct = (data.role === "admin" || data.role === "operator") && !data.readonly;
  const banner = issues.find((i) => i.kind === "down" && !i.acked) ?? null;
  const list = issues.filter((i) => i !== banner);
  const groups = useMemo(() => buildGroups(data.devices), [data.devices]);
  const events = useEvents(rev);
  const { info: update } = useUpdate();
  const { prefs, save: savePrefs } = useMyPrefs();
  const hidden = new Set<Hideable>(prefs.hide ?? []);
  const setShown = (k: Hideable, on: boolean) => { const next = (["maint", "stacks", "recent", "top"] as Hideable[]).filter((x) => (x === k ? !on : hidden.has(x))); void savePrefs({ hide: next }).catch(() => notify("Could not save", "err")); };
  const split = useSplit();
  const both = !hidden.has("stacks") && !hidden.has("recent");
  const c = data.counts;
  const total = (c.up ?? 0) + (c.warning ?? 0) + (c.down ?? 0) + (c.unknown ?? 0);
  const inMaint = data.devices.filter((d) => d.maint).length;
  const updates = issues.filter((i) => i.kind === "update").length;
  const [stateView, setStateView] = useState<"" | "down" | "warning" | "up" | "paused" | "update">("");
  const toggleState = (k: "down" | "warning" | "up" | "paused" | "update") => setStateView((v) => (v === k ? "" : k));
  const byState = useMemo(() => {
    if (!stateView) return [];
    const hit = (st: Sensor) => (stateView === "paused" ? !st.enabled : stateView === "update" ? st.enabled && st.type === "docker_image" && st.status === "warning" : st.enabled && st.status === stateView);
    return data.devices.map((d) => ({ d, sens: d.sensors.filter(hit) })).filter((x) => x.sens.length).sort((a, b) => a.d.name.localeCompare(b.d.name));
  }, [data.devices, stateView]);

  return (
    <div className="flex flex-col gap-5">
      <UpdateNotice info={update} />
      <div className="flex gap-2 md:flex-wrap" role="group" aria-label="State summary">
        <Chip label="Down" n={c.down ?? 0} tone="border-down-line bg-down-bg text-down-fg" active={stateView === "down"} onClick={() => toggleState("down")} />
        <Chip label="Warning" n={c.warning ?? 0} tone="border-warn-line bg-warn-bg text-warn-fg" active={stateView === "warning"} onClick={() => toggleState("warning")} />
        <Chip label="Up" n={c.up ?? 0} tone="border-up-line bg-up-bg text-up-fg" active={stateView === "up"} onClick={() => toggleState("up")} />
        <Chip label="Paused" n={c.paused ?? 0} tone="border-paused-line bg-paused-bg text-paused-fg" active={stateView === "paused"} onClick={() => toggleState("paused")} hideOnPhoneWhenZero />
        <Chip label="Updates" n={updates} tone="border-update-line bg-update-bg text-update-fg" active={stateView === "update"} onClick={() => toggleState("update")} />
        {inMaint > 0 ? <Chip label="Maintenance" n={inMaint} tone="border-line bg-panel text-muted" onClick={() => document.getElementById("maintenance")?.scrollIntoView({ behavior: "smooth", block: "start" })} /> : null}
      </div>
      <div className="-mt-3 flex justify-end">
          <details className="relative">
            <summary className="btn cursor-pointer list-none text-xs" aria-label="Choose what the overview shows">Customize</summary>
            <fieldset className="absolute right-0 z-20 mt-1 flex w-60 flex-col gap-1 rounded-xl border border-line bg-panel p-3 text-sm shadow-lg">
              <legend className="sr-only">Panels on the overview</legend>
              <span className="mb-1 text-xs text-muted">Shown only for you.</span>
            {([["maint", "Maintenance"], ["stacks", "Stacks and devices"], ["recent", "Recent changes"], ["top", "Busiest containers"]] as [Hideable, string][]).map(([k, l]) => (
                <label key={k} className="flex min-h-[28px] items-center gap-2"><input type="checkbox" checked={!hidden.has(k)} onChange={(e: ChangeEvent<HTMLInputElement>) => setShown(k, e.target.checked)} />{l}</label>
            ))}
            </fieldset>
          </details>
      </div>

      {stateView ? (
        <section aria-labelledby="st-h">
          <div className="mb-3 flex items-center gap-3">
            <h2 id="st-h" className="m-0 text-[15px] font-bold">Showing: {({ down: "Down", warning: "Warning", up: "Up", paused: "Paused", update: "Updates" } as const)[stateView]}<span className="font-medium text-muted"> · {byState.reduce((n, x) => n + x.sens.length, 0)} sensors on {byState.length} devices</span></h2>
            <button type="button" className="btn" onClick={() => setStateView("")}>Show all</button>
          </div>
          {byState.length === 0 ? <div className="card px-5 py-4 text-sm text-muted">Nothing in this state.</div> : (
            <ul className="card m-0 list-none divide-y divide-line p-0">
              {byState.map(({ d, sens }) => (
                <li key={d.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2.5 text-sm">
                  <a href={`#/device/${d.id}`} className="font-semibold text-accent underline">{d.name}</a>
                  <span className="flex flex-wrap gap-1.5">{sens.map((x) => <a key={x.id} href={`#/sensor/${x.id}`} className="rounded-full border border-line px-2 py-0.5 text-xs text-muted hover:text-ink">{x.name}</a>)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {banner ? <Banner issue={banner} now={now} canAct={canAct} notify={notify} reload={reload} /> : null}

      {issues.length === 0 ? (
        <div role="status" className="flex items-center gap-3 rounded-xl border border-up-line bg-up-bg px-5 py-4 text-up-fg">
          <Icon name="check" size={22} />
          <div>
            <div className="text-base font-bold">All good</div>
            <div className="text-sm">{c.up ?? 0} of {total} sensors are up. Nothing needs you right now.</div>
          </div>
        </div>
      ) : null}

      {list.length > 0 ? (
        <section id="attention" aria-labelledby="att-h">
          <div className="mb-3 flex items-center gap-3">
            <h2 id="att-h" className="m-0 text-[15px] font-bold">
              {banner ? "Also needs attention" : "Needs attention"}
              <span className="font-medium text-muted"> · {list.length}, most urgent first</span>
            </h2>
          </div>
          {list.length === 0 ? (
            <div className="card px-5 py-4 text-sm text-muted">Nothing in this state.</div>
          ) : (
            <div className="flex flex-wrap gap-3.5">
              {list.map((i) => <IssueCard key={i.key} issue={i} now={now} rev={rev} canAct={canAct} notify={notify} reload={reload} />)}
            </div>
          )}
        </section>
      ) : null}

      {hidden.has("maint") ? null : <MaintPanel devices={data.devices} canAct={canAct} notify={notify} reload={reload} />}

      <div ref={split.box} className={both ? "flex flex-col gap-[18px] lg:grid lg:gap-0 lg:[grid-template-columns:var(--cols)]" : "flex flex-col gap-[18px]"} style={both ? ({ "--cols": `${split.pct}% 18px minmax(0,1fr)` } as never) : undefined}>
        {hidden.has("stacks") ? null : <div className="min-w-0">
          <Panel id="groups-h" sizeKey="groups" title={issues.length ? "Stacks and devices" : "Everything is fine"} sub={`${c.up ?? 0} of ${total} sensors up`}>
            {groups.length === 0 ? <div className="text-sm text-muted">No sensors yet.</div> : groups.map((g) => (
              <a key={g.name} href={g.stack ? `#/manage?stack=${encodeURIComponent(g.name)}` : "#/manage"} className="-mx-2 flex items-center gap-3 rounded-lg border-t border-line px-2 py-2.5 text-sm hover:bg-page" aria-label={g.stack ? `Show the devices of stack ${g.name}` : `Show all devices (${g.name})`}>
                <span className="w-[140px] shrink-0 truncate font-semibold" title={g.name}>{g.name}</span>
                <span className="h-2 flex-1 overflow-hidden rounded bg-line" role="img" aria-label={`${g.up} of ${g.total} up`}>
                  <span className={`block h-2 ${g.worst === "down" ? "bg-down-solid" : g.worst === "warning" ? "bg-warn-solid" : "bg-up-solid"}`} style={{ width: `${Math.round((g.up / g.total) * 100)}%` }} />
                </span>
                <span className="w-14 shrink-0 text-right text-[13px] text-muted">{g.up} / {g.total}</span>
                <span aria-hidden="true" className="text-muted">›</span>
              </a>
            ))}
          </Panel>
        </div>}
        {both ? <Splitter split={split} /> : null}
        {hidden.has("recent") ? null : <div className="min-w-0">
          <Panel id="ev-h" sizeKey="recent" title="Recent changes">
            {events.length === 0 ? <div className="text-sm text-muted">No changes yet.</div> : events.map((e) => {
              const s = e.new === "down" ? "text-down-fg" : e.new === "warning" ? "text-warn-fg" : "text-up-fg";
              return (
                <div key={e.id} className="flex gap-3 border-t border-line py-2 text-[13px] leading-snug">
                  <span className="w-14 shrink-0 text-muted">{ago(e.ts, now)}</span>
                  <span className="min-w-0 flex-1">{e.device_name}{e.sensor_name ? ` / ${e.sensor_name}` : ""} <b className={s}>{e.new}</b></span>
                </div>
              );
            })}
            <a href="#/events" className="mt-1 inline-flex min-h-[28px] items-center text-[13px] font-semibold text-accent">All events</a>
          </Panel>
        </div>}
      </div>

      {hidden.has("top") ? null : <TopList rev={rev} />}

      <div className="text-xs text-muted">
        {link === "live" ? "Live: changes appear within a second." : link === "polling" ? "Updating every 10 seconds (live connection not available)." : "Waiting for the connection…"} · {data.name} v{data.version}{update?.newer && update.latest ? <> · <a className="font-semibold text-accent underline" href={update.url} target="_blank" rel="noopener noreferrer">v{update.latest} is available</a></> : null}
      </div>
    </div>
  );
}


