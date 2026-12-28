import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import {
  addManualPrice,
  addPriceExclusion,
  deleteManualPrice,
  getPriceSeries,
  getPriceSources,
  removePriceExclusion
} from "../../api/prices";
import { useConfirm } from "../../components/ConfirmDialog";
import DecimalField from "../../components/DecimalField";
import SegmentedControl from "../../components/SegmentedControl";
import TextField from "../../components/TextField";
import LineChart, { type ChartHighlight } from "../../components/charts/LineChart";
import type { ChartRow } from "../../components/charts/chartUtils";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import { MoreMenu } from "../../components/ui/Menu";
import { Pill } from "../../components/ui/Pill";
import SidePanel, { PanelFormActions } from "../../components/ui/SidePanel";
import { shiftIsoDate, todayIsoDate } from "../../lib/dates";
import { errorMessage, formatDate, formatInteger, formatNumber, formatTime } from "../../lib/format";
import { validManualPrice } from "../../lib/manualPrice";
import { parseDecimal } from "../../lib/transactionEntry";
import type { InstrumentCardDetail } from "../../types/instrument";
import type { PriceSeriesProvider, PriceSeriesResponse, PriceSource, PriceSourcesResponse } from "../../types/market";

const PRICE = "Prezzo";
const PERIODS = [{ value: "1y", label: "1A" }, { value: "3y", label: "3A" }, { value: "max", label: "Max" }];
const PERIOD_YEARS: Record<string, number> = { "1y": 1, "3y": 3 };

