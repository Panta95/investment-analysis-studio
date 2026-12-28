import { Link } from "react-router-dom";

import Icon from "../../components/ui/Icon";
import { PageHead } from "../../components/ui/Layout";
import { MenuButton, MoreMenu, SplitButton, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import ViewTabs from "../../components/ui/ViewTabs";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { CardMarket, CardPosition, InstrumentCardDetail } from "../../types/instrument";
import type { PortfolioSummary } from "../../types/portfolio";
import { checkLabel, marketLabel, typeTag } from "../instruments/model";

export type InstrumentView = "overview" | "composition" | "prices" | "tax" | "details";

interface HeadActions {
  refreshPrices: (force?: boolean) => void;
  refreshHoldings: () => void;
  refreshMetadata: () => void;
  toggleArchive: () => void;
  remove: () => void;
  replace: () => void;
}

/**
 * La testata di una scheda, come quella del portafoglio: ritorno a Strumenti,
 * nome con il tipo, una riga di dati e a destra prezzo, analisi, un solo
 * "Aggiorna prezzi" con le varianti nel menu, "Registra operazione" con la
 * scelta del portafoglio e il menu ⋯. Sotto, le linguette.
 */
export default function InstrumentHead({ card, market, position, portfolios, isAdmin, busy, view, onView, actions }: {
  card: InstrumentCardDetail;
  market: CardMarket | null;
  position: CardPosition | null;
  portfolios: PortfolioSummary[];
  isAdmin: boolean;
  busy: boolean;
  view: InstrumentView;
  onView: (view: InstrumentView) => void;
  actions: HeadActions;
}) {
  const fund = card.instrument_type === "etf" || card.instrument_type === "fund";
  const bond = card.instrument_type === "bond";
  const index = card.instrument_type === "index";
  const meta = [
    card.canonical_symbol || card.yahoo_symbol,
    card.isin,
    marketLabel(card),
    card.currency,
    fund || card.instrument_type === "stock" ? card.issuer : null,
    fund && card.expense_ratio != null ? `TER ${formatPercent(card.expense_ratio * 100, 2)}` : null,
    fund ? card.distribution_policy?.toLowerCase() : null,
    bond && card.coupon_rate != null ? `cedola ${formatPercent(card.coupon_rate, 2)}` : null,
    bond && card.maturity_date ? `scadenza ${formatDate(card.maturity_date)}` : null,
  ].filter((value, position, all) => value && all.indexOf(value) === position);

  const suspect = market?.checks.find((check) => check.kind === "suspect_prices");
  const stale = market?.checks.find((check) => check.kind === "stale_price");
  const when = market?.price_date
    ? `${formatDate(market.price_date).slice(0, 5)}${market.is_live && market.quoted_at ? ` ${new Date(market.quoted_at).toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" })}` : ""}`
    : null;
  const held = new Map((position?.portfolios ?? []).filter((item) => item.open).map((item) => [item.portfolio_id, item.quantity]));

  const refreshItems: MenuItem[] = [
    { label: "Quotazione e prezzi storici", hint: "ultimo prezzo e sedute mancanti", icon: "refresh", onSelect: () => actions.refreshPrices() },
    ...(fund ? [{ label: "Composizione del fondo", hint: card.selected_snapshot?.as_of ? `l'ultima è del ${formatDate(card.selected_snapshot.as_of)}` : "da Morningstar", icon: "folder" as const, onSelect: actions.refreshHoldings }] : []),
    ...(isAdmin ? [{ label: "Anagrafica", hint: bond ? "cedola e scadenza dalla fonte" : "nome, TER e distribuzione", icon: "book" as const, onSelect: actions.refreshMetadata }] : []),
    { label: "Riscarica tutto lo storico", hint: "anche se è già all'ultima seduta", icon: "download", separated: true, onSelect: () => actions.refreshPrices(true) },
  ];
  const moreItems: MenuItem[] = [
    ...(card.isin && !bond ? [{ label: "Sostituisci nei miei utilizzi", hint: "con un altro listing dello stesso ISIN", icon: "swap" as const, onSelect: actions.replace }] : []),
    ...(isAdmin && card.isin && !bond ? [{ label: "Aggiungi un listing", hint: "stesso ISIN su un altro mercato", icon: "plus" as const, to: `/instruments/new?isin=${encodeURIComponent(card.isin)}&listingOf=${card.id}` }] : []),
    ...(isAdmin ? [
      { label: card.status === "archived" ? "Ripristina scheda" : "Archivia scheda", separated: true, hint: card.status === "archived" ? "torna nell'elenco" : "portafogli e modelli continuano a usarla", onSelect: actions.toggleArchive },
      { label: "Elimina scheda", danger: true, onSelect: actions.remove },
    ] : []),
  ];

  const tabs: { value: InstrumentView; label: string; badge?: number }[] = [
    { value: "overview", label: "Panoramica" },
    ...(fund ? [{ value: "composition" as const, label: "Composizione" }] : []),
    { value: "prices", label: "Prezzi", badge: suspect?.count },
    ...(!index ? [{ value: "tax" as const, label: "Fiscalità" }] : []),
    { value: "details", label: "Anagrafica" },
  ];

  return <div className="page-band full-bleed instrument-band">
    <PageHead
      back={{ to: "/instruments", label: "Strumenti" }}
      title={card.name}
      badges={<>
        <span className="type-tag title-tag">{typeTag(card)}</span>
        {card.status === "needs_review" ? <Pill tone="estimate">da verificare</Pill> : null}
        {card.status === "archived" ? <Pill tone="neutral">archiviata</Pill> : null}
      </>}
      help={<GuideHelp topic="strumenti" />}
      meta={<>{meta.map((value) => <span key={String(value)}>{value}</span>)}</>}
      actions={<>
        {when ? <Pill tone={stale || suspect ? "estimate" : "measured"} title={stale ? checkLabel(stale) : undefined}>Prezzo al {when}</Pill> : null}
        <Link className="button button-quiet" to={`/analysis?card=${encodeURIComponent(card.id)}`}><Icon name="chart" />Aggiungi ad analisi</Link>
        <SplitButton label="Aggiorna prezzi" icon="refresh" disabled={busy} onClick={() => actions.refreshPrices()}
          menuLabel="Altri aggiornamenti" items={refreshItems} />
        {!index ? <MenuButton primary icon="plus" label="Registra operazione" items={portfolios.length
          ? portfolios.map((portfolio) => ({
            label: portfolio.name,
            hint: held.has(portfolio.id) ? `${formatNumber(held.get(portfolio.id), bond ? 0 : 4).replace(/,0+$/, "")} ${bond ? "di nominale" : "quote"} in posizione` : "nessuna posizione",
            to: `/portfolios/real/${portfolio.id}?tab=transactions&card=${encodeURIComponent(card.id)}`
          }))
          : [{ label: "Crea un portafoglio reale per iniziare", to: "/portfolios" }]} /> : null}
        <MoreMenu label="Altre azioni sulla scheda" items={moreItems} />
      </>}
    />
    <ViewTabs label="Sezioni dello strumento" tabs={tabs} active={view} onChoose={onView}
      after={(value) => {
        const badge = tabs.find((tab) => tab.value === value)?.badge;
        return badge ? <span className="count-badge" aria-label={`${badge} da verificare`}>{badge}</span> : null;
      }} />
  </div>;
}
