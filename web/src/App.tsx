import { useCallback, useMemo, useRef, useState } from "react";
import { MobileBar, MobileHeader, SearchBox, Sidebar, StaleStrip } from "./components/Shell";
import { CommandPalette } from "./components/CommandPalette";
import { MapPage } from "./components/DependencyMap";
import { OverviewPage } from "./components/Overview";
import { SettingsPage } from "./components/settings/Settings";
import { EventsPage } from "./components/Events";
import { AgentsPage } from "./components/Agents";
import { LogsPage } from "./components/Logs";
import { AccountPage } from "./components/Account";
import { DevicePage } from "./components/Device";
import { SensorPage } from "./components/SensorPage";
import { ManagePage } from "./components/Manage";
import { WallPage } from "./components/Wall";
import { buildIssues } from "./derive";
import { useBrand, useHashParts, useNow, useOverview, useRoute, useSystemTheme } from "./hooks";

const RANK_OK = (r: string) => r === "operator" || r === "admin";

export default function App() {
  const brand = useBrand();
  useSystemTheme();
  const route = useRoute();
  const parts = useHashParts();
  const title = route === "events" ? "Events" : route === "logs" ? "Logs" : route === "manage" ? "Manage" : route === "agents" ? "Agents" : route === "map" ? "Dependency map" : route === "settings" ? "Settings" : route === "device" ? "Device" : route === "sensor" ? "Sensor" : route === "account" ? "My account" : "Overview";
  const { data, link, error, rev, reload } = useOverview();
  const now = useNow();
  const [toast, setToast] = useState<{ msg: string; tone: "ok" | "err" } | null>(null);
  const timer = useRef(0);
  const notify = useCallback((msg: string, tone: "ok" | "err") => {
    window.clearTimeout(timer.current);
    setToast({ msg, tone });
    timer.current = window.setTimeout(() => setToast(null), 4500);
  }, []);
  const issues = useMemo(() => (data ? buildIssues(data.devices, now) : []), [data, now]);
  const attention = issues.filter((i) => i.kind !== "update" && !i.acked).length;
  const role = data?.role ?? "viewer";

  if (data && route === "wall") return <WallPage data={data} />;

  return (
    <div className="flex min-h-full flex-col md:flex-row">
      <Sidebar brand={brand} role={role} user={data?.user ?? ""} auth={data?.auth ?? false} attention={attention} route={route} />
      <div className="flex min-w-0 flex-1 flex-col">
        <MobileHeader brand={brand} attention={attention} />
        <StaleStrip link={link} />
        <main className="flex-1 px-4 pb-28 pt-4 md:px-8 md:pb-10 md:pt-6">
          <h1 className="sr-only md:hidden">{title}</h1>
          <div className="mb-5 hidden items-center gap-3 md:flex">
            <h1 className="m-0 flex-1 text-2xl font-bold">{title}</h1>
            {data ? <SearchBox devices={data.devices} /> : null}
          </div>
          {data ? <div className="mb-3 md:hidden"><SearchBox devices={data.devices} /></div> : null}
          {route === "account" ? (
            <AccountPage now={now} notify={notify} />
          ) : data && route === "device" && Number(parts[1]) ? (
            <DevicePage data={data} id={Number(parts[1])} now={now} rev={rev} notify={notify} reload={reload} />
          ) : data && route === "sensor" && Number(parts[1]) ? (
            <SensorPage data={data} id={Number(parts[1])} now={now} rev={rev} notify={notify} reload={reload} />
          ) : data && route === "map" ? (
            <MapPage data={data} />
          ) : data && route === "events" ? (
            <EventsPage rev={rev} now={now} admin={role === "admin"} />
          ) : data && route === "logs" && RANK_OK(role) ? (
            <LogsPage devices={data.devices} notify={notify} />
          ) : data && route === "manage" && RANK_OK(role) ? (
            <ManagePage devices={data.devices} role={role} notify={notify} reload={reload} />
          ) : data && route === "agents" && role === "admin" ? (
            <AgentsPage devices={data.devices} now={now} rev={rev} notify={notify} reload={reload} />
          ) : data && route === "settings" && role === "admin" ? (
            <SettingsPage data={data} now={now} notify={notify} reload={reload} />
          ) : data ? (
            <OverviewPage data={data} issues={issues} rev={rev} now={now} link={link} notify={notify} reload={reload} />
          ) : error ? (
            <div role="alert" className="card flex flex-col items-start gap-3 p-5">
              <div className="font-bold">The data could not be loaded</div>
              <div className="text-sm text-muted">{error}</div>
              <button type="button" className="btn" onClick={reload}>Try again</button>
            </div>
          ) : (
            <div role="status" className="text-sm text-muted">Loading…</div>
          )}
        </main>
      </div>
      {data ? <CommandPalette data={data} /> : null}
      <MobileBar role={role} user={data?.user ?? ""} auth={data?.auth ?? false} route={route} />
      {toast ? (
        <div role="status" className={`fixed bottom-24 right-4 z-50 max-w-[90vw] rounded-lg border px-4 py-3 text-sm font-semibold shadow-lg md:bottom-6 ${toast.tone === "ok" ? "border-up-line bg-up-bg text-up-fg" : "border-down-line bg-down-bg text-down-fg"}`}>
          {toast.msg}
        </div>
      ) : null}
    </div>
  );
}
