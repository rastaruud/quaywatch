import { useEffect, useState } from "react";
import type { Overview } from "../../types";
import { BackupTab } from "./Backup";
import { GeneralTab } from "./General";
import { HooksTab } from "./Hooks";
import { HostsTab } from "./Hosts";
import { KeysTab } from "./Keys";
import { MailTab } from "./Mail";
import { MaintenanceTab } from "./Maintenance";
import { NotificationsTab } from "./Notifications";
import { SchedulesTab } from "./Schedules";
import { SecondPlaceTab } from "./SecondPlace";
import { QuietTab } from "./Quiet";
import { SelfCheckTab } from "./SelfCheck";
import { SecurityTab } from "./Security";
import { SsoTab } from "./Sso";
import { StatusTab } from "./StatusPage";
import { UsersTab } from "./Users";
import type { Notify } from "./kit";

const GROUPS: { key: string; label: string; tabs: [string, string][] }[] = [   // sections and pages in alphabetical order
  { key: "access", label: "Access", tabs: [["security", "Security"], ["sso", "Single sign-on"], ["users", "Users"]] },
  { key: "alerts", label: "Alerts", tabs: [["mail", "E-mail"], ["maintenance", "Maintenance"], ["notifications", "Notifications"], ["quiet", "Quiet hours"], ["second", "Second place"]] },
  { key: "integrations", label: "Integrations", tabs: [["keys", "API keys"], ["status", "Status page"], ["hooks", "Webhooks"]] },
  { key: "system", label: "System", tabs: [["backup", "Backup & import"], ["hosts", "Docker hosts"], ["general", "General"], ["schedules", "Scheduled actions"], ["selfcheck", "Self-check"]] },
];
const ALL = GROUPS.flatMap((g) => g.tabs.map(([k]) => k));

const subTab = () => { const t = window.location.hash.replace(/^#\/?/, "").split(/[?]/)[0].split("/")[1] ?? ""; return ALL.includes(t) ? t : GROUPS[0].tabs[0][0]; };

export function SettingsPage({ data, now, notify, reload }: { data: Overview; now: number; notify: Notify; reload: () => void }) {
  const [tab, setTab] = useState(subTab);
  useEffect(() => {
    const on = () => setTab(subTab());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const group = GROUPS.find((g) => g.tabs.some(([k]) => k === tab)) ?? GROUPS[0];
  return (
    <div className="flex flex-col gap-4">
      <nav aria-label="Settings sections" className="flex flex-col gap-2">
        <div className="flex gap-1 border-b border-line">
          {GROUPS.map((g) => (
            <a key={g.key} href={`#/settings/${g.tabs[0][0]}`} aria-current={g.key === group.key ? "page" : undefined}
              className={`-mb-px min-h-[44px] flex-1 border-b-2 px-3 py-2.5 text-center text-sm font-semibold sm:flex-none sm:px-5 ${g.key === group.key ? "border-accent text-accent" : "border-transparent text-muted hover:text-ink"}`}>{g.label}</a>
          ))}
        </div>
        <div role="group" aria-label={`${group.label} pages`} className="flex flex-wrap gap-1.5 pt-1">
          {group.tabs.map(([k, l]) => (
            <a key={k} href={`#/settings/${k}`} aria-current={tab === k ? "page" : undefined} className={`btn min-h-[40px] rounded-full ${tab === k ? "border-accent bg-accent/10 text-accent" : ""}`}>{l}</a>
          ))}
        </div>
      </nav>
      <div key={tab}>
        {tab === "notifications" ? <NotificationsTab notify={notify} /> : null}
        {tab === "mail" ? <MailTab devices={data.devices} types={data.types ?? {}} notify={notify} /> : null}
        {tab === "maintenance" ? <MaintenanceTab devices={data.devices} tz={data.tz ?? ""} notify={notify} /> : null}
        {tab === "quiet" ? <QuietTab notify={notify} /> : null}
        {tab === "selfcheck" ? <SelfCheckTab /> : null}
        {tab === "second" ? <SecondPlaceTab now={now} notify={notify} /> : null}
        {tab === "schedules" ? <SchedulesTab devices={data.devices} notify={notify} /> : null}
        {tab === "hosts" ? <HostsTab devices={data.devices} notify={notify} reload={reload} /> : null}
        {tab === "users" ? <UsersTab me={data.user} now={now} notify={notify} /> : null}
        {tab === "security" ? <SecurityTab notify={notify} /> : null}
        {tab === "sso" ? <SsoTab notify={notify} /> : null}
        {tab === "keys" ? <KeysTab now={now} notify={notify} /> : null}
        {tab === "hooks" ? <HooksTab devices={data.devices} now={now} notify={notify} /> : null}
        {tab === "status" ? <StatusTab name={data.name} notify={notify} /> : null}
        {tab === "backup" ? <BackupTab name={data.name} notify={notify} reload={reload} /> : null}
        {tab === "general" ? <GeneralTab data={data} notify={notify} reload={reload} /> : null}
      </div>
    </div>
  );
}
