import { useEffect, useRef, useState } from "react";

import { importFactorCsv, previewFactorImport } from "../../api/factors";
import Icon from "../../components/ui/Icon";
import SidePanel from "../../components/ui/SidePanel";
import { FREQUENCIES, HEDGING, SERIES_KINDS, SERIES_UNITS, isIndexKind } from "../../lib/factors";
import { errorMessage, formatDate, formatInteger } from "../../lib/format";
import type { FactorImportPreview, FactorImportRequest, FactorMetadata, FactorSeries, SeriesKind, SeriesUnit } from "../../types/factors";
import { detectFormat, readValue, unitSentence } from "./model";

const INITIAL: FactorMetadata = {
  name: "", kind: "macro_change", frequency: "daily", unit: "basis_points", currency: "EUR",
  quotation_currency: null, hedging: "not_applicable", hedge_currency: null, source: "",
  source_url: null, notes: "",
};

/** Le unità ammesse per un tipo di serie (come le controlla il backend). */
function unitsFor(kind: SeriesKind): SeriesUnit[] {
  if (isIndexKind(kind)) return ["index_points"];
  return kind === "macro_change" ? ["basis_points", "percent", "decimal"] : ["percent", "decimal"];
}

/**
 * Importa una serie da CSV, o una nuova revisione di una serie importata: i campi
 * a sinistra, l'anteprima sotto con il valore com'è nel file e come lo legge l'app.
 * L'anteprima si ricalcola da sola poco dopo l'ultima modifica; si salva solo
 * l'anteprima che si vede.
 */
