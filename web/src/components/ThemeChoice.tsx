import { useState, type ChangeEvent } from "react";
import { getTheme, setTheme, type ThemePref } from "../theme";

const OPTIONS: [ThemePref, string][] = [["auto", "Automatic (follow this device)"], ["light", "Light"], ["dark", "Dark"]];

/** Light / dark / automatic. The choice is kept in this browser (it is not an account setting). */
export function ThemeChoice() {
  const [pref, setPref] = useState<ThemePref>(getTheme());
  return (
    <fieldset className="m-0 flex flex-wrap gap-x-5 gap-y-1 border-0 p-0 text-sm">
      <legend className="mb-1 font-semibold">Theme</legend>
      {OPTIONS.map(([k, l]) => (
        <label key={k} className="flex min-h-[28px] items-center gap-2">
          <input type="radio" name="theme" value={k} checked={pref === k} onChange={(e: ChangeEvent<HTMLInputElement>) => { if (e.target.checked) { setTheme(k); setPref(k); } }} />{l}
        </label>
      ))}
    </fieldset>
  );
}
