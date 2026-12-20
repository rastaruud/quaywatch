import { useEffect, useState } from "react";
import { api } from "../../api";
import { Badge, Btn, Check, Field, Hint, Intro, Loading, Section, errText, useLoad, type Notify } from "./kit";

interface Quiet { enabled: boolean; start: string; end: string; days: number[]; now_quiet: boolean; tz: string }
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function QuietTab({ notify }: { notify: Notify }) {
  const { data, error, reload } = useLoad<Quiet>("/api/quiet");
  const [enabled, setEnabled] = useState(false);
  const [start, setStart] = useState("22:00");
  const [end, setEnd] = useState("07:00");
  const [days, setDays] = useState<number[]>([]);
  useEffect(() => { if (data) { setEnabled(data.enabled); setStart(data.start); setEnd(data.end); setDays(data.days); } }, [data]);
  if (!data) return <Loading error={error} />;
  const save = async () => {
    try { await api("/api/quiet", "PUT", { enabled, start, end, days }); notify("Quiet hours saved", "ok"); await reload(); } catch (e) { notify(errText(e), "err"); }
  };
  const flip = (d: number) => setDays(days.includes(d) ? days.filter((x) => x !== d) : [...days, d].sort());
  return (
    <div className="flex flex-col gap-4">
      <Intro>During quiet hours only real outages (<b>down</b>) and their recovery are sent. Warnings are still recorded in the events, but nobody is woken up for them. Pick the times in the server's time zone ({data.tz || "UTC"}).</Intro>
      <Section id="quiet" title="Quiet hours" aside={<Badge tone={data.now_quiet ? "warn" : ""}>{data.now_quiet ? "quiet right now" : enabled ? "not quiet now" : "off"}</Badge>}>
        <Check label="Hold back warnings during quiet hours" checked={enabled} onChange={setEnabled} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="From" type="time" value={start} onChange={setStart} />
          <Field label="Until" type="time" value={end} onChange={setEnd} />
        </div>
        <fieldset className="flex flex-wrap items-center gap-3 text-sm"><legend className="font-semibold">Days on which the quiet time starts</legend>
          {DAYS.map((n, i) => <Check key={n} label={n} checked={days.includes(i)} onChange={() => flip(i)} />)}
        </fieldset>
        <Hint>No day ticked = every day. A night from 22:00 to 07:00 ticked on Friday covers Friday night until Saturday morning. Maintenance windows, snoozes and acknowledgements work as before.</Hint>
        <div><Btn kind="primary" onClick={() => void save()}>Save</Btn></div>
      </Section>
    </div>
  );
}
