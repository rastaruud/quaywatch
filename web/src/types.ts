export type Role = "admin" | "operator" | "viewer";

export interface Sensor {
  id: number;
  device_id: number;
  name: string;
  type: string;
  auto?: boolean;
  status: string;            // up | warning | down | unknown
  value: number | null;
  unit: string;
  message: string;
  last_check: number | null;
  since: number | null;      // unix seconds: in this state since
  enabled: boolean;
  interval: number;
  ack_by?: string | null;
  ack_ts?: number | null;
  ack_note?: string | null;
  snooze_until?: number | null;
  runbook?: string;                  // short "what to do" note, shown with alerts
  flap_limit?: number | null;        // null = general setting, 0 = never "flapping"
  warn?: number | null;
  crit?: number | null;
  config?: Record<string, string | number | boolean | null>;
}

export interface Device {
  id: number;
  name: string;
  host: string;
  source: string;            // docker | agent | manual
  ext_id: string | null;     // container reference for docker devices
  url?: string;
  tags?: string;
  grp?: string | null;       // compose stack
  parent_id: number | null;
  parent_ids?: number[];       // everything this device depends on (parent_id is the first)
  host_name?: string | null;
  sensors: Sensor[];
  maint: { name: string; until: number | null; auto: boolean } | null;
  agent?: { id: number; last_seen: number | null; hostname?: string | null; os?: string | null; version?: string | null; cores?: number | null };
  ar_delay?: number;
  ar_max?: number;
  public?: number;
  autorestart?: boolean;
  auto_update?: string;
}

export interface UpdateInfo { enabled: boolean; current: string; latest: string | null; newer: boolean; checked: number | null; error: string; url: string }

export interface Overview {
  counts: Record<string, number>;
  devices: Device[];
  time: number;
  readonly: boolean;
  version: string;
  auth: boolean;
  user: string;
  role: Role;
  name: string;
  tagline?: string;
  accent?: string;
  logo?: string;
  tz?: string;
  types?: Record<string, { label: string; unit: string; manual: boolean; low: boolean }>;
}

export interface Brand {
  name: string;
  tagline?: string;
  accent?: string;
  logo?: string;
  version?: string;
}

export interface EventRow {
  id: number;
  ts: number;
  sensor_id: number | null;
  device_name: string;
  sensor_name: string;
  old: string;
  new: string;
  message: string;
}

export interface HistoryPoint { t: number; v: number | null; v2?: number | null; r: number }
export interface History { points: HistoryPoint[]; from: number; to: number; bucket: number; range: string }

export type LinkState = "live" | "polling" | "stale";

export type Hideable = "maint" | "stacks" | "recent" | "top";
export interface SavedView { name: string; q: string; stack: string; maint: boolean; key: "name" | "status" | "stack" | "host"; dir: 1 | -1 }
export interface MyPrefs { hide?: Hideable[]; views?: SavedView[] }
