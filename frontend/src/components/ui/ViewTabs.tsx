import type { ReactNode } from "react";

interface ViewTab<T extends string> {
  value: T;
  label: ReactNode;
}

/**
 * Le schede di una pagina: bottoni che dicono dove sei (aria-current), non link.
 * `after` aggiunge accanto all'etichetta un conteggio o un pallino.
 */
export default function ViewTabs<T extends string>({ label, tabs, active, onChoose, after, compact = false }: {
  label: string;
  tabs: readonly ViewTab<T>[];
  active: T;
  onChoose: (value: T) => void;
  after?: (value: T) => ReactNode;
  /** Senza il margine delle viste di pagina: le schede dei risultati. */
  compact?: boolean;
}) {
  return <nav className={compact ? "tab-bar" : "tab-bar portfolio-view-nav"} aria-label={label}>
    {tabs.map((item) => <button key={item.value} type="button" className={active === item.value ? "tab active" : "tab"}
      aria-current={active === item.value ? "page" : undefined} onClick={() => onChoose(item.value)}>
      {item.label}{after?.(item.value)}
    </button>)}
  </nav>;
}

/** Il numero accanto all'etichetta di una scheda; niente se non c'è. */
export function TabCount({ value }: { value: ReactNode }) {
  return value == null ? null : <span className="tab-count">{value}</span>;
}
