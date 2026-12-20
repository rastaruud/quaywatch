import { Badge, Btn, Hint, Intro, Loading, Section, useLoad } from "./kit";

interface Item { id: string; label: string; status: "ok" | "warn" | "fail"; detail: string }
interface Res { status: "ok" | "warn" | "fail"; items: Item[]; time: number }
const TONE = { ok: "ok", warn: "warn", fail: "bad" } as const;
const WORD = { ok: "ok", warn: "check", fail: "problem" } as const;

export function SelfCheckTab() {
  const { data, error, reload } = useLoad<Res>("/api/selfcheck");
  if (!data) return <Loading error={error} />;
  const bad = data.items.filter((i) => i.status !== "ok").length;
  return (
    <div className="flex flex-col gap-4">
      <Intro>Is Quaywatch itself healthy? A monitor that quietly stopped working is worse than none. This page checks the database, free space, the check scheduler, Docker, notifications, the public address, the time zone and sign-in.</Intro>
      <Section id="selfcheck" title={bad ? `${bad} thing${bad === 1 ? "" : "s"} to look at` : "Everything looks fine"} aside={<><Badge tone={TONE[data.status]}>{WORD[data.status]}</Badge><Btn onClick={() => void reload()}>Check again</Btn></>}>
        <ul className="m-0 flex list-none flex-col p-0">
          {data.items.map((i) => (
            <li key={i.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-t border-line py-2 text-sm first:border-t-0">
              <span className="w-56 shrink-0 font-semibold">{i.label}</span>
              <Badge tone={TONE[i.status]}>{WORD[i.status]}</Badge>
              <span className="min-w-0 flex-1 break-words text-muted">{i.detail}</span>
            </li>
          ))}
        </ul>
        <Hint>The result is not stored. It shows how things are at this moment.</Hint>
      </Section>
    </div>
  );
}
