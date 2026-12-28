import { useEffect, useMemo, useState, type FormEvent } from "react";

import { getHoldingSnapshot, getInstrumentCard, selectHoldingSnapshot, updateInstrumentCard } from "../../api/instruments";
import SegmentedControl from "../../components/SegmentedControl";
import TextField from "../../components/TextField";
import Bars from "../../components/ui/Bars";
import Icon from "../../components/ui/Icon";
import { Card, MeasureStrip } from "../../components/ui/Layout";
import { Pill } from "../../components/ui/Pill";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage, formatDate, formatInteger, formatPercent, formatWeight } from "../../lib/format";
import type { HoldingSnapshot, HoldingsDownloadPolicy, InstrumentCardDetail } from "../../types/instrument";
import InstrumentExposure from "./InstrumentExposure";
import { EMPTY_HOLDINGS_FORM, type HoldingsFormState, analyzeSnapshot, normalizedLabel, snapshotExposureDescription } from "./model";

const FIRST_ROWS = 10;
const MORE_ROWS = 50;
const ALL = "";

const POLICIES: { value: HoldingsDownloadPolicy; label: string }[] = [
  { value: "enabled", label: "Attivo" },
  { value: "paused", label: "In pausa" },
  { value: "not_applicable", label: "Non previsto" },
];

function snapshotSource(snapshot: Pick<HoldingSnapshot, "source_type" | "provider">) {
  if (snapshot.source_type === "manual_csv") return "CSV del gestore";
  if (snapshot.source_type === "morningstar") return "Morningstar";
  return snapshot.provider || snapshot.source_type;
}

const snapshotDate = (snapshot: HoldingSnapshot) => String(snapshot.as_of || snapshot.fetched_at || "").slice(0, 10);

/**
 * La composizione di un ETF o di un fondo: una fascia con titoli, società,
 * liquidità, prime dieci e la composizione in uso; l'esposizione per classe;
 * settori, paesi e macroregioni affiancati; i titoli con ricerca e filtri; gli
 * aggiornamenti in una card aperta, con il download e le composizioni salvate.
 */
