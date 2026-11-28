import { useEffect, useState, type ChangeEvent } from "react";
import { api } from "../api";

interface Row { id: number; ts: number; user: string; ip?: string; action: string; target: string; detail: string }

export function AuditPanel({ rev }: { rev: number }) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [q, setQ] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const id = window.setTimeout(() => {
      api<Row[]>("/api/audit?limit=300" + (q.trim() ? "&q=" + encodeURIComponent(q.trim()) : "")).then((r) => { setRows(r); setError(""); }).catch((e: Error) => setError(e.message));
    }, q ? 300 : 0);
    return () => window.clearTimeout(id);
  }, [q, rev]);
  const qs = q.trim() ? "&q=" + encodeURIComponent(q.trim()) : "";
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted">Download the log{q.trim() ? " (this search)" : ""} for the last 90 days:</span>
        <a className="btn" href={`/api/audit/export?fmt=csv${qs}`} download>CSV (Excel)</a>
        <a className="btn" href={`/api/audit/export?fmt=json${qs}`} download>JSON</a>
      </div>
      <input type="search" aria-label="Search the audit log" placeholder="Search user, action, target or detail" value={q} onChange={(e: ChangeEvent<HTMLInputElement>) => setQ(e.target.value)} className="h-10 w-full rounded-lg border border-line bg-panel px-3 text-sm md:max-w-sm" />
      {error ? <div role="alert" className="card p-4 text-sm text-down-fg">{error}</div> : null}
      {rows && !rows.length ? <div className="card p-6 text-center text-sm text-muted">Nothing recorded{q ? " for this search" : " yet"}.</div> : null}
      {rows && rows.length ? (
        <div className="card relative overflow-x-auto">
          <table className="w-full min-w-[620px] border-collapse text-sm">
            <caption className="sr-only">Audit log</caption>
            <thead className="border-b border-line bg-page/60 text-left text-[13px] text-muted"><tr>
              {["Time", "Who", "Action", "Target", "Details"].map((h) => <th key={h} scope="col" className="px-3 py-2">{h}</th>)}
            </tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-b border-line align-top last:border-b-0">
                  <td className="whitespace-nowrap px-3 py-2 text-muted">{new Date(r.ts * 1000).toLocaleString()}</td>
                  <td className="px-3 py-2">{r.user}{r.ip ? <span className="block text-xs text-muted">{r.ip}</span> : null}</td>
                  <td className="px-3 py-2 font-semibold">{r.action}</td>
                  <td className="px-3 py-2">{r.target}</td>
                  <td className="break-words px-3 py-2 text-muted">{r.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