function signedPct(value: number) {
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${formatNumber(Math.abs(value), 1)} %`;
}

function lastAttempt(source: PriceSource) {
  if (!source.last_attempt_at) return "—";
  const at = new Date(source.last_attempt_at);
  const day = at.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit" });
  const ok = source.last_attempt_status !== "error";
  return `${day} ${formatTime(source.last_attempt_at)} · ${ok ? "riuscito" : "non riuscito"}`;
}

/**
 * La linguetta Prezzi: in una fascia la fonte in uso, la copertura, l'ultimo
 * prezzo, i salti da verificare e gli esclusi; sotto la serie aperta con la
 * revisione dei salti, le fonti in tabella e, per obbligazioni e certificati, i
 * prezzi scritti a mano. Escludere un giorno non cancella il prezzo scaricato.
 */
export default function PricesTab({ card, isAdmin, reloadKey, onChanged }: {
  card: InstrumentCardDetail;
  isAdmin: boolean;
  /** Cambia quando la testata ha aggiornato i prezzi: si rileggono fonti e serie. */
  reloadKey: number;
  /** Dopo un'esclusione o un prezzo manuale: quotazione e avvisi della scheda. */
  onChanged: () => void;
}) {
  const confirm = useConfirm();
  const manualKind = card.instrument_type === "bond" || card.instrument_type === "certificate";
  const [sources, setSources] = useState<PriceSourcesResponse | null>(null);
  const [provider, setProvider] = useState<PriceSeriesProvider | null>(null);
  const [series, setSeries] = useState<PriceSeriesResponse | null>(null);
  const [manual, setManual] = useState<PriceSeriesResponse | null>(null);
  const [period, setPeriod] = useState("3y");
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [adding, setAdding] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let current = true;
    getPriceSources(card.id).then((value) => {
      if (!current) return;
      setSources(value);
      setProvider((chosen) => chosen && value.sources.some((source) => source.provider === chosen && source.row_count)
        ? chosen
        : value.in_use ?? value.sources.find((source) => source.row_count)?.provider ?? value.sources[0]?.provider ?? null);
    }).catch((reason) => { if (current) setError(errorMessage(reason)); });
    return () => { current = false; };
  }, [card.id, reloadKey, version]);

  useEffect(() => {
    if (!provider) { setSeries(null); return; }
    let current = true;
    getPriceSeries(card.id, provider).then((value) => { if (current) setSeries(value); })
      .catch((reason) => { if (current) { setSeries(null); setError(errorMessage(reason)); } });
    return () => { current = false; };
  }, [card.id, provider, reloadKey, version]);

  const manualSource = sources?.sources.find((source) => source.provider === "manual");
  const showManual = manualKind || Boolean(manualSource?.row_count);
  useEffect(() => {
    if (!showManual) { setManual(null); return; }
    let current = true;
    getPriceSeries(card.id, "manual").then((value) => { if (current) setManual(value); }).catch(() => undefined);
    return () => { current = false; };
  }, [card.id, showManual, reloadKey, version]);

  const refresh = useCallback(() => { setVersion((value) => value + 1); onChanged(); }, [onChanged]);

  const inUse = sources?.sources.find((source) => source.in_use) ?? null;
  const candidates = (series?.candidates ?? []).filter((candidate) => !dismissed.has(candidate.trade_date));
  const exclusions = series?.exclusions ?? [];

  const { rows, highlights } = useMemo(() => {
    const points = series?.points ?? [];
    if (!points.length) return { rows: [] as ChartRow[], highlights: [] as ChartHighlight[] };
    const last = points[points.length - 1].trade_date;
    const marked = [...candidates.map((item) => item.trade_date), ...exclusions.map((item) => item.trade_date)];
    let start = PERIOD_YEARS[period] ? shiftIsoDate(last, { years: PERIOD_YEARS[period] }) : points[0].trade_date;
    // Un salto da verificare fuori dal periodo allarga la finestra: deve vedersi.
    for (const day of marked) if (day < start) start = day;
    const shown = points.filter((point) => point.trade_date >= start);
    const raw = new Map(shown.map((point) => [point.trade_date, point.price ?? null]));
    return {
      rows: shown.map((point) => ({ date: point.trade_date, [PRICE]: point.excluded ? null : point.price ?? null })),
      highlights: [
        ...exclusions.map((item) => ({ date: item.trade_date, tone: "excluded" as const, value: raw.get(item.trade_date) ?? undefined,
          title: `Escluso · ${formatDate(item.trade_date)}` })),
        ...candidates.map((item) => ({ date: item.trade_date, tone: "warn" as const,
          title: `Da verificare · ${formatDate(item.trade_date)} · ${signedPct(item.pct_change)}` })),
      ],
    };
  }, [series, period, candidates, exclusions]);

  async function act(action: () => Promise<unknown>, done: string) {
    setBusy(true); setError(""); setMessage("");
    try { await action(); setMessage(done); refresh(); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  async function removeManual(day: string) {
    const confirmed = await confirm({
      title: "Elimina prezzo manuale",
      message: `Il prezzo del ${formatDate(day)} esce dalla serie manuale. Le altre fonti non cambiano.`,
      confirmLabel: "Elimina",
    });
    if (confirmed) await act(() => deleteManualPrice(card.id, day), `Prezzo manuale del ${formatDate(day)} eliminato.`);
  }

  const providerOptions = (sources?.sources ?? []).filter((source) => source.row_count)
    .map((source) => ({ value: source.provider, label: source.provider === "manual" ? "Manuale" : source.label }));
  const unit = card.instrument_type === "bond" ? "Corso" : "Prezzo";
  const manualPoints = [...(manual?.points ?? [])].reverse();

  return <div className="instrument-prices">
    {error ? <div className="error-banner">{error}</div> : null}
    {message ? <div className="status-banner">{message}</div> : null}
    <MeasureStrip items={[
      { label: "Fonte in uso", value: inUse?.label ?? "nessuna", detail: inUse?.symbol ?? "nessun prezzo salvato" },
      { label: "Copertura", value: inUse?.min_date ? `dal ${formatDate(inUse.min_date)}` : "—",
        detail: inUse ? `${formatInteger(inUse.row_count)} prezzi giornalieri` : null },
      { label: "Ultimo prezzo", value: inUse?.max_date ? formatDate(inUse.max_date) : "—",
        detail: inUse?.last_attempt_at ? `aggiornato il ${lastAttempt(inUse)}` : null },
      { label: "Da verificare", value: <span className={candidates.length ? "warn-text" : undefined}>{candidates.length}</span>,
        detail: "salti sospetti" },
      { label: "Esclusi", value: inUse?.excluded_count ?? exclusions.length, detail: "fuori dai calcoli" },
    ]} />

    <Card title="Serie dei prezzi" className="price-series-card" aside={<>
      {providerOptions.length > 1 ? <SegmentedControl small ariaLabel="Fonte della serie" value={provider ?? ""}
        onChange={(value) => { setMessage(""); setError(""); setProvider(value as PriceSeriesProvider); }} options={providerOptions} /> : null}
      <SegmentedControl small ariaLabel="Periodo della serie" value={period} onChange={setPeriod} options={PERIODS} />
    </>}>
      {highlights.length ? <div className="quote-legend">
        {candidates.length ? <span><i className="legend-ring legend-ring-warn" />Da verificare</span> : null}
        {exclusions.length ? <span><i className="legend-ring legend-ring-excluded" />Escluso: la linea lo scavalca</span> : null}
      </div> : null}
      {!series ? <div className="empty-chart">{provider ? "Carico la serie…" : "Nessun prezzo salvato: aggiorna i prezzi dalla testata."}</div>
        : rows.length ? <LineChart data={rows} symbols={[PRICE]} highlights={highlights} bridgeGaps />
          : <div className="empty-chart">Nessun prezzo in questa fonte.</div>}
      <div className="price-review">
        <div>
          <span className="label">Da verificare</span>
          {candidates.length ? candidates.map((item) => <div className="review-row" key={item.trade_date}>
            <b className="figure">{formatDate(item.trade_date)}</b>
            <span className="figure warn-text">{signedPct(item.pct_change)}</span>
            <span className="small muted">prezzo {formatNumber(item.price)}
              {item.prev_price != null ? ` · prima ${formatNumber(item.prev_price)}` : ""}
              {item.next_price != null ? `, dopo ${formatNumber(item.next_price)}` : item.reason === "ultimo-punto" ? " · ultimo punto" : ""}</span>
            {isAdmin ? <span className="review-actions">
              <button type="button" className="button button-small button-quiet" disabled={busy}
                onClick={() => setDismissed((current) => new Set(current).add(item.trade_date))}>Ignora</button>
              <button type="button" className="button button-small button-primary" disabled={busy || !provider}
                onClick={() => void act(() => addPriceExclusion(card.id, { provider: provider!, trade_date: item.trade_date,
                  reason: `salto ${signedPct(item.pct_change)}` }), `Prezzo del ${formatDate(item.trade_date)} escluso dai calcoli.`)}>Escludi</button>
            </span> : null}
          </div>) : <p className="empty-state">Nessun salto sospetto nella serie.</p>}
        </div>
        <div>
          <span className="label">Esclusi</span>
          {exclusions.length ? exclusions.map((item) => <div className="review-row" key={item.trade_date}>
            <b className="figure">{formatDate(item.trade_date)}</b>
            <span className="small muted">{item.reason || "escluso"}</span>
            {isAdmin ? <span className="review-actions">
              <button type="button" className="button button-small" disabled={busy || !provider}
                onClick={() => void act(() => removePriceExclusion(card.id, provider!, item.trade_date),
                  `Prezzo del ${formatDate(item.trade_date)} ripristinato.`)}>Ripristina</button>
            </span> : null}
          </div>) : <p className="empty-state">Nessun prezzo escluso.</p>}
        </div>
      </div>
      <p className="chart-note">Escludere un giorno non cancella il prezzo scaricato: lo tiene fuori da rendimenti, volatilità,
        ribasso e valorizzazione, resiste ai nuovi scaricamenti e si annulla con Ripristina. "Ignora" lo nasconde solo fino alla
        prossima visita.</p>
    </Card>

    <div className="grid-2">
      <Card title="Fonti dei prezzi" aside={<span>vale il prezzo più recente</span>}>
        {sources?.sources.length ? <table className="data-table price-sources">
          <thead><tr><th>Fonte</th><th className="num">Prezzi</th><th>Periodo</th><th>Ultimo tentativo</th><th /></tr></thead>
          <tbody>{sources.sources.map((source) => <tr key={source.provider}>
            <td><strong>{source.provider === "manual" ? "Manuale" : source.label}</strong><span className="sub">{source.provider === "manual" ? "scritti a mano" : source.symbol}</span></td>
            <td className="num">{formatInteger(source.row_count)}</td>
            <td className="small">{source.min_date ? source.min_date === source.max_date ? formatDate(source.min_date)
              : `${formatDate(source.min_date)} – ${formatDate(source.max_date)}` : "—"}</td>
            <td className="small">{source.provider === "manual" ? "—" : lastAttempt(source)}</td>
            <td>{source.in_use ? <Pill tone="measured">in uso</Pill> : <Pill tone="neutral">{source.provider === "manual" ? "ripiego" : "riserva"}</Pill>}
              {source.analysis ? <> <Pill tone="info" title="La serie con i dividendi reinvestiti di Confronto, benchmark, regressioni e fattori">analisi</Pill></> : null}</td>
          </tr>)}</tbody>
        </table> : <p className="empty-state">{sources ? "Nessuna fonte con prezzi per questa scheda." : "Carico le fonti…"}</p>}
        <p className="chart-note">{manualKind
          ? "Le fonti hanno la precedenza: un prezzo manuale vale dopo il loro ultimo prezzo, o se nessuna ne ha."
          : "Il valore usa il prezzo più recente fra le fonti; a pari data vale l'ordine della tabella. Le analisi usano la serie più lunga fra quelle aggiornate, senza mescolare fonti."}</p>
      </Card>
      {showManual ? <Card title="Prezzi manuali" aside={isAdmin ? <button type="button" className="button button-small" onClick={() => setAdding(true)}>
        <Icon name="plus" />Aggiungi prezzo</button> : null}>
        <p className="card-lead">Il ripiego quando nessuna fonte copre il titolo: fuori dal MOT, senza ticker Yahoo o scaduto da oltre
          dieci anni.</p>
        {manualPoints.length ? <table className="data-table">
          <thead><tr><th>Data</th><th className="num">{card.instrument_type === "bond" ? "Corso (per 100)" : "Prezzo"}</th><th>Nota</th><th /></tr></thead>
          <tbody>{manualPoints.map((point) => <tr key={point.trade_date}>
            <td className="figure">{formatDate(point.trade_date)}</td>
            <td className="num">{formatNumber(point.price, 2)}</td>
            <td className={point.note ? "manual-price-note" : "muted"}>{point.note ?? "—"}</td>
            <td className="num">{isAdmin ? <MoreMenu label={`Azioni · prezzo del ${formatDate(point.trade_date)}`}
              items={[{ label: "Elimina prezzo", danger: true, onSelect: () => void removeManual(point.trade_date) }]} /> : null}</td>
          </tr>)}</tbody>
        </table> : <p className="empty-state">Nessun prezzo scritto a mano.</p>}
      </Card> : <Card title="Come si legge">
        <div className="small muted prose-tight">
          <p>Un salto è sospetto quando il prezzo si muove molto in un giorno e torna indietro il giorno dopo: è quasi sempre un
            errore della fonte, non un movimento di mercato.</p>
          <p>L'aggiornamento parte da solo ogni sera dalle Automazioni; "Aggiorna prezzi" in alto lo anticipa. "Riscarica tutto lo
            storico" è nel suo menu.</p>
        </div>
      </Card>}
    </div>

    {adding ? <ManualPricePanel card={card} unit={unit} inUse={inUse} inUseSeries={inUse && series?.provider === inUse.provider ? series : null}
      onClose={() => setAdding(false)}
      onSaved={(text) => { setAdding(false); setMessage(text); setError(""); refresh(); }} /> : null}
  </div>;
}

/** Aggiungi un prezzo manuale: data e corso, e quale prezzo varrà quel giorno. */
function ManualPricePanel({ card, unit, inUse, inUseSeries, onClose, onSaved }: {
  card: InstrumentCardDetail;
  unit: string;
  inUse: PriceSource | null;
  inUseSeries: PriceSeriesResponse | null;
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const [day, setDay] = useState(() => todayIsoDate());
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const bond = card.instrument_type === "bond";
  const label = bond ? "Prezzo (es. 98,75)" : "Prezzo (es. 120,90)";
  const sourcePrice = inUse && inUse.provider !== "manual"
    ? inUseSeries?.points.find((point) => point.trade_date === day && !point.excluded)?.price ?? null
    : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    const price = parseDecimal(value);
    if (!day || !Number.isFinite(price) || !validManualPrice(String(price), card.instrument_type)) {
      setError("Inserisci data e prezzo validi per il prezzo manuale.");
      return;
    }
    setSaving(true); setError("");
    try {
      const result = await addManualPrice(card.id, { trade_date: day, price, note: note.trim() || undefined });
      onSaved(["Prezzo manuale registrato.", ...(result.warnings ?? [])].join(" "));
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSaving(false); }
  }

  return <SidePanel title="Prezzo manuale" onClose={onClose} focusField>
    <form className="panel-form" onSubmit={submit}>
      <div className="form-grid">
        <TextField label="Data" type="date" value={day} onChange={setDay} />
        <DecimalField label={label} name="manual-price" value={value} onChange={setValue}
          hint={bond ? `${unit} secco per 100 di nominale` : "euro per pezzo"} />
      </div>
      <label className="field-stack">
        <span>Nota <small className="muted">facoltativa</small></span>
        <input name="manual-price-note" value={note} maxLength={200} placeholder="Es. dalla contabile del 12/03"
          onChange={(event) => setNote(event.target.value)} />
      </label>
      {inUse && inUse.provider !== "manual" ? <div className="recap">
        <div><span className="muted">{inUse.label} quel giorno</span><span className="figure">{sourcePrice != null ? formatNumber(sourcePrice, 2) : "nessun prezzo"}</span></div>
        <div><b>Prezzo che vale</b><b>{sourcePrice != null ? inUse.label
          : !inUse.max_date || day > inUse.max_date ? "questo manuale" : `la serie di ${inUse.label}`}</b></div>
      </div> : null}
      <p className="small muted">Il manuale è l'ultimo della fila: vale dopo l'ultimo prezzo delle fonti, o se nessuna ne ha.
        {inUse?.max_date ? ` ${inUse.label} arriva al ${formatDate(inUse.max_date)}.` : ""}</p>
      {error ? <div className="error-banner">{error}</div> : null}
      <PanelFormActions submit="Registra prezzo" disabled={saving} onCancel={onClose} />
    </form>
  </SidePanel>;
}

