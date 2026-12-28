import Icon from "../../components/ui/Icon";
import { PageHead } from "../../components/ui/Layout";
import { MoreMenu, TitleMenu, type MenuItem } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import ViewTabs from "../../components/ui/ViewTabs";
import { GuideHelp } from "../../guide/GuideHelp";
import { formatDate } from "../../lib/format";
import {
  PERSPECTIVE_PILL,
  calculatedAt,
  VIEWS,
  isComplete,
  measureText,
  modelText,
  periodWord,
  questionParts,
  sourceName,
  type View
} from "./model";
import type { FactorAnalysis } from "./useFactorAnalysis";

/**
 * La testata dell'Analisi fattoriale: la configurazione salvata come titolo
 * (con le altre e "Nuova analisi" nel suo menu), la riga dei parametri, lo stato
 * del calcolo, Modifica, Calcola e il menu ⋯; sotto la domanda in chiaro e le
 * quattro linguette.
 */
export default function FactorHead({ fa, view, onView, onEdit, menu, back }: {
  fa: FactorAnalysis;
  view: View;
  onView: (view: View) => void;
  onEdit: () => void;
  menu: MenuItem[];
  back?: { to: string; label: string };
}) {
  const { request, saved, configs, run, stale, busy, portfolio } = fa;
  const title = saved?.name ?? "Nuova analisi";
  const portfolioName = (id: string) => fa.portfolios.find((item) => item.id === id)?.name ?? "portafoglio";
  const titleItems: MenuItem[] = [
    ...configs.map((config) => ({
      label: config.id === saved?.id ? <b>{config.name}</b> : config.name,
      hint: `${portfolioName(config.configuration.portfolio_id)} · ${modelText(config.configuration)}${config.id === saved?.id ? " · aperta" : ""}`,
      onSelect: () => void fa.openConfig(config),
    })),
    { label: "Nuova analisi", icon: "plus" as const, hint: "parte da una configurazione vuota", separated: true,
      onSelect: () => { void fa.newAnalysis().then((done) => { if (done) onEdit(); }); } },
  ];
  const names = request.factors.filter((f) => f.id).map((f) => sourceName(f, fa.cards, fa.series));
  const question = questionParts(request, portfolio, names);
  const monetary = request.risk_free_series_id ? fa.series.find((item) => item.id === request.risk_free_series_id)?.metadata.name : null;
  const fit = run && !stale ? run.result.fit : null;
  const period = fit ? `${formatDate(fit.start_date)} – ${formatDate(fit.end_date)}`
    : request.start || request.end ? `${request.start ? formatDate(request.start) : "dall'inizio"} – ${request.end ? formatDate(request.end) : "l'ultimo dato"}`
      : "tutta la storia disponibile";
  const at = run ? run.result.generated_at : null;
  const savedText = saved ? (fa.dirty ? "modificata, non salvata" : null) : request.portfolio_id ? "non salvata" : null;

  return <div className="page-band full-bleed fa-band">
    <PageHead
      back={back}
      eyebrow={saved ? "Configurazione salvata" : "Analisi fattoriale"}
      title={<TitleMenu label={title} menuLabel={`${title}: altre configurazioni`} items={titleItems} />}
      help={<GuideHelp topic="analisi-fattoriale" />}
      meta={<>
        {portfolio ? <span>{portfolio.name} <Pill tone="neutral" plain>{PERSPECTIVE_PILL[request.perspective]}</Pill></span> : <span>nessun portafoglio scelto</span>}
        <span>{modelText(request)}</span>
        <span>{measureText(request, monetary)}</span>
        <span>{period}</span>
        {savedText ? <span className="warn-text">{savedText}</span> : null}
      </>}
      actions={<>
        {busy === "calculate" ? <Pill tone="neutral">calcolo in corso…</Pill>
          : run ? stale ? <Pill tone="estimate">da ricalcolare</Pill>
            : <Pill tone="measured">calcolata il {calculatedAt(at!)}</Pill> : null}
        <button type="button" className="button" onClick={onEdit}><Icon name="edit" size={13} />Modifica</button>
        <button type="button" className="button button-primary" disabled={!isComplete(request) || busy === "calculate" || busy === "loading"}
          onClick={() => void fa.calculate()}><Icon name="play" size={12} />Calcola</button>
        <MoreMenu label="Altre azioni sull'analisi fattoriale" items={menu} />
      </>}
    />
    {portfolio ? <p className="fa-question"><span className="muted">La domanda:</span> come {question.verb} <b>{question.subject}</b> rispetto
      a <b>{question.against}</b>?{fit ? ` Rendimenti di ${fit.observations} ${periodWord(request.frequency, fit.observations)}${request.model === "french" || monetary ? ", oltre il tasso monetario" : ""}.` : ""}</p> : null}
    <ViewTabs compact label="Risultati dell'analisi fattoriale" tabs={VIEWS} active={view} onChoose={onView}
      after={(value) => value === "reliability" && run?.result.diagnostics.influential_count
        ? <span className="count-badge" title="Periodi che pesano molto sulla stima">{run.result.diagnostics.influential_count}</span> : null} />
  </div>;
}
