import { Link } from "react-router-dom";

import EditDetailsButton, { type NameAndDescription } from "../../components/EditDetailsButton";
import { SplitButton } from "../../components/ui/Menu";
import { PageHead } from "../../components/ui/Layout";
import { Pill, PricesPill } from "../../components/ui/Pill";
import ViewTabs from "../../components/ui/ViewTabs";
import { GuideHelp } from "../../guide/GuideHelp";
import type { GuideTopicId } from "../../guide/catalog";
import { formatCurrency, formatDate } from "../../lib/format";
import type { PortfolioDetail } from "../../types/portfolio";
import type { PortfolioPerformance } from "../../types/wealth";
import { TABS, type Tab } from "./model";

const GUIDE_TOPIC: Record<Tab, GuideTopicId> = {
  positions: "patrimonio",
  performance: "regressioni",
  allocation: "patrimonio",
  actions: "pianificazione",
  transactions: "operazioni-manuali"
};

/**
 * La testata comune a tutte le schede del portafoglio: ritorno all'elenco, nome
 * con il modello che insegue, conto e liquidità, numeri del registro; a destra
 * prezzi, Fiscalità, modifica e un solo "Aggiorna prezzi" con le sue varianti.
 * Sotto, le linguette delle schede.
 */
export default function PortfolioHead({ portfolio, performance, modelLabel, startDate, tab, onTab, couponCount,
  busy, refreshLabel, onRefresh, onSaveDetails, saving }: {
  portfolio: PortfolioDetail;
  performance: PortfolioPerformance;
  modelLabel: string | null;
  startDate: string | null;
  tab: Tab;
  onTab: (tab: Tab) => void;
  couponCount: number;
  busy: boolean;
  refreshLabel: string | null;
  onRefresh: (target: "quotes" | "history" | "holdings", force?: boolean) => void;
  onSaveDetails: (details: NameAndDescription) => Promise<void>;
  saving: boolean;
}) {
  const positions = performance.positions.length;
  const meta = <>
    {performance.account_id ? <span>
      Liquidità su <Link to={`/accounts/${performance.account_id}`}>{performance.account_name}</Link>{" "}
      <b className="figure">{formatCurrency(performance.account_balance)}</b>
      {performance.cash_value != null && Math.abs(performance.cash_value - (performance.account_balance ?? 0)) > 0.005
        ? <span className="muted"> · con le sezioni in valuta <b className="figure">{formatCurrency(performance.cash_value)}</b></span> : null}
      {performance.cash_shared ? <span className="muted"> · conto condiviso con altri portafogli</span> : null}
    </span> : <span>Nessun conto collegato</span>}
    <span>{positions} {positions === 1 ? "strumento" : "strumenti"} · {performance.transaction_count} {performance.transaction_count === 1 ? "operazione" : "operazioni"}</span>
    {startDate ? <span>dal {formatDate(startDate)}</span> : null}
  </>;
  const actions = <>
    <PricesPill asOf={performance.prices_as_of} />
    <Link className="button button-quiet" aria-label="Fiscalità di questo portafoglio" to={`/tax?portfolio=${portfolio.id}`}>Fiscalità</Link>
    <EditDetailsButton key={portfolio.id} icon name={portfolio.name} description={portfolio.description} subject="portafoglio"
      disabled={busy || saving} onSave={onSaveDetails} />
    <SplitButton
      label={refreshLabel ?? "Aggiorna prezzi"}
      icon="refresh"
      disabled={busy}
      onClick={() => onRefresh("quotes")}
      menuLabel="Altri aggiornamenti"
      items={[
        { label: "Prezzi attuali", hint: "quotazioni di oggi", icon: "refresh", onSelect: () => onRefresh("quotes") },
        { label: "Prezzi storici", hint: "serie per l'andamento", icon: "chart", onSelect: () => onRefresh("history") },
        { label: "Sottostanti dei fondi", hint: "composizione", icon: "folder", onSelect: () => onRefresh("holdings") },
        { label: "Forza i prezzi storici", hint: "anche se recenti", icon: "download", separated: true, onSelect: () => onRefresh("history", true) },
        { label: "Forza i sottostanti", hint: "anche se recenti", icon: "download", onSelect: () => onRefresh("holdings", true) }
      ]}
    />
  </>;
  return <div className="page-band full-bleed portfolio-band">
    <PageHead
      back={{ to: "/portfolios", label: "Portafogli" }}
      title={portfolio.name}
      badges={modelLabel ? <Pill plain>{modelLabel}</Pill> : null}
      help={<GuideHelp topic={GUIDE_TOPIC[tab]} />}
      meta={meta}
      actions={actions}
    />
    {portfolio.description ? <p className="muted-paragraph entity-description">{portfolio.description}</p> : null}
    <ViewTabs label="Viste del portafoglio" tabs={TABS} active={tab} onChoose={onTab}
      after={(value) => value === "transactions" && couponCount ? <span className="tab-badge">{couponCount}</span> : null} />
  </div>;
}
