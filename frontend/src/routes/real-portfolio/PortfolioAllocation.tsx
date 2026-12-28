import { useState, type Dispatch, type SetStateAction } from "react";

import LeverageBars from "../../components/LeverageBars";
import SegmentedControl from "../../components/SegmentedControl";
import Donut from "../../components/ui/Donut";
import Bars from "../../components/ui/Bars";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import { ASSET_CLASS_COLORS } from "../../lib/assetAllocation";
import { formatCurrency, formatInteger, formatNumber, formatPercent, formatWeight } from "../../lib/format";
import type { PortfolioComposition } from "../../types/portfolio";
import { COMPANIES_STEP } from "./model";

const ALL = "all";

interface Props {
  composition: PortfolioComposition | null;
  /** La liquidità del conto per valuta: fuori dal sottostante, ma è esposizione valutaria. */
  cashCurrencies?: { currency: string; balance: number; value_eur?: number | null }[];
  companiesShown: number;
  setCompaniesShown: Dispatch<SetStateAction<number>>;
}

/** La liquidità del conto per valuta, sotto la valuta del sottostante: non è
 *  dentro i fondi, ma i dollari sulla sezione sono esposizione al dollaro. */
function CashByCurrency({ parts }: { parts: { currency: string; balance: number; value_eur?: number | null }[] }) {
  const held = parts.filter((part) => Math.abs(part.balance) >= 0.005);
  if (!held.some((part) => part.currency !== "EUR")) return null;
  const total = held.reduce((sum, part) => sum + (part.value_eur ?? 0), 0);
  return <p className="small muted cash-by-currency">
    Liquidità del conto, fuori dal sottostante:{" "}
    {held.map((part, index) => <span key={part.currency}>{index ? " · " : ""}
      <b className="figure">{formatCurrency(part.balance, part.currency)}</b>
      {part.currency !== "EUR" && part.value_eur != null ? ` ≈ ${formatCurrency(part.value_eur)}` : ""}
      {total > 0 && part.value_eur != null ? ` (${formatPercent(part.value_eur / total * 100, 1)})` : ""}
    </span>)}
  </p>;
}

/** La concentrazione in parole: l'HHI su 10.000 dei titoli sottostanti. */
function hhiLabel(hhi: number) {
  if (hhi < 100) return "molto diversificato";
  if (hhi < 1500) return "diversificato";
  if (hhi < 2500) return "moderatamente concentrato";
  return "concentrato";
}

/**
 * La composizione del portafoglio guardando dentro i fondi: copertura e
 * concentrazione in una fascia, poi classe di attivo, valuta, aree e settori,
 * e una sola tabella delle società con il numero di fondi che le contengono.
 */
