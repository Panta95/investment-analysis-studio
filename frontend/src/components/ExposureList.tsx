import CollapsiblePanel, { ScrollBox } from "./CollapsiblePanel";
import { useState } from "react";

import { formatWeight, plural } from "../lib/format";
import { HOLDINGS_UNIT } from "./charts/donutSlices";
import type { CountUnit } from "./charts/donutSlices";
import type { PortfolioExposureItem } from "../types/portfolio";
import RevealMoreButton from "./RevealMoreButton";

export interface ExposureItem {
  label: string;
  weight: number;
  count: number;
}

export function toExposureItems(items: PortfolioExposureItem[]): ExposureItem[] {
  return items.map((item) => ({
    label: item.label,
    weight: item.weight_pct,
    count: item.count
  }));
}

// Quante voci si scoprono a ogni click sotto le prime `maxItems`.
const REVEAL_STEP = 25;

export default function ExposureList({
  title,
  items,
  maxItems = 12,
  unit = HOLDINGS_UNIT
}: {
  title: string;
  items: ExposureItem[];
  maxItems?: number;
  /** Cosa conta il numero accanto al peso: titoli, oppure fondi. */
  unit?: CountUnit;
}) {
  // Parte collassata a `maxItems`: la coda di paesi e settori puo' essere lunga,
  // e la si scopre a blocchi dentro un riquadro scorrevole invece di allungare
  // la pagina.
  const [visibleCount, setVisibleCount] = useState(maxItems);
  const visibleItems = items.slice(0, visibleCount);
  const hiddenItems = items.slice(visibleCount);
  const hiddenWeight = hiddenItems.reduce((sum, item) => sum + item.weight, 0);
  const maxWeight = Math.max(...visibleItems.map((item) => item.weight), 0);
  const maxCount = Math.max(...visibleItems.map((item) => item.count), 0);
  const expanded = visibleCount > maxItems;

  return (
    <CollapsiblePanel panelId={`exposure-${title}`} className="snapshot-exposure-block" title={title} summary={`${items.length} voci`}>
      {visibleItems.length ? (
        <>
          <ScrollBox scrollId="exposure-list-1" scopeId={title} className="exposure-list" label={title}>
            {visibleItems.map((item) => {
              // La barra e' lunga quanto il peso, non quanto il peso *piu' grande*.
              // Rapportarla al massimo faceva sembrare "United States 46,92%" e
              // "Technology 34,12%" la stessa cosa -- entrambe una barra piena, cioe'
              // tutto -- e la barra si legge prima del numero. Il minimo di 0,6% serve
              // solo a non far sparire del tutto le voci minuscole.
              const basis =
                maxWeight > 0 ? item.weight / 100 : item.count / Math.max(maxCount, 1);
              const width = `${Math.min(Math.max(basis * 100, 0.6), 100).toFixed(2)}%`;
              return (
                <div className="exposure-item" key={item.label}>
                  <div>
                    <span>{item.label}</span>
                    <span>
                      <strong>{formatWeight(item.weight)}</strong> ·{" "}
                      {plural(item.count, unit.one, unit.many)}
                    </span>
                  </div>
                  <div className="exposure-bar" aria-hidden="true">
                    <span style={{ width }} />
                  </div>
                </div>
              );
            })}
          </ScrollBox>
          <RevealMoreButton
            hiddenCount={hiddenItems.length}
            step={REVEAL_STEP}
            noun="voci"
            collapsible={expanded}
            detail={<strong>{formatWeight(hiddenWeight)}</strong>}
            onMore={() => setVisibleCount((current) => current + REVEAL_STEP)}
            onCollapse={() => setVisibleCount(maxItems)}
          />
        </>
      ) : (
        <p className="muted-paragraph">Nessun dato classificabile.</p>
      )}
    </CollapsiblePanel>
  );
}
