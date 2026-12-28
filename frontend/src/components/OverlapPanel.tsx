import CollapsiblePanel, { ScrollBox } from "./CollapsiblePanel";
import { useState } from "react";

import Caveat from "./Caveat";
import StatGrid from "./StatGrid";
import StatTile from "./StatTile";
import { formatWeight } from "../lib/format";
import type { CompanyOverlapItem, ConcentrationSummary } from "../types/portfolio";

/* Sotto questa copertura il sottostante che vediamo non e' il fondo: e' la sua punta.
   I fondi a gestione attiva pubblicano solo le prime posizioni (Morningstar ne
   restituisce dieci, per circa il 50%), e la concentrazione calcolata li' sopra
   sembrerebbe altissima solo perche' le posizioni piccole non le vediamo. */
const FULL_COVERAGE_PCT = 95;

/**
 * Sovrapposizione fra fondi e concentrazione del sottostante reale: quanta della
 * stessa societa' possiedi davvero sommando i fondi, e quanto e' concentrato.
 */
export default function OverlapPanel({
  overlaps,
  concentration,
  coveragePct,
  maxRows = 12
}: {
  overlaps: CompanyOverlapItem[];
  concentration: ConcentrationSummary;
  /** Quanta parte del sottostante i fondi pubblicano davvero. */
  coveragePct?: number | null;
  maxRows?: number;
}) {
  const partial = coveragePct != null && coveragePct < FULL_COVERAGE_PCT;
  return (
    <CollapsiblePanel panelId="overlaps" defaultOpen={false} title="Sovrapposizione e concentrazione">
      <div className="panel-header">

        <span>{concentration.distinct_holdings} titoli distinti nel sottostante</span>
      </div>

      <StatGrid>
        <StatTile
          label="Prime 10 società"
          value={formatWeight(concentration.top10_weight_pct)}
          detail="del sottostante coperto"
        />
        <StatTile
          label="Indice HHI"
          value={concentration.hhi.toLocaleString("it-IT")}
          detail={hhiLabel(concentration.hhi)}
        />
        <StatTile
          label="Titoli distinti"
          value={concentration.distinct_holdings.toLocaleString("it-IT")}
          detail="società uniche viste dal look-through"
        />
      </StatGrid>

      {partial ? (
        <Caveat kind="limit" label="Metà del fondo">
          Questi numeri guardano solo il {formatWeight(coveragePct as number)} del sottostante
          che i fondi pubblicano. I fondi a gestione attiva dichiarano soltanto le prime
          posizioni: la concentrazione qui sopra sembra alta anche perché le posizioni piccole
          non si vedono, e le società in comune sono quelle che si vedono — non tutte quelle
          che hai.
        </Caveat>
      ) : null}

      <OverlapList overlaps={overlaps} maxRows={maxRows} />
    </CollapsiblePanel>
  );
}

function OverlapList({ overlaps, maxRows }: { overlaps: CompanyOverlapItem[]; maxRows: number }) {
  const [expanded, setExpanded] = useState<string | null>(null);

  if (!overlaps.length) {
    return (
      <p className="muted-paragraph">
        Nessuna società è presente in più di un fondo: nessuna sovrapposizione da segnalare.
      </p>
    );
  }

  const visible = overlaps.slice(0, maxRows);
  const hidden = overlaps.length - visible.length;

  return (
    <>
      <h3 className="overlap-heading">Società presenti in più fondi</h3>
      <ScrollBox scrollId="overlap-panel-1" className="overlap-list" label="Società presenti in più fondi">
        {visible.map((item) => {
          const key = item.isin || item.name;
          const isOpen = expanded === key;
          return (
            <div className="overlap-item" key={key}>
              <button
                type="button"
                className="overlap-row"
                onClick={() => setExpanded(isOpen ? null : key)}
                aria-expanded={isOpen}
              >
                <span className="overlap-caret">{isOpen ? "▾" : "▸"}</span>
                <span className="overlap-name">{item.name}</span>
                <span className="overlap-weight">
                  <strong>{formatWeight(item.weight_pct)}</strong> · {item.contributions.length} fondi
                </span>
              </button>
              {isOpen ? (
                <ul className="overlap-breakdown">
                  {item.contributions.map((contribution) => (
                    <li key={contribution.card_id}>
                      <span>{contribution.card_name || contribution.card_id}</span>
                      <span>{formatWeight(contribution.weight_pct)}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          );
        })}
      </ScrollBox>
      {hidden > 0 ? (
        <p className="exposure-tail">
          Altre {hidden} società in più fondi.
        </p>
      ) : null}
    </>
  );
}

/** Soglie indicative di lettura, non una regola: l'HHI va contestualizzato. */
function hhiLabel(hhi: number): string {
  if (hhi < 1500) return "diversificato";
  if (hhi < 2500) return "moderatamente concentrato";
  return "concentrato";
}
