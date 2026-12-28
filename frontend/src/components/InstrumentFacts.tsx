import type { InstrumentCardDetail } from "../types/instrument";
import { formatDate, formatNumber, formatPercent } from "../lib/format";
import { categoryLabel } from "../lib/organization";
import {
  couponFrequencyLabel,
  bondIssuerTypeLabel,
  certificateMarketLabel,
  instrumentTypeLabel,
  quotationModeLabel,
  totalReturnLabel,
} from "../lib/labels";

type Fact = [label: string, value: unknown, note?: string | null];
interface FactGroup { title: string; rows: Fact[] }

const SOURCES: Record<string, string> = {
  morningstar: "Morningstar",
  yahoo: "Yahoo Finance",
  borsaitaliana: "Borsa Italiana",
  borsa_italiana: "Borsa Italiana",
  mef: "MEF",
  manual: "scritta a mano",
};

export function sourceLabel(source: string | null | undefined): string | null {
  if (!source) return null;
  return source.split(/[+,]/).map((part) => SOURCES[part.trim().toLowerCase()] ?? part.trim()).join(" e ");
}

const number = (value: number | null | undefined, decimals = 2) => value == null ? null : formatNumber(value, decimals);

/**
 * L'anagrafica di una scheda in tre gruppi: chi è, dove e come quota, che
 * caratteristiche ha. Le righe dipendono dal tipo di strumento.
 */
function factGroups(card: InstrumentCardDetail): FactGroup[] {
  const type = card.instrument_type;
  const fund = type === "etf" || type === "fund";
  const category = card.default_category ? categoryLabel(card.default_category) : null;
  const identity: Fact[] = [
    ["Nome", card.name],
    ...(type !== "index" ? [["ISIN", card.isin] as Fact] : []),
    ...(type !== "bond" ? [["Ticker", card.canonical_symbol || card.yahoo_symbol] as Fact] : []),
    ["Tipo", instrumentTypeLabel(type)],
    ...(type !== "index" ? [["Emittente", card.issuer] as Fact] : []),
    ...(type === "bond" ? [["Tipo di emittente", bondIssuerTypeLabel(card.issuer_type)] as Fact] : []),
    ...(fund ? [["Domicilio", card.domicile] as Fact] : []),
  ];
  const quotation: Fact[] = [
    ["Mercato", card.exchange],
    ["Valuta", card.currency],
    ...(type === "bond" ? [["Quotazione", quotationModeLabel(card.quotation_mode)] as Fact] : []),
    ...(type === "certificate" ? [["Mercato di quotazione", certificateMarketLabel(card.listing_market)] as Fact] : []),
    ["Ticker Yahoo", card.yahoo_symbol],
    ...(fund || type === "stock" ? [["ID Morningstar", card.morningstar_security_id] as Fact] : []),
    ["Fonte anagrafica", sourceLabel(card.provider_source)],
  ];
  let features: Fact[];
  if (type === "bond") {
    features = [
      ["Cedola", card.coupon_rate == null ? null : `${formatPercent(card.coupon_rate)} annua`],
      ["Frequenza", couponFrequencyLabel(card.coupon_frequency)],
      ["Emissione", card.issue_date ? formatDate(card.issue_date) : null, card.issue_price != null ? `a ${number(card.issue_price)}` : null],
      ["Scadenza", card.maturity_date ? formatDate(card.maturity_date) : null],
      ["Prezzo di rimborso", number(card.redemption_price ?? 100, 2)],
      ["Taglio minimo", number(card.min_lot, 0)],
      ["Convenzione del rateo", card.day_count_convention],
      ["Categoria predefinita", category],
    ];
  } else if (type === "certificate") {
    features = [
      ["Sottostante", card.underlying],
      ["Tipologia", card.certificate_type],
      ["Classe", card.certificate_class],
      ["Autocallable", card.autocallable == null ? null : card.autocallable ? "sì" : "no"],
      ["Barriera", card.capital_barrier_pct == null ? null : formatPercent(card.capital_barrier_pct)],
      ["Nominale", number(card.nominal_value)],
      ["Strike", number(card.strike)],
      ["Lotto minimo", number(card.min_lot, 0)],
      ["Scadenza", card.maturity_date ? formatDate(card.maturity_date) : null],
      ["Prezzo di rimborso", number(card.redemption_price)],
      ["Categoria predefinita", category],
    ];
  } else if (type === "index") {
    features = [
      ["Tipo di rendimento", totalReturnLabel(card.total_return)],
      ["Categoria predefinita", category],
    ];
  } else {
    features = [
      ["Classe di attivo", card.asset_class],
      ["Categoria predefinita", category],
      ...(fund ? [
        ["TER", card.expense_ratio == null ? null : `${formatPercent(card.expense_ratio * 100, 2)} annuo`] as Fact,
        ["Distribuzione", card.distribution_policy?.toLowerCase()] as Fact,
      ] : []),
      ["Settore", card.sector],
      ["Paese", card.country],
      ...(card.maturity_date ? [["Scadenza", formatDate(card.maturity_date)] as Fact,
        ["Prezzo di rimborso", number(card.redemption_price)] as Fact] : []),
    ];
  }
  const kind = type === "bond" ? "dell'obbligazione" : type === "certificate" ? "del certificato" : fund ? "del fondo"
    : type === "index" ? "dell'indice" : "dell'azione";
  return [
    { title: "Identità", rows: identity },
    { title: "Quotazione", rows: quotation },
    { title: `Caratteristiche ${kind}`, rows: features },
  ];
}

export default function InstrumentFacts({ card }: { card: InstrumentCardDetail }) {
  return <div className="fact-groups">
    {factGroups(card).map((group) => <div className="fact-group" key={group.title}>
      <span className="label">{group.title}</span>
      <dl className="facts">
        {group.rows.map(([label, value, note]) => <div key={label}>
          <dt>{label}</dt>
          <dd>{value == null || value === "" ? <span className="muted">n.d.</span> : String(value)}
            {note ? <small>{note}</small> : null}</dd>
        </div>)}
      </dl>
    </div>)}
  </div>;
}
