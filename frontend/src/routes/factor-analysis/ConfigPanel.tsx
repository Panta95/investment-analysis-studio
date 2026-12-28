import { useEffect, useState } from "react";

import { checkFactorHistory } from "../../api/factors";
import SegmentedControl from "../../components/SegmentedControl";
import Icon from "../../components/ui/Icon";
import { Card } from "../../components/ui/Layout";
import SidePanel from "../../components/ui/SidePanel";
import Switch from "../../components/ui/Switch";
import { errorMessage, formatDate, plural } from "../../lib/format";
import type { AnalysisFactor, FactorAnalysisRequest, FactorHistoryCheck } from "../../types/factorAnalysis";
import {
  ROLES,
  WINDOW_PRESETS,
  blank,
  factorCount,
  isComplete,
  listJoin,
  minimumFor,
  monthYear,
  periodWord,
  withModel
} from "./model";
import type { FactorAnalysis } from "./useFactorAnalysis";

const QUESTIONS: Record<FactorAnalysisRequest["perspective"], string> = {
  actual_history: "Come si è mosso il portafoglio con le operazioni che hai fatto davvero? Rendimenti ponderati per il tempo, versamenti esclusi.",
  current_composition: "Come si sarebbe comportato nel passato il portafoglio fatto come oggi? Simulazione con i pesi di oggi.",
  model: "Come si sarebbe comportato il modello nel passato? Simulazione con i suoi pesi.",
};

type Check = { state: "idle" } | { state: "loading" } | { state: "error"; message: string } | { state: "ok"; value: FactorHistoryCheck };

/** Con più fattori il minimo sale: la finestra mobile si allarga di conseguenza. */
function fitWindow(request: FactorAnalysisRequest): FactorAnalysisRequest {
  const minimum = minimumFor(request.frequency, factorCount(request));
  if (request.rolling_window >= minimum) return request;
  const preset = WINDOW_PRESETS[request.frequency].find((value) => value >= minimum) ?? minimum;
  return { ...request, rolling_window: preset };
}

function HistoryVerdict({ check, draft, name }: { check: Check; draft: FactorAnalysisRequest; name: string }) {
  const count = factorCount(draft);
  const words = periodWord(draft.frequency);
  if (check.state === "idle") return <div className="verdict neutral"><Icon name="help" /><span>
    Scegli il portafoglio e {draft.model === "benchmark" ? "il fattore" : draft.model === "french" ? "la valuta" : "almeno due fattori"} per vedere quanta storia c'è.</span></div>;
  if (check.state === "loading") return <div className="verdict neutral" aria-busy="true"><Icon name="refresh" /><span>Controllo la storia disponibile…</span></div>;
  if (check.state === "error") return <div className="verdict warn" role="alert"><Icon name="warn" /><span>{check.message}</span></div>;
  const value = check.value;
  const excluded = value.excluded.length
    ? ` ${listJoin(value.excluded.map((item) => item.name))} ${value.excluded.length === 1 ? "resta" : "restano"} fuori dalla simulazione: obbligazioni dirette e certificati non hanno una serie adatta.`
    : "";
  if (value.observations >= value.minimum) return <div className="verdict ok"><Icon name="ok" /><span>
    {plural(value.observations, periodWord(draft.frequency, 1), words)} comuni, dal {formatDate(value.start_date)} al {formatDate(value.end_date)}: con {plural(count, "fattore", "fattori")} ne servono almeno {value.minimum}.{excluded}</span></div>;
  const monetary = value.sources.find((item) => item.role === "monetary");
  const others = value.sources.filter((item) => item.role !== "monetary").map((item) => item.start_date ?? "").sort();
  const monetaryLimits = monetary?.start_date && others.length && monetary.start_date > others[others.length - 1];
  const hints = [
    draft.perspective === "actual_history" ? "la composizione di oggi" : null,
    draft.frequency === "monthly" && draft.model !== "french" ? "i rendimenti settimanali" : null,
    monetaryLimits ? "nessun riferimento monetario" : null,
    count > 1 && draft.model !== "french" ? "meno fattori" : null,
  ].filter(Boolean) as string[];
  const what = draft.perspective === "actual_history" ? `Lo storico effettivo di ${name}` : "Il campione comune";
  return <div className="verdict warn"><Icon name="warn" /><span>
    {what} ha {plural(value.observations, periodWord(draft.frequency, 1), words)}: con {plural(count, "fattore", "fattori")} ne servono almeno {value.minimum}.
    {hints.length ? ` Prova ${listJoin(hints)}.` : ""}{excluded}</span></div>;
}

