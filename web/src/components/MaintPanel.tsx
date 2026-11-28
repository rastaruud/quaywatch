import { api } from "../api";
import type { Device } from "../types";
import { when, type Notify } from "./settings/kit";

interface Group { key: string; name: string; until: number | null; auto: boolean; devices: Device[] }

/** Which devices are in maintenance right now, grouped by window, so nobody has to open every container to find out. */
export function MaintPanel({ devices, canAct, notify, reload }: { devices: Device[]; canAct: boolean; notify: Notify; reload: () => void }) {
  const groups = new Map<string, Group>();
  for (const d of devices) {
    if (!d.maint) continue;
    const key = `${d.maint.name}|${d.maint.until ?? ""}`;
    const g = groups.get(key) ?? { key, name: d.maint.name, until: d.maint.until, auto: d.maint.auto, devices: [] };
    g.devices.push(d);
    groups.set(key, g);
  }
  const list = [...groups.values()].sort((a, b) => (a.until ?? 1e12) - (b.until ?? 1e12));
  if (!list.length) return null;
  const total = list.reduce((n, g) => n + g.devices.length, 0);

  const end = async (g: Group) => {
    try {
      await Promise.all(g.devices.map((d) => api(`/api/devices/${d.id}/mute`, "DELETE")));
      notify(`Maintenance “${g.name}” ended`, "ok");
    } catch (e) { notify((e as Error).message, "err"); }
    reload();
  };

  return (
    <section id="maintenance" aria-labelledby="maint-h" className="card p-4">
      <h2 id="maint-h" className="m-0 mb-1 text-[15px] font-bold">In maintenance <span className="font-medium text-muted">· {total} {total === 1 ? "device" : "devices"}</span></h2>
      <p className="m-0 mb-3 text-[13px] text-muted">Alerts and auto-restart are paused for these devices. They are still checked and their history is kept.</p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {list.map((g) => (
          <li key={g.key} className="rounded-lg border border-line p-3">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
              <span aria-hidden>🔧</span>
              <b>{g.name}</b>
              <span className="text-muted">{g.until ? `until ${when(g.until)}` : "scheduled window"}</span>
              <span className="flex-1" />
              {canAct && g.auto && g.until ? <button type="button" className="btn" onClick={() => void end(g)}>End now</button> : <a className="btn" href="#/settings/maintenance">Schedule</a>}
            </div>
            {g.devices.length <= 6 ? (
              <div className="mt-2 flex flex-wrap gap-1.5">{g.devices.map((d) => <DeviceChip key={d.id} d={d} />)}</div>
            ) : (
              <details className="mt-2">
                <summary className="cursor-pointer text-[13px] text-muted">{g.devices.length} devices</summary>
                <div className="mt-2 flex flex-wrap gap-1.5">{g.devices.map((d) => <DeviceChip key={d.id} d={d} />)}</div>
              </details>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

const DeviceChip = ({ d }: { d: Device }) => <a href={`#/device/${d.id}`} className="inline-flex min-h-[28px] items-center rounded-full border border-line px-2.5 text-xs hover:border-accent hover:text-accent">{d.name}</a>;