export default function PortfolioAllocation({ composition, cashCurrencies = [], companiesShown, setCompaniesShown }: Props) {
  const [assetClass, setAssetClass] = useState(ALL);
  const [geo, setGeo] = useState<"countries" | "regions">("countries");
  if (!composition) return <p className="empty-state" role="status">Caricamento composizione…</p>;
  const selected = composition.by_asset_class.find((item) => item.asset_class === assetClass) ?? null;
  const countries = selected ? selected.countries : composition.countries;
  const sectors = selected ? selected.sectors : composition.sectors;
  const regions = selected ? selected.regions : composition.regions;
  const financing = composition.financing_pct ?? 0;
  const concentration = composition.concentration;
  const total = composition.total_market_value ?? 0;
  const overlaps = new Map(composition.overlaps.map((item) => [item.isin ?? item.name, item]));
  const companies = composition.companies.slice(0, companiesShown);
  const hidden = Math.max(composition.companies.length - companiesShown, 0);

  return <div className="portfolio-allocation">
    {composition.warnings.length ? <ul className="small warn-text allocation-warnings">{composition.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul> : null}
    <MeasureStrip items={[
      { label: "Sottostante coperto", value: formatPercent(composition.holdings_coverage_pct, 1), detail: "dei fondi, guardando dentro" },
      { label: "Titoli distinti", value: formatInteger(concentration.distinct_holdings), detail: <>prime 10 società: {formatPercent(concentration.top10_weight_pct, 1)}</> },
      { label: "Concentrazione HHI", value: formatNumber(concentration.hhi, 1), detail: hhiLabel(concentration.hhi) },
      { label: "Classe di attivo nota", value: formatPercent(composition.asset_class_coverage_pct, 1), detail: "del portafoglio" }
    ]} />

    <div className="grid-2">
      <Card title="Classe di attivo">
        {financing > 0
          ? <LeverageBars title="" items={composition.asset_classes.map((item) => ({ label: item.label, weight: item.weight_pct }))}
            financing={financing} colorByLabel={ASSET_CLASS_COLORS} />
          // Un modello a percentuali non ha controvalore: la ciambella mostra le quote.
          : <Donut label="Classe di attivo" amounts={total > 0} parts={composition.asset_classes.map((item) => ({
            key: item.label, label: item.label, value: total > 0 ? item.weight_pct * total / 100 : item.weight_pct,
            color: ASSET_CLASS_COLORS[item.label] ?? "var(--measured)"
          }))} />}
      </Card>
      <Card title="Valuta del sottostante" aside={<span className="small muted">dei titoli dentro i fondi</span>}>
        <Bars items={composition.currencies} empty="Nessuna valuta nota." />
        <CashByCurrency parts={cashCurrencies} />
      </Card>
    </div>

    {composition.by_asset_class.length > 1 ? <div className="allocation-filter">
      <span className="small muted">Aree e settori di</span>
      <SegmentedControl small ariaLabel="Classe di attivo delle distribuzioni" value={assetClass} onChange={setAssetClass}
        options={[{ value: ALL, label: "Tutte le classi" }, ...composition.by_asset_class.map((item) => ({ value: item.asset_class, label: item.label }))]} />
      {selected ? <span className="small muted">{selected.label} è {formatWeight(selected.weight_pct)} del portafoglio: le percentuali sono riportate a 100 su quella quota
        {selected.coverage_pct < 99.5 ? `, e ne è ripartito solo il ${formatWeight(selected.coverage_pct)}` : ""}.</span> : null}
    </div> : null}

    <div className="grid-2">
      <Card title="Aree geografiche" aside={<>
        <span className="small muted">{(geo === "regions" ? regions : countries).length} {geo === "regions" ? "macroregioni" : "paesi"}</span>
        {regions.length ? <SegmentedControl small ariaLabel="Dettaglio geografico" value={geo} onChange={(value) => setGeo(value as "countries" | "regions")}
          options={[{ value: "countries", label: "Paesi" }, { value: "regions", label: "Macroregioni" }]} /> : null}
      </>}>
        <Bars key={`${assetClass}-${geo}`} items={geo === "regions" && regions.length ? regions : countries} empty="Nessuna ripartizione geografica pubblicata." />
      </Card>
      <Card title="Settori" aside={<span className="small muted">{sectors.length} settori</span>}>
        <Bars key={assetClass} items={sectors} empty="Nessuna ripartizione per settore pubblicata." />
      </Card>
    </div>

    <Card title="Società" aside={<span className="small muted">{formatInteger(composition.companies.length)} società · la colonna Fondi dice in quanti fondi compare</span>}>
      {composition.companies.length ? <div className="table-wrap"><table className="data-table companies-table">
        <thead><tr><th className="num">#</th><th>Società</th><th>Settore</th><th>Paese</th><th className="num">Fondi</th><th className="num">Peso</th></tr></thead>
        <tbody>{companies.map((company, index) => {
          const overlap = company.instrument_count > 1 ? overlaps.get(company.isin ?? company.name) ?? overlaps.get(company.name) : undefined;
          return <tr key={`${company.name}-${index}`}>
            <td className="num muted">{index + 1}</td>
            <td>{company.name}</td>
            <td>{company.sector || "n.d."}</td>
            <td>{company.country || "n.d."}</td>
            <td className="num" title={overlap ? overlap.contributions.map((item) => `${item.card_name ?? item.card_id}: ${formatPercent(item.weight_pct, 2)}`).join("\n") : undefined}>
              {company.instrument_count > 1 ? <span className="pill pill-neutral pill-plain">{company.instrument_count} fondi</span> : <span className="muted">1</span>}
            </td>
            <td className="num">{formatPercent(company.weight_pct, 2)}</td>
          </tr>;
        })}</tbody>
      </table></div> : <p className="empty-state">Nessuna società: i fondi non pubblicano i titoli che contengono.</p>}
      {hidden || companiesShown > COMPANIES_STEP ? <div className="action-row">
        {hidden ? <button type="button" className="button button-quiet" onClick={() => setCompaniesShown((current) => current + COMPANIES_STEP)}>Mostra altre {Math.min(hidden, COMPANIES_STEP)} società</button> : null}
        {companiesShown > COMPANIES_STEP ? <button type="button" className="link-action" onClick={() => setCompaniesShown(COMPANIES_STEP)}>Mostra solo le prime {COMPANIES_STEP}</button> : null}
      </div> : null}
      {composition.unidentified_weight_pct > 0 ? <p className="small muted">
        {formatWeight(composition.unidentified_weight_pct)} del sottostante è liquidità, crediti e collaterale: righe senza ISIN né ticker,
        che non contano come società (né qui, né nei fondi in comune, né nella concentrazione). Il peso c'è, nella classe di attivo.
      </p> : null}
    </Card>
  </div>;
}
