import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { listInstrumentCards } from "../../api/instruments";
import { cancelRuntimeRun, runtimeCatalog, runtimeExportUrl, runtimeRun, runtimeRuns, startRuntimeRun } from "../../api/runtimeChecks";
import type { RuntimeCatalog, RuntimeKind, RuntimeRun, RuntimeSelection, RuntimeState, RuntimeStep, RuntimeSummary } from "../../api/runtimeChecks";
import { PriceValidationDetails } from "../../components/PriceValidationDetails";
import Icon from "../../components/ui/Icon";
import { formatDate, formatInteger } from "../../lib/format";
import { formatMoment } from "../automation/model";

const RUN_STATES: Record<RuntimeState, string> = {
  pending: "in attesa", running: "in corso", passed: "riuscita", failed: "fallita",
  not_applicable: "non applicabile", interrupted: "interrotta"
};
const SHORT_STEPS: Record<string, string> = {
  session: "Sessione", search: "Ricerca", listing: "Mercato", profile: "Metadati",
  history: "Storico", holdings: "Holdings", quote: "Quotazione"
};
const plural = (n: number, one: string, many: string) => `${formatInteger(n)} ${n === 1 ? one : many}`;

function SavedCardPicker({ kind, value, onChange }: { kind: RuntimeKind; value: string; onChange: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [cards, setCards] = useState<{ id: string; name: string }[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let disposed = false;
    const timer = window.setTimeout(async () => {
      try {
        const result = await listInstrumentCards({ query, limit: 100 });
        const eligible = result.results.filter((card) => kind === "yahoo" ? Boolean(card.yahoo_symbol)
          : kind === "morningstar" ? ["etf", "fund"].includes(card.instrument_type)
          : card.instrument_type === (kind === "borsa_bond" ? "bond" : "certificate"));
        if (!disposed) { setCards(eligible.map((card) => ({ id: card.id, name: card.name || card.isin || card.yahoo_symbol || card.id }))); setError(""); }
      } catch { if (!disposed) setError("Impossibile leggere le schede salvate."); }
    }, 250);
    return () => { disposed = true; window.clearTimeout(timer); };
  }, [kind, query]);
  return <div className="prov-card-picker">
    <input aria-label="Cerca nelle schede salvate" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Cerca nome o identificativo" />
    <select aria-label={`Scheda ${kind}`} value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">Scegli una scheda</option>
      {cards.map((card) => <option key={card.id} value={card.id}>{card.name}</option>)}
    </select>
    {error ? <small role="alert">{error}</small> : <small>Fino a 100 risultati: la ricerca restringe l’elenco.</small>}
  </div>;
}

/**
 * I test dei provider affiancati: a sinistra cosa provare, una riga per
 * provider; a destra l'ultima prova come catena di passi con esito e durata.
 */
