import { useState } from "react";
import { api } from "../api";
import type { Sensor } from "../types";
import { Field, FormModal, Select, type Notify } from "./settings/kit";

const SNOOZE: [string, string][] = [["1", "1 hour"], ["4", "4 hours"], ["24", "24 hours"], ["72", "3 days"], ["168", "7 days"]];

/** Acknowledge a problem with a note, and/or snooze a sensor (no notifications) for a while. */
export function AckDialog({ sensor, device, snoozeFirst, onClose, onDone, notify }: {
  sensor: Pick<Sensor, "id" | "name" | "status">; device?: string; snoozeFirst?: boolean; onClose: () => void; onDone: () => void; notify: Notify;
}) {
  const problem = sensor.status === "down" || sensor.status === "warning";
  const [note, setNote] = useState("");
  const [hours, setHours] = useState(problem && !snoozeFirst ? "0" : "4");
  const options: [string, string][] = problem ? [["0", "Do not snooze, just acknowledge"], ...SNOOZE] : SNOOZE;
  return (
    <FormModal title={`${problem && hours === "0" ? "Acknowledge" : "Snooze"}: ${device ? `${device} / ` : ""}${sensor.name}`} saveLabel={hours === "0" ? "Acknowledge" : "Snooze"} onClose={onClose}
      onSave={async () => {
        await api(`/api/sensors/${sensor.id}/ack`, "POST", { note: note.trim(), snooze_hours: Number(hours) });
        notify(hours === "0" ? "Acknowledged" : "Snoozed", "ok"); onDone();
      }}>
      <Select label="Notifications" value={hours} onChange={setHours} options={options}
        hint={hours === "0" ? "Stops reminder and escalation mails for this problem." : "No mails or push messages for this sensor until the time is over, also when it goes up and down. The status stays visible."} />
      <Field label="Note (optional)" value={note} onChange={setNote} placeholder="e.g. ISP maintenance until 18:00" hint="Shown next to the problem for everyone." />
    </FormModal>
  );
}
