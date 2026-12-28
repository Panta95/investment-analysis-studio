import { Link } from "react-router-dom";

import Icon from "../../components/ui/Icon";
import { PageHead } from "../../components/ui/Layout";
import { MoreMenu, SplitButton, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import ViewTabs from "../../components/ui/ViewTabs";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatCurrency } from "../../lib/format";
import type { ModelUsage, PortfolioDetail } from "../../types/portfolio";
import { constructionLabel, kindLabel, REBALANCING_SHORT } from "./model";
import type { RefreshKind } from "./useModelDraft";

export type ModelTab = "allocation" | "composition" | "settings";

export const MODEL_TABS: { value: ModelTab; label: string }[] = [
  { value: "allocation", label: "Allocazione" },
  { value: "composition", label: "Composizione" },
  { value: "settings", label: "Impostazioni" },
];

/** Dove è usato, in una frase: "2 analisi · Laboratorio CMA · benchmark di Core". */
function usageSentence(usage: ModelUsage | null): string | null {
  if (!usage) return null;
  const parts = [
    usage.analyses.length ? `${usage.analyses.length} ${usage.analyses.length === 1 ? "analisi" : "analisi"}` : null,
    usage.projects.length ? "Laboratorio CMA" : null,
    usage.benchmark_of.length ? `benchmark di ${usage.benchmark_of.map((item) => item.name).join(", ")}` : null,
    usage.target_of.length ? `obiettivo di ${usage.target_of.map((item) => item.name).join(", ")}` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : null;
}

/**
 * La testata del modello, come quella del portafoglio: tipo, costruzione,
 * ribilanciamento, cifra target e dove è usato; a destra Confronta in Analisi,
 * Simula nel Laboratorio, un solo "Aggiorna prezzi" con le varianti e il menu ⋯.
 * Sotto, le tre linguette.
 */
export default function ModelHead({ portfolio, usage, tab, onTab, complete, busy, refreshLabel, onRefresh, menu }: {
  portfolio: PortfolioDetail;
  usage: ModelUsage | null;
  tab: ModelTab;
  onTab: (tab: ModelTab) => void;
  complete: boolean;
  busy: boolean;
  refreshLabel: string | null;
  onRefresh: (kind: RefreshKind, force?: boolean) => void;
  menu: MenuItem[];
}) {
  const byShares = portfolio.construction_mode !== "categories" && portfolio.allocation_mode === "shares";
  const used = usageSentence(usage);
  const meta = <>
    <span>{constructionLabel(portfolio)}</span>
    <span>{byShares ? "a quote, senza ribilanciamento" : `ribilanciamento ${REBALANCING_SHORT[portfolio.rebalancing]} nelle analisi`}</span>
    {portfolio.target_amount != null && !byShares ? <span>cifra target <b className="figure">{formatCurrency(portfolio.target_amount)}</b></span> : null}
    <span>{used ? <>usato in: {used}</> : "non ancora usato"}</span>
  </>;
  const id = encodeURIComponent(portfolio.id);
  return <div className="page-band full-bleed portfolio-band">
    <PageHead
      back={{ to: "/models", label: "Modelli" }}
      title={portfolio.name}
      badges={<Pill plain>{kindLabel(portfolio)}</Pill>}
      help={<GuideHelp topic="modelli" />}
      meta={meta}
      actions={<>
        {complete
          ? <Link className="button button-quiet" to={`/analysis?portfolio=${id}`}><Icon name="chart" />Confronta in Analisi</Link>
          : <button type="button" className="button button-quiet" disabled title="Completa il modello per confrontarlo"><Icon name="chart" />Confronta in Analisi</button>}
        {complete
          ? <Link className="button" to={`/models/construction?model=${id}`}><Icon name="play" />Simula nel Laboratorio</Link>
          : <button type="button" className="button" disabled title="Completa il modello per simularlo"><Icon name="play" />Simula nel Laboratorio</button>}
        <SplitButton
          label={refreshLabel ?? "Aggiorna prezzi"}
          icon="refresh"
          disabled={busy}
          onClick={() => onRefresh("history")}
          menuLabel="Altri aggiornamenti"
          items={[
            { label: "Prezzi storici", hint: "serie per i grafici", icon: "chart", onSelect: () => onRefresh("history") },
            { label: "Prezzi attuali", hint: "quotazioni di oggi", icon: "refresh", onSelect: () => onRefresh("quotes") },
            { label: "Sottostanti dei fondi", hint: "composizione", icon: "folder", onSelect: () => onRefresh("holdings") },
            { label: "Forza i prezzi storici", hint: "anche se recenti", icon: "download", separated: true, onSelect: () => onRefresh("history", true) },
            { label: "Forza i sottostanti", hint: "anche se recenti", icon: "download", onSelect: () => onRefresh("holdings", true) },
          ]}
        />
        <MoreMenu label="Altre azioni sul modello" items={menu} />
      </>}
    />
    {portfolio.description ? <p className="muted-paragraph entity-description">{portfolio.description}</p> : null}
    <ViewTabs label="Viste del modello" tabs={MODEL_TABS} active={tab} onChoose={onTab} />
  </div>;
}
