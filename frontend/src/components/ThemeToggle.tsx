import { useEffect, useState } from "react";

import SegmentedControl from "./SegmentedControl";
import { ThemeChoice, applyTheme, readTheme, watchSystemTheme } from "../lib/theme";

const OPTIONS: Array<{ value: ThemeChoice; label: string }> = [
  { value: "auto", label: "Auto" },
  { value: "light", label: "Chiaro" },
  { value: "dark", label: "Scuro" }
];

/**
 * Chiaro, scuro, o quello che vuole il sistema.
 *
 * "Auto" e' il predefinito, e con Auto la app segue il sistema anche mentre e' aperta:
 * il computer passa allo scuro al tramonto, e la app passa con lui senza ricaricare.
 */
export default function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>(() => readTheme());

  useEffect(() => {
    applyTheme(choice);
    if (choice !== "auto") return;
    return watchSystemTheme(() => applyTheme("auto"));
  }, [choice]);

  return (
    <SegmentedControl
      ariaLabel="Tema"
      small
      options={OPTIONS.map((option) => ({ value: option.value, label: option.label }))}
      value={choice}
      onChange={(value) => setChoice(value as ThemeChoice)}
    />
  );
}