/**
 * La configurazione nel pannello laterale: portafoglio e prospettiva con il
 * controllo della storia, i fattori, periodo e misura. Si lavora su una copia:
 * Calcola (o Applica) la porta nella pagina, Annulla la lascia.
 */
export default function ConfigPanel({ fa, onClose }: { fa: FactorAnalysis; onClose: () => void }) {
  const [draft, setDraft] = useState<FactorAnalysisRequest>(fa.request);
  const [check, setCheck] = useState<Check>({ state: "idle" });
  const selected = fa.portfolios.find((item) => item.id === draft.portfolio_id);
  const real = selected?.kind === "real";
  const count = factorCount(draft);
  const minimum = minimumFor(draft.frequency, count);
  const update = (patch: Partial<FactorAnalysisRequest>) => setDraft((current) => fitWindow({ ...current, ...patch }));
  const setFactor = (index: number, patch: Partial<AnalysisFactor>) =>
    update({ factors: draft.factors.map((item, i) => i === index ? { ...item, ...patch } : item) });
  const complete = isComplete(draft);
  const key = JSON.stringify(draft);

  useEffect(() => {
    if (!complete) { setCheck({ state: "idle" }); return; }
    const controller = new AbortController();
    setCheck({ state: "loading" });
    const timer = window.setTimeout(() => {
      checkFactorHistory({ ...draft, factors: draft.factors.filter((f) => f.id) }, controller.signal)
        .then((value) => { if (!controller.signal.aborted) setCheck({ state: "ok", value }); })
        .catch((cause) => { if (!controller.signal.aborted) setCheck({ state: "error", message: errorMessage(cause) }); });
    }, 400);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [key, complete]);

  const catalog = fa.series.filter((item) => item.current_revision && item.metadata.currency === draft.currency
    && ["total_return_index", "etf_proxy", "long_short", "excess_return", "macro_change"].includes(item.metadata.kind));
  const monetary = fa.series.filter((item) => item.current_revision && item.metadata.currency === draft.currency
    && ["risk_free_index", "risk_free_return"].includes(item.metadata.kind));
  const value = check.state === "ok" ? check.value : null;
  const monetarySource = value?.sources.find((item) => item.role === "monetary");
  const otherStarts = value?.sources.filter((item) => item.role !== "monetary").map((item) => item.start_date ?? "").sort() ?? [];
  const monetaryLimits = monetarySource?.start_date && otherStarts.length && monetarySource.start_date > otherStarts[otherStarts.length - 1];
  const windows = [...new Set([...WINDOW_PRESETS[draft.frequency].filter((item) => item >= minimum), draft.rolling_window])].sort((a, b) => a - b);
  const requiredFactors = draft.model === "benchmark" ? 1 : 2;

  return <SidePanel title="Configura l'analisi" onClose={onClose} wide focusField
    footer={<div className="panel-form-actions">
      <button type="button" className="button button-primary" disabled={!complete || fa.busy === "calculate"}
        onClick={() => { void fa.calculate(draft); onClose(); }}><Icon name="play" size={12} />Calcola</button>
      <button type="button" className="button" onClick={() => { fa.setRequest(draft); onClose(); }}>Applica senza calcolare</button>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
    </div>}>
    <form className="panel-form fa-config" aria-label="Configurazione dell'analisi" onSubmit={(event) => { event.preventDefault(); if (complete) { void fa.calculate(draft); onClose(); } }}>
      <Card>
        <label className="field-stack compact-field">
          <span>Portafoglio da analizzare</span>
          <select aria-label="Portafoglio da analizzare" value={draft.portfolio_id} onChange={(event) => {
            const next = fa.portfolios.find((item) => item.id === event.target.value);
            update({ portfolio_id: event.target.value, perspective: next && next.kind !== "real" ? "model" : draft.perspective === "model" ? "actual_history" : draft.perspective });
          }}>
            <option value="">Scegli un portafoglio</option>
            {fa.portfolios.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.kind === "real" ? "reale" : "modello"}</option>)}
          </select>
        </label>
        <div className="field-stack compact-field">
          <span>Che cosa analizzare</span>
          {real || !selected ? <SegmentedControl ariaLabel="Che cosa analizzare" value={draft.perspective}
            onChange={(perspective) => update({ perspective: perspective as FactorAnalysisRequest["perspective"] })}
            options={[{ value: "actual_history", label: "Lo storico effettivo" }, { value: "current_composition", label: "La composizione di oggi" }]} />
            : <span className="fa-fixed">La simulazione del modello</span>}
          <small className="field-note">{QUESTIONS[draft.perspective]}</small>
        </div>
        <HistoryVerdict check={check} draft={draft} name={selected?.name ?? "il portafoglio"} />
      </Card>

      <Card title="Fattori" aside={<SegmentedControl small ariaLabel="Tipo di modello" value={draft.model}
        onChange={(model) => setDraft((current) => fitWindow(withModel(current, model as FactorAnalysisRequest["model"])))}
        options={[{ value: "benchmark", label: "Un benchmark" }, { value: "multi_asset", label: "Multi-asset" }, { value: "french", label: "Azioni · French" }]} />}>
        {draft.model === "french" ? <>
          <p className="small">Mercato, size, value, redditività e investimento dei mercati sviluppati{draft.include_momentum ? ", più il momentum" : ""}: il portafoglio si misura in dollari, oltre il tasso privo di rischio USA della stessa fonte.</p>
          <Switch checked={draft.include_momentum} onChange={(include_momentum) => update({ include_momentum, rolling_window: include_momentum ? 84 : 60 })}>Includi momentum (WML)</Switch>
          <p className="note">French non descrive obbligazioni, mercati emergenti o il cambio in euro: per un portafoglio misto usa un modello multi-asset.</p>
        </> : <>
          <div className="table-wrap"><table className="data-table fa-factor-table">
            <thead><tr><th>Ruolo</th><th>Fonte</th><th aria-label="Azioni" /></tr></thead>
            <tbody>{draft.factors.map((factor, index) => <tr key={index}>
              <td><select className="mini-select" aria-label={`Ruolo ${index + 1}`} value={factor.role}
                onChange={(event) => setFactor(index, { role: event.target.value as AnalysisFactor["role"] })}>
                {Object.entries(ROLES).map(([role, label]) => <option key={role} value={role}>{label}</option>)}
              </select></td>
              <td><select className="mini-select" aria-label={`Fonte fattore ${index + 1}`} value={factor.id ? `${factor.source}:${factor.id}` : ""}
                onChange={(event) => {
                  const at = event.target.value.indexOf(":");
                  const source = (at >= 0 ? event.target.value.slice(0, at) : "card") as AnalysisFactor["source"];
                  const id = at >= 0 ? event.target.value.slice(at + 1) : "";
                  setFactor(index, { source, id, revision_id: source === "series" ? fa.series.find((item) => item.id === id)?.current_revision?.id ?? null : null });
                }}>
                <option value="">{index < requiredFactors ? "Scegli una fonte" : "Facoltativo"}</option>
                <optgroup label="Strumenti e indici">{fa.factorCards.map((card) => <option key={card.id} value={`card:${card.id}`}>
                  {card.canonical_symbol ? `${card.canonical_symbol} · ${card.name}` : card.name}</option>)}</optgroup>
                <optgroup label={`Catalogo · ${draft.currency}`}>{catalog.map((item) => <option key={item.id} value={`series:${item.id}`}>{item.metadata.name}</option>)}</optgroup>
              </select>{index === 0 && draft.model === "multi_asset" ? <span className="sub">anche il modello semplice di confronto</span> : null}</td>
              <td className="num">{index >= requiredFactors ? <button type="button" className="icon-button" aria-label={`Togli fattore ${index + 1}`}
                onClick={() => update({ factors: draft.factors.filter((_, i) => i !== index) })}><Icon name="close" size={13} /></button> : null}</td>
            </tr>)}</tbody>
          </table></div>
          {draft.model === "multi_asset" && draft.factors.length < 6 ? <button type="button" className="add-line"
            onClick={() => update({ factors: [...draft.factors, blank("other")] })}><Icon name="plus" size={12} />Aggiungi un fattore <span className="muted">· fino a sei</span></button> : null}
          <p className="note">{draft.model === "benchmark"
            ? "Un solo fattore: quanto il portafoglio segue un indice o un ETF di riferimento."
            : "Scegli fattori con un significato diverso: tre ETF obbligazionari simili si rubano la spiegazione a vicenda. Un ETF societario contiene già tassi e credito."}</p>
        </>}
      </Card>

      <Card title="Periodo e misura">
        <div className="form-grid">
          <div className="field-stack compact-field"><span>Rendimenti</span>
            <SegmentedControl ariaLabel="Rendimenti" value={draft.frequency}
              onChange={(frequency) => update({ frequency: frequency as FactorAnalysisRequest["frequency"], rolling_window: frequency === "weekly" ? 104 : 60 })}
              options={[{ value: "monthly", label: "Mensili" }, { value: "weekly", label: "Settimanali", disabled: draft.model === "french" }]} /></div>
          <div className="field-stack compact-field"><span>Valuta</span>
            <SegmentedControl ariaLabel="Valuta di analisi" value={draft.currency}
              onChange={(currency) => update({ currency: currency as FactorAnalysisRequest["currency"], risk_free_series_id: null, risk_free_revision_id: null })}
              options={[{ value: "EUR", label: "EUR", disabled: draft.model === "french" }, { value: "USD", label: "USD" }]} />
            {draft.currency === "USD" ? <button type="button" className="link-action fa-fx" disabled={fa.busy === "fx"} onClick={() => void fa.refreshUsdFx()}>
              {fa.busy === "fx" ? "Aggiorno USD/EUR…" : "Aggiorna cambi USD/EUR"}</button> : null}</div>
          {draft.model !== "french" ? <label className="field-stack compact-field"><span>Riferimento monetario</span>
            <select aria-label="Riferimento monetario" value={draft.risk_free_series_id ?? ""}
              onChange={(event) => update({ risk_free_series_id: event.target.value || null, risk_free_revision_id: monetary.find((item) => item.id === event.target.value)?.current_revision?.id ?? null })}>
              <option value="">Nessuno · rendimenti totali</option>
              {monetary.map((item) => <option key={item.id} value={item.id}>{item.metadata.name}</option>)}
            </select>
            <small className="field-note">{monetaryLimits ? `Accorcia il campione: parte da ${monthYear(monetarySource!.start_date)}` : draft.risk_free_series_id ? "Rendimenti oltre il tasso monetario" : "Senza, l'intercetta comprende anche il rendimento della liquidità"}</small>
          </label> : <div className="field-stack compact-field"><span>Riferimento monetario</span><span className="fa-fixed">RF USA French</span></div>}
          <label className="field-stack compact-field"><span>Finestra mobile</span>
            <select aria-label="Finestra mobile" value={draft.rolling_window} onChange={(event) => update({ rolling_window: Number(event.target.value) })}>
              {windows.map((item) => <option key={item} value={item}>{plural(item, periodWord(draft.frequency, 1), periodWord(draft.frequency))}</option>)}
            </select>
            <small className="field-note">Almeno {minimum} con {plural(count || 1, "fattore", "fattori")}</small></label>
          <label className="field-stack compact-field"><span>Dal</span>
            <input aria-label="Dal" type="date" value={draft.start ?? ""} max={draft.end ?? undefined} onChange={(event) => update({ start: event.target.value || null })} />
            <small className="field-note">Vuoto: il più vecchio possibile</small></label>
          <label className="field-stack compact-field"><span>Al</span>
            <input aria-label="Al" type="date" value={draft.end ?? ""} min={draft.start ?? undefined} onChange={(event) => update({ end: event.target.value || null })} />
            <small className="field-note">Vuoto: l'ultimo dato</small></label>
          {draft.perspective !== "actual_history" ? <label className="field-stack compact-field"><span>Ribilanciamento simulato</span>
            <select aria-label="Ribilanciamento simulato" value={draft.rebalancing} onChange={(event) => update({ rebalancing: event.target.value as FactorAnalysisRequest["rebalancing"] })}>
              <option value="monthly">Mensile, alla prima data comune</option>
              <option value="none">Nessuno, pesi solo all'inizio</option>
            </select></label> : null}
        </div>
        <div className="recap fa-recap">
          <div><span>{draft.frequency === "monthly" ? "Mesi" : "Settimane"} disponibili</span><b className="figure">{value ? value.observations : "—"}</b></div>
          <div><span>Minimo con {plural(count || 1, "fattore", "fattori")}</span><b className="figure">{minimum}</b></div>
          <div><span>Stime della finestra mobile</span><b className="figure">{value ? value.rolling_estimates : "—"}</b></div>
        </div>
      </Card>
      {fa.error ? <div className="error-banner" role="alert">{fa.error}</div> : null}
      {fa.notice ? <p className="small muted" role="status">{fa.notice}</p> : null}
    </form>
  </SidePanel>;
}