export default function InstrumentComposition({ card, isAdmin, downloading, onRefresh, onCardChange }: {
  card: InstrumentCardDetail;
  isAdmin: boolean;
  /** Un download della composizione in corso, anche dalla testata. */
  downloading: boolean;
  /** Scarica o carica una composizione; vero se è andata. */
  onRefresh: (form: HoldingsFormState) => Promise<boolean>;
  onCardChange: (card: InstrumentCardDetail) => void;
}) {
  const [snapshot, setSnapshot] = useState<HoldingSnapshot | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [updating, setUpdating] = useState(false);
  const [query, setQuery] = useState("");
  const [sector, setSector] = useState(ALL);
  const [country, setCountry] = useState(ALL);
  const [shown, setShown] = useState(FIRST_ROWS);
  const selectedId = card.selected_snapshot_id;

  useEffect(() => {
    if (!selectedId) { setSnapshot(null); return; }
    let current = true;
    getHoldingSnapshot(card.id, selectedId).then((value) => { if (current) setSnapshot(value); })
      .catch((reason) => { if (current) setError(errorMessage(reason)); });
    return () => { current = false; };
  }, [card.id, selectedId]);
  useEffect(() => { setShown(FIRST_ROWS); }, [query, sector, country, selectedId]);

  const analysis = useMemo(() => snapshot ? analyzeSnapshot(snapshot) : null, [snapshot]);
  const rows = useMemo(() => [...(snapshot?.rows ?? [])].sort((a, b) => (b.weight_pct ?? -1) - (a.weight_pct ?? -1)), [snapshot]);
  const sectors = useMemo(() => options(rows.map((row) => row.sector)), [rows]);
  const countries = useMemo(() => options(rows.map((row) => row.country)), [rows]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return rows.filter((row) =>
      (!sector || normalizedLabel(row.sector) === sector)
      && (!country || normalizedLabel(row.country) === country)
      && (!needle || [row.name, row.symbol, row.isin].some((value) => value?.toLowerCase().includes(needle))));
  }, [rows, query, sector, country]);
  const topTen = rows.slice(0, 10).reduce((sum, row) => sum + (row.weight_pct ?? 0), 0);
  const maxWeight = Math.max(...rows.map((row) => row.weight_pct ?? 0), 0.0001);
  const policy = card.holdings_download_policy ?? "enabled";
  const selected = card.holding_snapshots.find((item) => item.is_selected) ?? card.selected_snapshot ?? null;

  async function run(action: () => Promise<void>) {
    setBusy(true); setError(""); setMessage("");
    try { await action(); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  const changePolicy = (holdings_download_policy: HoldingsDownloadPolicy) => run(async () => {
    onCardChange(await updateInstrumentCard(card.id, { holdings_download_policy }));
    setMessage("Impostazione download della composizione salvata.");
  });
  const useSnapshot = (id: string) => run(async () => {
    setSnapshot(await selectHoldingSnapshot(card.id, id));
    onCardChange(await getInstrumentCard(card.id));
    setMessage("Composizione in uso aggiornata: analisi e portafogli usano questa.");
  });

  return <div className="instrument-composition">
    {error ? <div className="error-banner">{error}</div> : null}
    {message ? <div className="status-banner">{message}</div> : null}
    {snapshot && analysis ? <MeasureStrip items={[
      { label: "Titoli", value: formatInteger(snapshot.rows.length), detail: "righe della composizione" },
      { label: "Società", value: formatPercent(analysis.companyWeight, 1), detail: `${formatInteger(analysis.companyCount)} righe` },
      { label: "Liquidità e valute", value: formatPercent(analysis.currencyWeight, 1), detail: `${formatInteger(analysis.currencyCount)} righe` },
      { label: "Prime dieci", value: formatPercent(topTen, 1), detail: "del fondo" },
      { label: "Composizione", value: snapshotDate(snapshot) ? formatDate(snapshotDate(snapshot)) : "—",
        detail: `${snapshotSource(snapshot)} · in uso nelle analisi` },
    ]} /> : null}

    <InstrumentExposure card={card} isAdmin={isAdmin} onCardChange={onCardChange} />

    {snapshot && analysis ? <>
      <div className="grid-3">
        <Card title="Settori"><Bars label="Settori" items={analysis.sectorExposure.map(toBar)} empty="Settori non disponibili." /></Card>
        <Card title="Paesi"><Bars label="Paesi" items={analysis.countryExposure.map(toBar)} empty="Paesi non disponibili." /></Card>
        <Card title="Macroregioni"><Bars label="Macroregioni" items={analysis.regionExposure.map(toBar)}
          empty="Macroregioni non disponibili per questa composizione." />
          <p className="chart-note">{snapshotExposureDescription(snapshot)} Le stesse barre della Composizione del portafoglio, che somma
            queste ripartizioni sul peso di ogni fondo.</p></Card>
      </div>

      <Card title="Titoli del fondo" aside={<span>{formatInteger(rows.length)} righe · per peso</span>}>
        <div className="toolbar holdings-toolbar">
          <label className="field-stack compact-field holdings-search"><span>Cerca</span>
            <input type="search" value={query} placeholder="Nome, ticker o ISIN del titolo" onChange={(event) => setQuery(event.target.value)} />
          </label>
          <label className="field-stack compact-field"><span>Settore</span>
            <select value={sector} onChange={(event) => setSector(event.target.value)}>
              <option value={ALL}>Tutti</option>
              {sectors.map((item) => <option key={item}>{item}</option>)}
            </select>
          </label>
          <label className="field-stack compact-field"><span>Paese</span>
            <select value={country} onChange={(event) => setCountry(event.target.value)}>
              <option value={ALL}>Tutti</option>
              {countries.map((item) => <option key={item}>{item}</option>)}
            </select>
          </label>
        </div>
        {filtered.length ? <table className="data-table holdings-table">
          <thead><tr><th className="num">#</th><th>Titolo</th><th>ISIN</th><th>Paese</th><th>Settore</th><th>Peso</th><th className="num" /></tr></thead>
          <tbody>{filtered.slice(0, shown).map((row, index) => <tr key={row.id ?? `${row.position}-${row.symbol}-${row.name}-${index}`}>
            <td className="num muted">{rows.indexOf(row) + 1}</td>
            <td><strong>{row.name || "n.d."}</strong>{row.symbol ? <span className="sub">{row.symbol}</span> : null}</td>
            <td className="figure small">{row.isin || "—"}</td>
            <td>{row.country || "—"}</td>
            <td>{row.sector || "—"}</td>
            <td><span className="weight-cell"><span className="track"><span style={{ width: `${Math.max((row.weight_pct ?? 0) / maxWeight * 100, 1)}%` }} /></span></span></td>
            <td className="num">{row.weight_pct == null ? "n.d." : formatPercent(row.weight_pct, 2)}</td>
          </tr>)}</tbody>
        </table> : <p className="empty-state">Nessun titolo con questi filtri.</p>}
        <div className="table-foot">
          <span>{formatInteger(Math.min(shown, filtered.length))} di {formatInteger(filtered.length)} titoli</span>
          {filtered.length > shown ? <button type="button" className="button button-small" onClick={() => setShown((value) => value + MORE_ROWS)}>
            Mostra altri {Math.min(MORE_ROWS, filtered.length - shown)}</button> : null}
        </div>
      </Card>
    </> : selectedId ? <Card><p className="empty-state">Carico la composizione…</p></Card> : null}

    <Card title="Aggiornamenti della composizione" aside={<>
      <span>Download</span>
      <SegmentedControl small ariaLabel="Download della composizione" value={policy}
        onChange={(value) => { if (isAdmin && value !== policy) void changePolicy(value as HoldingsDownloadPolicy); }}
        options={POLICIES.map((item) => ({ ...item, disabled: !isAdmin || busy }))} />
      {isAdmin ? <button type="button" className="button button-small" disabled={downloading} onClick={() => setUpdating(true)}>
        <Icon name="refresh" />Aggiorna composizione</button> : null}
    </>}>
      <p className="card-lead">{policy === "enabled"
        ? "Morningstar aggiorna la composizione ogni trimestre e le Automazioni la scaricano da sole."
        : policy === "paused"
          ? "Download sospeso: analisi e portafogli usano la composizione in uso con la sua data."
          : "Questo strumento non ha una composizione da scaricare."} Un CSV del gestore si carica comunque.</p>
      {card.holding_snapshots.length ? <table className="data-table">
        <thead><tr><th>Data</th><th>Fonte</th><th className="num">Righe</th><th className="num">Peso totale</th><th>Stato</th><th className="num" /></tr></thead>
        <tbody>{card.holding_snapshots.map((item) => <tr key={item.id}>
          <td className="figure">{snapshotDate(item) ? formatDate(snapshotDate(item)) : "—"}</td>
          <td>{snapshotSource(item)}</td>
          <td className="num">{formatInteger(item.rows_count)}</td>
          <td className="num">{item.weight_sum == null ? "n.d." : formatWeight(item.weight_sum)}</td>
          <td>{item.status === "ok" ? <Pill tone="measured">completa</Pill>
            : item.status === "partial" ? <Pill tone="estimate">parziale</Pill>
              : <Pill tone="estimate">{item.status === "error" ? "errore" : "da verificare"}</Pill>}</td>
          <td className="num">{item.id === selected?.id ? <Pill tone="neutral">in uso</Pill>
            : isAdmin ? <button type="button" className="button button-small button-quiet" disabled={busy}
              onClick={() => void useSnapshot(item.id)}>Usa questa</button> : null}</td>
        </tr>)}</tbody>
      </table> : <p className="empty-state">Nessuna composizione salvata.</p>}
    </Card>

    {updating ? <HoldingsPanel card={card} policy={policy} downloading={downloading} onClose={() => setUpdating(false)}
      onSubmit={async (form) => { if (await onRefresh(form)) setUpdating(false); }} /> : null}
  </div>;
}

function toBar(item: { label: string; weight: number }) {
  return { label: item.label, weight_pct: item.weight };
}

function options(values: Array<string | null | undefined>) {
  return [...new Set(values.map(normalizedLabel))].filter((value) => value !== "Non classificato");
}

/** Aggiorna composizione: da Morningstar o da un CSV del gestore. */
function HoldingsPanel({ card, policy, downloading, onClose, onSubmit }: {
  card: InstrumentCardDetail;
  policy: HoldingsDownloadPolicy;
  downloading: boolean;
  onClose: () => void;
  onSubmit: (form: HoldingsFormState) => Promise<void>;
}) {
  const [form, setForm] = useState<HoldingsFormState>(EMPTY_HOLDINGS_FORM);
  const patch = (value: Partial<HoldingsFormState>) => setForm((current) => ({ ...current, ...value }));
  const csv = form.source_type === "manual_csv";
  const blocked = !csv && policy !== "enabled";
  const last = card.selected_snapshot?.as_of;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!blocked) void onSubmit(form);
  }

  return <SidePanel title="Aggiorna composizione" onClose={onClose}>
    <form className="panel-form" onSubmit={submit}>
      <SegmentedControl ariaLabel="Fonte della composizione" value={form.source_type}
        onChange={(value) => patch({ source_type: value as HoldingsFormState["source_type"] })}
        options={[{ value: "morningstar", label: "Morningstar" }, { value: "manual_csv", label: "CSV del gestore" }]} />
      {csv ? <div className="form-grid">
        <TextField label="Nome file" value={form.file_name} onChange={(file_name) => patch({ file_name })} />
        <label className="field-stack compact-field wide-field"><span>CSV della composizione</span>
          <textarea value={form.csv_text} rows={8} onChange={(event) => patch({ csv_text: event.target.value })} />
        </label>
      </div> : <div className="form-grid">
        <div className="field-stack compact-field">
          <TextField label="Identificativo" value={form.symbol} onChange={(symbol) => patch({ symbol })} />
          <small>Vuoto: quello della scheda</small>
        </div>
        <TextField label="Righe al massimo" type="number" value={form.limit} onChange={(limit) => patch({ limit })} />
      </div>}
      <label className="check-line">
        <input type="checkbox" checked={form.set_as_selected} onChange={(event) => patch({ set_as_selected: event.target.checked })} />
        <span>Usa subito la nuova composizione nelle analisi</span>
      </label>
      {blocked ? <p className="small warn-text">Il download è {policy === "paused" ? "in pausa" : "non previsto"} per questo strumento:
        si può caricare solo un CSV del gestore.</p>
        : <p className="small muted">Se il fondo non ha mosso un titolo dall'ultima volta non si salva un doppione
          {last ? `: resta quella del ${formatDate(String(last).slice(0, 10))}` : ""}.</p>}
      <div className="panel-form-actions">
        <button className="button button-primary" type="submit" disabled={downloading || blocked}>
          {csv ? "Carica composizione" : "Scarica composizione"}</button>
        <button className="button button-quiet" type="button" onClick={onClose}>Annulla</button>
      </div>
    </form>
  </SidePanel>;
}