export default function ImportPanel({ existing, onSaved, onClose }: {
  existing: FactorSeries | null;
  onSaved: (series: FactorSeries) => void | Promise<void>;
  onClose: () => void;
}) {
  const [metadata, setMetadata] = useState<FactorMetadata>(existing?.metadata ?? INITIAL);
  const [csv, setCsv] = useState("");
  const [fileName, setFileName] = useState("");
  const [delimiter, setDelimiter] = useState<"," | ";">(",");
  const [decimal, setDecimal] = useState<"." | ",">(".");
  const [preview, setPreview] = useState<FactorImportPreview | null>(null);
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const fileRead = useRef(0);
  const ticket = useRef(0);
  const locked = Boolean(existing);

  const payload: FactorImportRequest = {
    metadata, csv_text: csv, delimiter, decimal_separator: decimal,
    series_id: existing?.id, expected_revision: existing?.current_revision?.id,
  };
  const ready = Boolean(csv.trim() && metadata.name.trim() && metadata.source.trim() && /^[A-Z]{3}$/.test(metadata.currency)
    && (metadata.hedging !== "hedged" || /^[A-Z]{3}$/.test(metadata.hedge_currency ?? "")));
  const key = JSON.stringify(payload);

  useEffect(() => {
    const current = ++ticket.current;
    setPreview(null);
    setError("");
    if (!ready) { setChecking(false); return; }
    setChecking(true);
    const timer = window.setTimeout(() => {
      previewFactorImport(JSON.parse(key) as FactorImportRequest)
        .then((result) => { if (current === ticket.current) setPreview(result); })
        .catch((cause) => { if (current === ticket.current) setError(errorMessage(cause)); })
        .finally(() => { if (current === ticket.current) setChecking(false); });
    }, 400);
    return () => window.clearTimeout(timer);
  }, [key, ready]);

  function update(patch: Partial<FactorMetadata>) { setMetadata((old) => ({ ...old, ...patch })); }

  function setContent(text: string) {
    setCsv(text);
    const format = detectFormat(text);
    setDelimiter(format.delimiter);
    setDecimal(format.decimal);
  }

  async function readFile(file?: File) {
    const sequence = ++fileRead.current;
    setError("");
    if (!file) return;
    if (file.size > 2_000_000) { setError("Il file supera 2 MB."); return; }
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
      if (fileRead.current === sequence) { setFileName(file.name); setContent(text); }
    } catch { if (fileRead.current === sequence) setError("Il file deve essere un CSV UTF-8."); }
  }

  async function save() {
    if (!preview) return;
    setSaving(true);
    setError("");
    try { await onSaved(await importFactorCsv({ ...payload, preview_digest: preview.digest })); }
    catch (cause) { setError(errorMessage(cause)); setSaving(false); }
  }

  const warnings = (preview?.warnings ?? []).filter((warning) => !warning.startsWith("Percentuali convertite"));
  return <SidePanel title={existing ? `Nuova revisione · ${existing.metadata.name}` : "Importa una serie da CSV"} onClose={onClose} wide focusField
    footer={<>
      <button type="button" className="button button-primary" disabled={!preview || checking || saving} onClick={() => void save()}>
        {saving ? "Salvataggio…" : existing ? "Salva la nuova revisione" : "Salva come nuova serie"}</button>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button>
    </>}>
    <div className="panel-form fd-import" role="region" aria-label="Importazione CSV">
      {existing ? <p className="small muted">Carica l'intero storico aggiornato: la revisione di oggi resta consultabile e le configurazioni fissate su di essa non cambiano. Per cambiare valuta o definizione crea una nuova serie.</p> : null}
      <div className="card">
        <div className="form-grid">
          <label className="field-stack compact-field fd-wide"><span>File</span>
            <input type="file" accept=".csv,text/csv" aria-label="File CSV UTF-8" onChange={(event) => void readFile(event.target.files?.[0])} />
            <small>{fileName ? `${fileName} · ` : ""}Due colonne, date e value; date ISO (per i mesi anche 2025-01). Separatore e decimali si riconoscono dal file.</small></label>
          <label className="field-stack compact-field fd-wide"><span>Nome</span>
            <input required maxLength={160} value={metadata.name} placeholder="Ad esempio Spread BTP–Bund 10 anni" onChange={(event) => update({ name: event.target.value })} /></label>
          <label className="field-stack compact-field"><span>Che cos'è</span>
            <select value={metadata.kind} disabled={locked} onChange={(event) => {
              const kind = event.target.value as SeriesKind;
              const units = unitsFor(kind);
              update({ kind, unit: units.includes(metadata.unit) ? metadata.unit : units[0],
                hedging: ["etf_proxy", "total_return_index", "price_index"].includes(kind) ? "unknown" : "not_applicable", hedge_currency: null });
            }}>{Object.entries(SERIES_KINDS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label className="field-stack compact-field"><span>Unità dei valori</span>
            <select value={metadata.unit} disabled={locked} onChange={(event) => update({ unit: event.target.value as SeriesUnit })}>
              {unitsFor(metadata.kind).map((unit) => <option key={unit} value={unit}>{SERIES_UNITS[unit]}</option>)}</select></label>
          <label className="field-stack compact-field"><span>Valuta</span>
            <input required maxLength={3} pattern="[A-Z]{3}" disabled={locked} value={metadata.currency} onChange={(event) => update({ currency: event.target.value.toUpperCase() })} /></label>
          <label className="field-stack compact-field"><span>Frequenza</span>
            <select value={metadata.frequency} disabled={locked} onChange={(event) => update({ frequency: event.target.value as FactorMetadata["frequency"] })}>
              {Object.entries(FREQUENCIES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label className="field-stack compact-field fd-wide"><span>Fonte dei dati</span>
            <input required maxLength={200} value={metadata.source} placeholder="Ad esempio Banca d'Italia, file personale" onChange={(event) => update({ source: event.target.value })} /></label>
        </div>
        <details className="fold fd-more">
          <summary><h3>Altri dettagli</h3><span className="fold-aside">copertura, collegamento, note, formato del file</span></summary>
          <div className="form-grid">
            <label className="field-stack compact-field"><span>Valuta di quotazione</span>
              <input maxLength={3} pattern="[A-Z]{3}" disabled={locked} placeholder="facoltativa" value={metadata.quotation_currency ?? ""} onChange={(event) => update({ quotation_currency: event.target.value.toUpperCase() || null })} /></label>
            <label className="field-stack compact-field"><span>Copertura valutaria</span>
              <select value={metadata.hedging} disabled={locked} onChange={(event) => update({ hedging: event.target.value as FactorMetadata["hedging"], hedge_currency: null })}>
                {Object.entries(HEDGING).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
            {metadata.hedging === "hedged" ? <label className="field-stack compact-field"><span>Valuta di copertura</span>
              <input required pattern="[A-Z]{3}" maxLength={3} disabled={locked} value={metadata.hedge_currency ?? ""} onChange={(event) => update({ hedge_currency: event.target.value.toUpperCase() || null })} /></label> : null}
            <label className="field-stack compact-field"><span>Collegamento alla fonte</span>
              <input type="url" placeholder="facoltativo" value={metadata.source_url ?? ""} onChange={(event) => update({ source_url: event.target.value || null })} /></label>
            <label className="field-stack compact-field"><span>Separatore delle colonne</span>
              <select value={delimiter} onChange={(event) => setDelimiter(event.target.value as "," | ";")}><option value=",">Virgola</option><option value=";">Punto e virgola</option></select></label>
            <label className="field-stack compact-field"><span>Separatore dei decimali</span>
              <select value={decimal} onChange={(event) => setDecimal(event.target.value as "." | ",")}><option value=".">Punto (1.5)</option><option value=",">Virgola (1,5)</option></select></label>
            <label className="field-stack compact-field fd-wide"><span>Note sulla metodologia</span>
              <textarea rows={2} maxLength={3000} value={metadata.notes} onChange={(event) => update({ notes: event.target.value })} /></label>
            <label className="field-stack compact-field fd-wide"><span>Contenuto CSV</span>
              <textarea aria-label="Contenuto CSV" className="fd-csv" wrap="off" spellCheck={false} rows={5} value={csv} placeholder={"date,value\n2025-01-02,100\n2025-01-03,100.01"}
                onChange={(event) => { ++fileRead.current; setContent(event.target.value); }} />
              <small>Si riempie leggendo il file; puoi anche incollare qui le righe.</small></label>
          </div>
        </details>
      </div>
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      <section className="card fd-preview" aria-label="Anteprima importazione">
        <div className="card-head"><h2>Anteprima</h2>
          <div className="card-aside">{preview ? <span className="figure">{formatInteger(preview.observations)} valori{preview.missing ? ` e ${formatInteger(preview.missing)} mancanti` : ""} · {formatDate(preview.start_date)} – {formatDate(preview.end_date)}</span>
            : checking ? "lettura del file…" : null}</div></div>
        {preview ? <>
          <table className="data-table data-table-compact">
            <thead><tr><th>Data</th><th className="num">Nel file</th><th className="num">Come lo leggo</th></tr></thead>
            <tbody>{preview.sample.map((point, index) => <tr key={`${point.date}-${index}`}>
              <td className="small figure">{formatDate(point.date)}</td>
              <td className="num">{preview.sample_source[index] || "vuoto"}</td>
              <td className="num">{readValue(point.value, preview.stored_unit)}</td>
            </tr>)}</tbody>
          </table>
          <div className="verdict neutral"><Icon name="help" size={16} /><span>{unitSentence(metadata.kind, metadata.unit)}</span></div>
          {warnings.map((warning) => <p key={warning} className="note">{warning}</p>)}
        </> : <p className="small muted">{ready ? (checking ? "Lettura in corso…" : "Correggi il file o i campi per vedere l'anteprima.") : "Scegli il file e scrivi nome e fonte: l'anteprima mostra come si leggono i valori prima di salvare."}</p>}
      </section>
    </div>
  </SidePanel>;
}
