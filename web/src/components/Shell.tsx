import { useEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { api } from "../api";
import { getTheme, setTheme, type ThemePref } from "../theme";
import type { Brand, Device, LinkState, Role } from "../types";
import { Icon, Wordmark, type IconName } from "./ui";

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

interface NavItem { label: string; icon: IconName; href: string; need: Role }
const NAV: NavItem[] = [
  { label: "Overview", icon: "home", href: "#/", need: "viewer" },
  { label: "Events", icon: "clock", href: "#/events", need: "viewer" },
  { label: "Logs", icon: "logs", href: "#/logs", need: "operator" },
  { label: "Manage", icon: "manage", href: "#/manage", need: "operator" },
  { label: "Agents", icon: "agents", href: "#/agents", need: "admin" },
  { label: "Wall", icon: "wall", href: "#/wall", need: "viewer" },
  { label: "Settings", icon: "settings", href: "#/settings", need: "admin" },
];
const allowed = (role: Role) => NAV.filter((n) => RANK[role] >= RANK[n.need]);

function Logo({ brand, size }: { brand: Brand; size: number }) {
  return <img src={brand.logo || "/static/logo-mark.svg"} alt="" width={size} height={size} className="rounded-lg" />;
}

function ThemeButton({ className = "" }: { className?: string }) {
  const [pref, setPref] = useState<ThemePref>(getTheme());
  const next: Record<ThemePref, ThemePref> = { auto: "light", light: "dark", dark: "auto" };
  const label = pref === "auto" ? "Auto" : pref === "light" ? "Light" : "Dark";
  return (
    <button
      type="button"
      className={className}
      onClick={() => { const n = next[pref]; setTheme(n); setPref(n); }}
      aria-label={`Theme: ${label}. Click to change.`}
      title="Theme: follows the system when set to Auto"
    >
      <Icon name={pref === "dark" ? "moon" : "sun"} size={16} />
      <span>Theme: {label}</span>
    </button>
  );
}

async function signOut() {
  try { await api("/api/logout", "POST"); } catch { /* go to the login page anyway */ }
  window.location.href = "/login";
}

const isActive = (href: string, route: string) => href === "#/" ? route === "overview" : href === "#/" + route;

export function Sidebar({ brand, role, user, auth, attention, route }: { brand: Brand; role: Role; user: string; auth: boolean; attention: number; route: string }) {
  return (
    <nav aria-label="Main" className="sticky top-0 hidden h-screen w-[232px] shrink-0 flex-col gap-1.5 bg-nav px-3.5 py-5 text-navink md:flex">
      <div className="flex items-center gap-2.5 px-2 pb-5">
        <Logo brand={brand} size={32} />
        <span className="truncate text-xl font-bold tracking-wide text-white"><Wordmark name={brand.name} onNav /></span>
      </div>
      {allowed(role).map((n) => (
        <a
          key={n.label}
          href={n.href}
          aria-current={isActive(n.href, route) ? "page" : undefined}
          className={`flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium text-white hover:bg-white/10 ${isActive(n.href, route) ? "bg-white/15" : ""}`}
        >
          <Icon name={n.icon} />
          <span className="flex-1">{n.label}</span>
          {n.label === "Overview" && attention > 0 ? <span className="rounded-full bg-[#C83238] px-2 py-0.5 text-[11px] font-bold">{attention}</span> : null}
        </a>
      ))}
      <div className="flex-1" />
      <div className="border-t border-white/15 px-2 pt-3.5 text-[13px] leading-relaxed">
        <div className="font-semibold text-white">{user || "Not signed in"}</div>
        <div className="text-navink">{role === "admin" ? "Administrator" : role === "operator" ? "Operator" : "Viewer"}</div>
        <div className="mt-2 flex flex-col items-start gap-1">
          <ThemeButton className="inline-flex min-h-[32px] items-center gap-2 rounded-md text-navink hover:text-white" />
          {auth ? <a href="#/account" title="Account and security" className="inline-flex min-h-[32px] items-center gap-2 rounded-md text-navink hover:text-white">My account &amp; security</a> : null}
          {auth ? (
            <button type="button" onClick={() => void signOut()} className="inline-flex min-h-[32px] items-center gap-2 rounded-md text-navink hover:text-white">
              <Icon name="signout" size={16} /> Sign out
            </button>
          ) : null}
        </div>
      </div>
    </nav>
  );
}

export function SearchBox({ devices }: { devices: Device[] }) {
  const [q, setQ] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  const hits = useMemo(() => {
    const s = q.trim().toLowerCase();
    if (!s) return [];
    return devices.filter((d) => [d.name, d.host, d.grp ?? "", d.tags ?? ""].some((v) => v.toLowerCase().includes(s))).slice(0, 8);
  }, [q, devices]);
  const open = (d: Device) => { setQ(""); input.current?.blur(); window.location.hash = `#/device/${d.id}`; };
  return (
    <div className="relative">
      <label className="card flex min-h-[44px] md:min-h-[40px] items-center gap-2 px-3 text-[13px] text-muted">
        <Icon name="search" size={16} />
        <input
          ref={input}
          value={q}
          onChange={(e: ChangeEvent<HTMLInputElement>) => setQ(e.target.value)}
          onKeyDown={(e: ReactKeyboardEvent<HTMLInputElement>) => {
            if (e.key === "Enter" && hits[0]) open(hits[0]);
            if (e.key === "Escape") { setQ(""); input.current?.blur(); }
          }}
          aria-label="Search devices and containers" autoComplete="off" name="qw-find" spellCheck={false} enterKeyHint="search"
          placeholder="Search or jump to…  Ctrl K"
          className="w-full min-w-0 bg-transparent md:w-[220px] text-ink outline-none placeholder:text-muted"
        />
      </label>
      {hits.length > 0 ? (
        <ul className="card absolute inset-x-0 z-20 mt-1 list-none md:inset-x-auto md:right-0 md:w-[300px] overflow-hidden p-1 shadow-lg">
          {hits.map((d) => (
            <li key={d.id}>
              <a href={`#/device/${d.id}`} onClick={() => { setQ(""); input.current?.blur(); }} className="flex flex-col rounded-md px-3 py-2 text-sm hover:bg-page">
                <span className="font-semibold">{d.name}</span>
                <span className="text-xs text-muted">{d.grp || d.host_name || d.source}</span>
              </a>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function StaleStrip({ link }: { link: LinkState }) {
  if (link !== "stale") return null;
  return (
    <div role="status" className="sticky top-0 z-30 border-b border-warn-line bg-warn-bg px-4 py-2 text-center text-[13px] font-semibold text-warn-fg">
      Data may be out of date: no update received for a while. Trying to reconnect…
    </div>
  );
}

export function MobileHeader({ brand, attention }: { brand: Brand; attention: number }) {
  return (
    <header className="sticky top-0 z-20 flex items-center gap-2.5 bg-nav px-4 py-3 text-white md:hidden">
      <Logo brand={brand} size={30} />
      <span className="flex-1 truncate text-lg font-bold"><Wordmark name={brand.name} onNav /></span>
      <a href="#attention" aria-label={attention ? `${attention} items need attention` : "Nothing needs attention"} className="relative flex h-11 w-11 items-center justify-center rounded-lg">
        <Icon name="bell" size={22} />
        {attention > 0 ? <span className="absolute right-1 top-1.5 rounded-full bg-[#C83238] px-1.5 text-[10px] font-bold">{attention}</span> : null}
      </a>
    </header>
  );
}

export function MobileBar({ role, user, auth, route }: { role: Role; user: string; auth: boolean; route: string }) {
  const [menu, setMenu] = useState(false);
  const close = () => setMenu(false);
  useEffect(() => {
    window.addEventListener("hashchange", close);
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    window.addEventListener("keydown", esc);
    return () => { window.removeEventListener("hashchange", close); window.removeEventListener("keydown", esc); };
  }, []);
  const items = allowed(role);
  const main = items.filter((n) => ["Overview", "Events", "Logs"].includes(n.label));
  const more = items.filter((n) => !main.includes(n));
  return (
    <>
      {menu ? <div aria-hidden className="fixed inset-0 z-30 md:hidden" onClick={close} /> : null}
      {menu ? (
        <div className="card fixed inset-x-3 bottom-[76px] z-40 p-2 shadow-xl md:hidden" role="menu" onClick={close}>
          {more.map((n) => (
            <a key={n.label} href={n.href} role="menuitem" className="flex min-h-[48px] items-center gap-3 rounded-lg px-3 text-[15px] font-medium hover:bg-page">
              <Icon name={n.icon} /> {n.label}
            </a>
          ))}
          {auth ? <a href="#/account" className="flex min-h-[48px] items-center gap-3 rounded-lg px-3 text-[15px] font-medium hover:bg-page">My account &amp; security</a> : null}
          <ThemeButton className="flex min-h-[48px] w-full items-center gap-3 rounded-lg px-3 text-[15px] font-medium hover:bg-page" />
          {auth ? (
            <button type="button" onClick={() => void signOut()} className="flex min-h-[48px] w-full items-center gap-3 rounded-lg px-3 text-[15px] font-medium hover:bg-page">
              <Icon name="signout" /> Sign out ({user})
            </button>
          ) : null}
        </div>
      ) : null}
      <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-30 flex border-t border-line bg-panel px-1.5 pb-[max(10px,env(safe-area-inset-bottom))] pt-1.5 md:hidden">
        {main.map((n) => (
          <a key={n.label} href={n.href} aria-current={isActive(n.href, route) ? "page" : undefined} className={`flex min-h-[48px] flex-1 flex-col items-center justify-center gap-0.5 text-xs font-semibold ${isActive(n.href, route) ? "text-accent" : "text-muted"}`}>
            <Icon name={n.icon} size={22} />
            {n.label}
          </a>
        ))}
        <button type="button" aria-expanded={menu} onClick={() => setMenu((v) => !v)} className="flex min-h-[48px] flex-1 flex-col items-center justify-center gap-0.5 text-xs font-semibold text-muted">
          <Icon name="menu" size={22} />
          Menu
        </button>
      </nav>
    </>
  );
}
