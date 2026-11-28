import { useState } from "react";
import type { UpdateInfo } from "../types";

const KEY = "qw-update-dismissed";
const read = () => { try { return window.localStorage.getItem(KEY) ?? ""; } catch { return ""; } };

/** "Newer version detected - consider updating". Can be hidden for that one version; a still newer version shows it again. */
export function UpdateNotice({ info }: { info: UpdateInfo | null }) {
  const [hidden, setHidden] = useState(read());
  if (!info || !info.enabled || !info.newer || !info.latest || hidden === info.latest) return null;
  const hide = () => { try { window.localStorage.setItem(KEY, info.latest ?? ""); } catch { /* private mode */ } setHidden(info.latest ?? ""); };
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-update-line bg-update-bg px-4 py-3 text-sm text-update-fg">
      <span className="font-bold">Newer version detected: v{info.latest}</span>
      <span>You run v{info.current}. Consider updating (Portainer: Pull and redeploy).</span>
      <a className="font-semibold underline" href={info.url} target="_blank" rel="noopener noreferrer">What is new</a>
      <span className="flex-1" />
      <button type="button" className="min-h-[28px] rounded px-2 font-semibold underline" onClick={hide}>Hide</button>
    </div>
  );
}
