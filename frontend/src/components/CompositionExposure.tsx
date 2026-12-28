import { useState } from "react";

import { ASSET_CLASS_COLORS } from "../lib/assetAllocation";
import type { PortfolioComposition } from "../types/portfolio";
import Caveat from "./Caveat";
import DonutChart from "./charts/DonutChart";
import { FUNDS_UNIT } from "./charts/donutSlices";
import ExposureList, { toExposureItems } from "./ExposureList";
import LeverageBars from "./LeverageBars";
import { formatWeight } from "../lib/format";
import OverlapPanel from "./OverlapPanel";
import SegmentedControl from "./SegmentedControl";

// Il valore del selettore che non filtra niente. Non e' una classe di attivo, per
// questo non puo' collidere con le chiavi del backend ('equity', 'bond'...).
const ALL = "all";

/**
 * Le quattro viste della composizione: a ciambella cio' che e' 'parti di un
 * tutto' (poche voci), a lista le code lunghe di paesi e settori, dove un
 * elenco ordinato dice piu' di quaranta spicchi.
 */
export default function CompositionExposure({
  composition
}: {
  composition: PortfolioComposition;
}) {
  const [assetClass, setAssetClass] = useState(ALL);
  const selected =
    composition.by_asset_class.find((item) => item.asset_class === assetClass) ?? null;
  // Le distribuzioni da disegnare: quelle della classe scelta, o quelle di tutto.
  // Il portafoglio intero non e' "una classe in piu'": le sue percentuali sono
  // gia' su base 100, e passano di qui senza essere ricalcolate.
  const countries = selected ? selected.countries : composition.countries;
  const sectors = selected ? selected.sectors : composition.sectors;
  const regions = selected ? selected.regions : composition.regions;
  // Con una classe sola non c'e' niente da scegliere, e il selettore sarebbe rumore.
  const selectable = composition.by_asset_class.length > 1;
  // Con uno strumento a leva le classi sommano oltre il 100%.
  const financing = composition.financing_pct ?? 0;

  return (
    <>
      <div className="snapshot-exposure-grid">
        {/* Qui il numero conta i *fondi* che dichiarano quella classe, non i titoli:
            ogni fondo dice quanta parte di se' e' azionario e quanta liquidita'. */}
        {financing > 0 ? (
          <LeverageBars
            title="Classe di attivo"
            items={composition.asset_classes.map((item) => ({
              label: item.label,
              weight: item.weight_pct
            }))}
            financing={financing}
            colorByLabel={ASSET_CLASS_COLORS}
          />
        ) : (
          <DonutChart
            title="Classe di attivo"
            items={toExposureItems(composition.asset_classes)}
            coveragePct={composition.asset_class_coverage_pct}
            colorByLabel={ASSET_CLASS_COLORS}
            unit={FUNDS_UNIT}
          />
        )}
        <DonutChart
          title="Valuta del sottostante"
          items={toExposureItems(composition.currencies)}
          coveragePct={composition.holdings_coverage_pct}
        />
      </div>

      {/* Il selettore sta qui e non sopra le ciambelle: quelle mostrano il
          portafoglio intero, e sovrastarle prometterebbe di filtrare anche loro. */}
      {selectable ? (
        <div className="exposure-class-filter">
          <SegmentedControl
            ariaLabel="Classe di attivo delle distribuzioni"
            value={assetClass}
            onChange={setAssetClass}
            options={[
              { value: ALL, label: "Tutte le classi" },
              ...composition.by_asset_class.map((item) => ({
                value: item.asset_class,
                label: item.label
              }))
            ]}
          />
          {selected ? (
            <p className="muted-paragraph">
              {selected.label} è {formatWeight(selected.weight_pct)} del portafoglio, e
              le percentuali qui sotto sono riportate a 100 su quella quota.
            </p>
          ) : null}
        </div>
      ) : null}

      <div className="snapshot-exposure-grid">
        <ExposureList title="Distribuzione geografica" items={toExposureItems(countries)} />
        {regions.length ? (
          <ExposureList
            title="Distribuzione per macroregione"
            items={toExposureItems(regions)}
          />
        ) : null}
        <ExposureList title="Distribuzione per settore" items={toExposureItems(sectors)} />
      </div>

      {selected && selected.coverage_pct < 99.5 ? (
        <Caveat kind="limit" label="Ripartizione parziale">
          Solo il {formatWeight(selected.coverage_pct)} di questa classe ha una
          ripartizione pubblicata: il resto viene da fondi che non dichiarano dove
          investono la parte {selected.label.toLowerCase()}. Manca il dato, non
          l'esposizione, e le percentuali qui sopra sono calcolate sulla sola parte
          coperta.
        </Caveat>
      ) : null}

      <OverlapPanel
        overlaps={composition.overlaps}
        concentration={composition.concentration}
        coveragePct={composition.holdings_coverage_pct}
      />
      {composition.unidentified_weight_pct > 0 ? (
        <Caveat kind="limit" label="Non è una società">
          {formatWeight(composition.unidentified_weight_pct)} del sottostante è liquidità,
          crediti e collaterale — righe senza ISIN né ticker. Non contano come società: non
          entrano nell'elenco, nella sovrapposizione fra fondi né nella concentrazione.
          Il peso però esiste, e lo trovi nella classe di attivo.
        </Caveat>
      ) : null}
    </>
  );
}
