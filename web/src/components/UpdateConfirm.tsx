import { useEffect, useState } from "react";
import { api } from "../api";
import { Btn, Modal } from "./settings/kit";

/** Asks before a container is updated and links to the release notes of its image when they can be found. */
export function UpdateConfirm({ name, ext, onClose, onConfirm }: { name: string; ext: string; onClose: () => void; onConfirm: () => void }) {
  const [rn, setRn] = useState<{ url: string; image: string; source: string } | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    api<{ url: string; image: string; source: string }>(`/api/containers/${encodeURIComponent(ext)}/release-notes`).then((r) => { if (live) setRn(r); }).catch(() => { if (live) setRn(null); });
    return () => { live = false; };
  }, [ext]);
  return (
    <Modal title={`Update ${name}?`} onClose={onClose}>
      <p className="m-0 text-sm">The newest image is pulled and the container is recreated. If the new one does not come up, the old one is restored; otherwise the old one is deleted.</p>
      <p className="m-0 text-sm">
        {rn === undefined ? <span className="text-muted">Looking for the release notes…</span>
          : rn && rn.url ? <>Read what changed first: <a className="text-accent underline" href={rn.url} target="_blank" rel="noopener noreferrer">release notes for {rn.image || name} ↗</a> <span className="text-xs text-muted">(opens in a new tab)</span></>
          : <span className="text-muted">No release notes link is known for this image.</span>}
      </p>
      <div className="flex justify-end gap-2 border-t border-line pt-3"><Btn onClick={onClose}>Cancel</Btn><Btn kind="primary" onClick={onConfirm}>Update now</Btn></div>
    </Modal>
  );
}