export function ProviderTestsTab() {
  const [catalog, setCatalog] = useState<RuntimeCatalog | null>(null);
  const [selections, setSelections] = useState<Partial<Record<RuntimeKind, RuntimeSelection>>>({});
  const [runs, setRuns] = useState<RuntimeSummary[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [run, setRun] = useState<RuntimeRun | null>(null);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [busy, setBusy] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [revision, setRevision] = useState(0);
  const [preview, setPreview] = useState(false);

  useEffect(() => {
    let disposed = false;
    runtimeCatalog().then((value) => {
      if (!disposed) {
        setCatalog(value);
        setSelections(Object.fromEntries(value.targets.map((target) => [target.kind, { kind: target.kind, identifier: target.identifier }])));
      }
    }).catch((cause) => { if (!disposed) setError(cause instanceof Error ? cause.message : "Catalogo non disponibile."); });
    return () => { disposed = true; };
  }, []);

  useEffect(() => {
    let disposed = false;
    let loading = false;
    async function load() {
      if (document.hidden || loading) return;
      loading = true;
      try {
        const { runs: available } = await runtimeRuns();
        const id = available.some((item) => item.id === selectedId) ? selectedId : available[0]?.id;
        const detail = id ? await runtimeRun(id) : null;
        if (!disposed) {
          setRuns(available); setRun(detail); setPollError("");
          if (selectedId !== (id ?? "")) setSelectedId(id ?? "");
          if (detail?.status !== "running") setCancelling(false);
        }
      } catch (cause) {
        if (!disposed) setPollError(cause instanceof Error ? cause.message : "Stato dei test non disponibile.");
      } finally { loading = false; }
    }
    void load();
    const timer = window.setInterval(() => void load(), 2000);
    document.addEventListener("visibilitychange", load);
    return () => { disposed = true; window.clearInterval(timer); document.removeEventListener("visibilitychange", load); };
  }, [selectedId, revision]);

  const active = runs.find((item) => item.status === "running") ?? (run?.status === "running" ? run : undefined);
  const chosen = Object.values(selections) as RuntimeSelection[];
  const valid = chosen.length > 0 && chosen.every((item) => Boolean(item.identifier?.trim() || item.card_id));
  const update = (kind: RuntimeKind, value: RuntimeSelection) => setSelections((current) => ({ ...current, [kind]: value }));

  async function start() {
    setBusy(true); setError("");
    try {
      const value = await startRuntimeRun(chosen);
      setRun(value); setSelectedId(value.id); setRevision((n) => n + 1);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Avvio non riuscito."); setRevision((n) => n + 1); }
    finally { setBusy(false); }
  }
  async function cancel() {
    if (!active) return;
    setBusy(true); setError("");
    try { await cancelRuntimeRun(active.id); setCancelling(true); setRevision((n) => n + 1); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Interruzione non riuscita."); }
    finally { setBusy(false); }
  }

  return <section className="prov-tests" aria-label="Test dei provider">
    <section className="card">
      <div className="card-head"><h2>Cosa provare</h2><div className="card-aside">niente viene salvato</div></div>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <fieldset disabled={busy || Boolean(active)} className="prov-picks">
        <legend className="sr-only">Provider e strumenti da provare</legend>
        {catalog?.targets.map((target) => {
          const selection = selections[target.kind];
          const fromCard = Boolean(selection && "card_id" in selection);
          return <div className="prov-pick" key={target.kind}>
            <label className="prov-pick-name"><input type="checkbox" checked={Boolean(selection)} onChange={(event) => {
              if (event.target.checked) update(target.kind, { kind: target.kind, identifier: target.identifier });
              else setSelections((current) => { const next = { ...current }; delete next[target.kind]; return next; });
            }} /><b>{target.label}</b></label>
            {selection ? <>
              <select aria-label={`Origine ${target.label}`} value={fromCard ? "card" : "identifier"}
                onChange={(event) => update(target.kind, event.target.value === "card" ? { kind: target.kind, card_id: "" } : { kind: target.kind, identifier: target.identifier })}>
                <option value="identifier">Esempio o codice</option><option value="card">Scheda salvata</option>
              </select>
              {fromCard ? <SavedCardPicker kind={target.kind} value={selection.card_id ?? ""} onChange={(id) => update(target.kind, { kind: target.kind, card_id: id })} />
                : <input aria-label={`Identificativo ${target.label}`} className="figure" value={selection.identifier ?? ""} maxLength={80}
                  placeholder={target.kind === "yahoo" ? "Ticker" : "ISIN"}
                  onChange={(event) => update(target.kind, { kind: target.kind, identifier: event.target.value.toUpperCase().trim() })} />}
            </> : <span className="muted prov-pick-off">non incluso</span>}
          </div>;
        })}
      </fieldset>
      <div className="prov-actions">
        <button type="button" className="button button-primary" disabled={!catalog || !valid || busy || Boolean(active)} onClick={() => void start()}>
          <Icon name="play" />Esegui i test scelti
        </button>
        {active ? <button type="button" className="button" disabled={busy || cancelling} onClick={() => void cancel()}>Interrompi</button> : null}
        {active ? <span className="muted" role="status">{cancelling ? "Interruzione in corso…" : "Prova in corso"}</span> : null}
      </div>
      <p className="note">Storico degli ultimi 45 giorni. Fino a 4 minuti per passo con Morningstar, 2 con gli altri, 15 in tutto; Morningstar usa una copia isolata della sessione. Puoi cambiare pagina: la prova continua.</p>
    </section>

    <section className="card">
      <div className="card-head"><h2>Ultima prova</h2>
        {runs.length ? <div className="card-aside">
          <select aria-label="Esecuzioni recenti" value={selectedId} onChange={(event) => { setSelectedId(event.target.value); setPreview(false); }}>
            {runs.map((item) => <option key={item.id} value={item.id}>{formatMoment(item.created_at)} · {RUN_STATES[item.status]}</option>)}
          </select>
        </div> : null}
      </div>
      {pollError ? <div className="error-banner" role="alert">{pollError}</div> : null}
      {!run ? <p className="muted">Nessuna prova dall’avvio del backend: le ultime 20 restano fino al riavvio.</p> : <>
        <RunOutcome run={run} catalog={catalog} />
        <div className="prov-chains">
          {groupSteps(run.steps).map(([kind, steps]) => <div className="prov-chain" key={kind}>
            <div><b>{catalog?.targets.find((target) => target.kind === kind)?.label ?? steps[0].provider}</b>
              <span className="sub">{chainSummary(steps)}</span></div>
            <div className="chain">{steps.map((step, index) => <span key={step.id} className="chain-step">
              {index ? <span className="chain-arrow" aria-hidden="true">→</span> : null}
              <span className={`stepx stepx-${stepTone(step.status)}`} title={`${step.label}: ${RUN_STATES[step.status]}`}>
                <Icon name={step.status === "passed" ? "ok" : step.status === "failed" ? "x" : "clock"} size={14} />
                {SHORT_STEPS[step.step] ?? step.label} <span className="figure">{stepNote(step)}</span>
              </span>
            </span>)}</div>
          </div>)}
        </div>
        <div className="prov-actions">
          <Link className="button button-small" to={`/diagnostics?tab=eventi&reference=${encodeURIComponent(run.id)}`}>Eventi della prova</Link>
          <a className="button button-small" href={runtimeExportUrl(run.id)} download><Icon name="download" size={12} />Report della prova</a>
          <button type="button" className="button button-small button-quiet" aria-expanded={preview} onClick={() => setPreview((value) => !value)}>
            {preview ? "Nascondi l’anteprima" : "Anteprima dei dati"}
          </button>
        </div>
        {preview ? <StepDetails run={run} catalog={catalog} /> : null}
        <p className="note">L’esito vale per gli strumenti provati, adesso. Periodo richiesto: {formatDate(run.start_date)} – {formatDate(run.end_date)}. Il report esclude cookie e credenziali.</p>
      </>}
    </section>
  </section>;
}

function stepTone(status: RuntimeState) {
  return status === "passed" ? "ok" : status === "failed" ? "ko" : status === "running" ? "run" : "na";
}

function stepNote(step: RuntimeStep) {
  if (step.status === "passed") {
    return step.duration_ms != null ? `${(step.duration_ms / 1000).toLocaleString("it-IT", { maximumFractionDigits: 1, minimumFractionDigits: 1 })} s` : "";
  }
  return ({ failed: "fallito", running: "in corso", pending: "non eseguito", not_applicable: "non applicabile", interrupted: "interrotto" } as const)[step.status];
}

function groupSteps(steps: RuntimeStep[]): [RuntimeKind, RuntimeStep[]][] {
  const groups = new Map<RuntimeKind, RuntimeStep[]>();
  for (const step of steps) groups.set(step.kind, [...(groups.get(step.kind) ?? []), step]);
  return [...groups.entries()];
}

/** "SWDA.MI · 31 prezzi dal 19/09 al 31/10 · EUR". */
function chainSummary(steps: RuntimeStep[]) {
  const target = steps[0].target;
  const parts: string[] = [target.identifier];
  const history = steps.find((step) => step.step === "history" && step.status === "passed")?.result;
  if (history) {
    parts.push(history.first_date && history.last_date
      ? `${plural(history.count, "prezzo", "prezzi")} dal ${formatDate(history.first_date)} al ${formatDate(history.last_date)}`
      : plural(history.count, "prezzo", "prezzi"));
    if (history.currency) parts.push(history.currency);
  }
  return parts.join(" · ");
}

function RunOutcome({ run, catalog }: { run: RuntimeRun; catalog: RuntimeCatalog | null }) {
  const failed = run.steps.filter((step) => step.status === "failed");
  const done = run.steps.filter((step) => step.status === "passed" || step.status === "failed").length;
  const first = failed[0];
  const message = (code: string | null | undefined) => code ? catalog?.messages[code] : undefined;
  let tone = "ok";
  let text: ReactNode;
  if (run.status === "running") {
    tone = "run";
    text = <><b>Prova in corso:</b> {done} passi conclusi su {run.steps.length}.</>;
  } else if (run.status === "passed") {
    text = <><b>Prova riuscita.</b> {plural(run.steps.filter((step) => step.status === "passed").length, "passo riuscito", "passi riusciti")} su {run.steps.length}.</>;
  } else if (run.status === "interrupted") {
    tone = "wait";
    text = <><b>Prova interrotta</b> dopo {plural(done, "passo", "passi")} su {run.steps.length}.</>;
  } else {
    tone = "ko";
    text = <><b>Prova fallita: {plural(failed.length, "passo fallito", "passi falliti")} su {run.steps.length}.</b>{" "}
      {message(run.error_code) ?? (first ? `${first.label} (${first.provider}): ${message(first.result?.code) ?? "controllo non riuscito."}` : "Errore durante la prova.")}</>;
  }
  return <div className={`runtime-outcome runtime-outcome-${tone}`} role="status">
    <Icon name={tone === "ok" ? "ok" : tone === "ko" ? "x" : "clock"} size={16} />
    <span>{text}</span>
  </div>;
}

function StepDetails({ run, catalog }: { run: RuntimeRun; catalog: RuntimeCatalog | null }) {
  return <ol className="prov-details">
    {run.steps.filter((step) => step.result).map((step) => {
      const result = step.result!;
      return <li key={step.id}>
        <b>{step.label}</b> <span className="muted">· {step.provider} · {step.target.identifier} · {RUN_STATES[step.status]}</span>
        <PriceValidationDetails data={result} />
        {result.code ? <p>{catalog?.messages[result.code] ?? "Controllo non riuscito."}</p> : null}
        {step.status === "passed" && step.step !== "session" ? <p className="muted">{plural(result.count, "elemento", "elementi")}
          {result.currency ? ` · ${result.currency}` : ""}{result.security_id ? ` · listing ${result.security_id}` : ""}{result.exchange ? ` · ${result.exchange}` : ""}
          {result.first_date ? ` · dal ${formatDate(result.first_date)} al ${formatDate(result.last_date)}` : ""}</p> : null}
        {step.step === "session" && step.status === "passed" ? <p className="muted">Sessione preparata; l’accesso ai dati è verificato dai passi successivi.</p> : null}
        {step.step === "holdings" && step.status === "passed" ? <p className="muted">Le righe ricevute non garantiscono che la composizione sia completa.</p> : null}
        {result.preview.length || result.traceback.length
          ? <pre className="diag-json">{JSON.stringify(result.preview.length ? result.preview : result.traceback, null, 2)}</pre> : null}
      </li>;
    })}
  </ol>;
}
