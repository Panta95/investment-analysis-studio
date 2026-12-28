import { useState } from "react";

import { importCma, inspectCma, previewCma } from "../../api/construction";
import SidePanel from "../../components/ui/SidePanel";
import { errorMessage, formatDate, formatNumber, formatPercent } from "../../lib/format";
import type { CmaEdition, CmaImportInput, CmaImportPreview } from "../../types/construction";

const COLUMNS = { name: "Nome classe", compound: "Rendimento composto", arithmetic: "Rendimento aritmetico", volatility: "Volatilità", correlation: "Prima correlazione" };

/**
 * L'importazione di un'edizione J.P. Morgan EUR (solo amministratore), nel
 * pannello laterale: file, data dei dati, per Excel foglio e colonne, poi
 * l'anteprima da controllare e la conferma.
 */
export default function ImportPanel({ onSaved, onClose }: { onSaved: (edition: CmaEdition) => void; onClose: () => void }) {
  const [input, setInput] = useState<CmaImportInput>({ filename: "", content_base64: "", as_of: "", columns: {} });
  const [sheets, setSheets] = useState<string[]>([]);
  const [sample, setSample] = useState<string[][]>([]);
  const [preview, setPreview] = useState<CmaImportPreview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ready = Boolean(input.as_of && input.content_base64);

  function change(patch: Partial<CmaImportInput>) { setInput((current) => ({ ...current, ...patch })); setPreview(undefined); setError(""); }

  async function fileChanged(file?: File) {
    setInput((current) => ({ ...current, filename: "", content_base64: "", sheet: undefined, columns: {} }));
    setPreview(undefined); setSheets([]); setSample([]); setError("");
    if (!file) return;
    if (file.size > 6 * 1024 * 1024) { setError("Scegli un file fino a 6 MiB."); return; }
    setBusy(true);
    try {
      const base64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      setInput((current) => ({ ...current, filename: file.name, content_base64: base64, sheet: undefined, columns: {} }));
    } catch { setError("Impossibile leggere il file."); } finally { setBusy(false); }
  }

  async function run(action: () => Promise<void>) {
    setBusy(true); setError("");
    try { await action(); } catch (currentError) { setError(errorMessage(currentError)); } finally { setBusy(false); }
  }

  const footer = preview
    ? <><button type="button" className="button button-primary" disabled={busy} onClick={() => void run(async () => onSaved(await importCma({ ...input, preview_token: preview.preview_token })))}>Conferma e conserva edizione</button>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button></>
    : <><button type="button" className="button button-primary" disabled={busy || !ready} onClick={() => void run(async () => { setPreview(undefined); setPreview(await previewCma(input)); })}>{busy ? "Lettura…" : "Leggi e mostra l'anteprima"}</button>
      <button type="button" className="button button-quiet" onClick={onClose}>Annulla</button></>;

  return <SidePanel title="Importa un'edizione" wide onClose={onClose} footer={footer}>
    <div className="panel-form" aria-label="Importazione CMA" role="region">
      <p className="small muted">La matrice ufficiale J.P. Morgan in euro, Excel o PDF testuale. Controlla data e valori prima di conservarla. <a href="https://am.jpmorgan.com/us/en/asset-management/institutional/insights/portfolio-insights/ltcma/" target="_blank" rel="noreferrer">Apri la fonte</a></p>
      <div className="grid-2">
        <label className="field-stack">File
          <input aria-label="Matrice CMA" type="file" accept=".xlsx,.pdf" disabled={busy} onChange={(event) => void fileChanged(event.target.files?.[0])} /></label>
        <label className="field-stack">Data dei dati
          <input type="date" required value={input.as_of} disabled={busy} onChange={(event) => change({ as_of: event.target.value })} /></label>
      </div>
      {input.filename.toLowerCase().endsWith(".xlsx") ? <details className="fold">
        <summary>Foglio e colonne Excel</summary>
        <div className="fold-body panel-form">
          <div className="hint-row">
            <label className="field-stack">Foglio
              <select value={input.sheet ?? ""} onChange={(event) => change({ sheet: event.target.value })}>
                <option value="">Automatico</option>{sheets.map((sheet) => <option key={sheet}>{sheet}</option>)}
              </select></label>
            <button type="button" className="button button-small" disabled={busy || !ready}
              onClick={() => void run(async () => { const result = await inspectCma(input); setSheets(result.sheets); setSample(result.rows); if (!input.sheet && result.selected_sheet) change({ sheet: result.selected_sheet }); })}>
              Leggi fogli e intestazioni</button>
          </div>
          <div className="grid-3">{Object.entries(COLUMNS).map(([key, label]) => <label key={key} className="field-stack">Colonna {label}
            <input placeholder="automatica, es. B" value={input.columns?.[key] ?? ""} onChange={(event) => change({ columns: { ...input.columns, [key]: event.target.value } })} /></label>)}</div>
          {sample.length ? <div className="table-wrap lab-scroll" tabIndex={0} role="region" aria-label="Celle iniziali del foglio">
            <table className="data-table data-table-compact"><tbody>{sample.map((row, index) => <tr key={index}><th>{index + 1}</th>{row.map((cell, column) => <td key={column}>{cell}</td>)}</tr>)}</tbody></table>
          </div> : null}
        </div>
      </details> : null}
      {error ? <div className="error-banner" role="alert">{error}</div> : null}
      {preview ? <>
        <div className="recap"><b>{preview.data.name}</b><span className="small muted">dati al {formatDate(preview.data.as_of)} · EUR, nominali, prima dei costi · orizzonte 10–15 anni</span></div>
        <div className="table-wrap lab-scroll" role="region" tabIndex={0} aria-label="Valori CMA estratti">
          <table className="data-table data-table-compact">
            <thead><tr><th>Classe</th><th className="num">Composto</th><th className="num">Aritmetico</th><th className="num">Volatilità</th><th>Uso</th></tr></thead>
            <tbody>{preview.data.assets.map((asset) => <tr key={asset.id}><td>{asset.name}</td>
              <td className="num figure">{formatPercent(asset.compound_pct)}</td><td className="num figure">{formatPercent(asset.arithmetic_pct)}</td>
              <td className="num figure">{formatPercent(asset.volatility_pct)}</td>
              <td className="small">{asset.group === "excluded" ? "esclusa" : asset.group === "inflation" ? "inflazione" : "investibile"}</td></tr>)}</tbody>
          </table>
        </div>
        <details className="fold"><summary>Correlazioni estratte</summary>
          <div className="table-wrap lab-scroll" tabIndex={0} role="region" aria-label="Matrice di correlazione importata">
            <table className="data-table data-table-compact"><thead><tr><th>Classe</th>{preview.data.assets.map((asset) => <th key={asset.id}>{asset.name}</th>)}</tr></thead>
              <tbody>{preview.data.correlation.map((row, index) => <tr key={index}><th>{preview.data.assets[index].name}</th>{row.map((value, column) => <td key={column} className="num figure">{formatNumber(value, 2)}</td>)}</tr>)}</tbody></table>
          </div></details>
        {preview.matrix_min_eigenvalue < -1e-10 ? <p className="warn-text small">La matrice completa arrotondata non è semidefinita positiva. Si conservano i dati originali: le classi usate si verificano prima di ogni calcolo e le rettifiche oltre 0,005 si rifiutano.</p> : null}
        {preview.warnings.map((warning) => <p key={warning} className="small muted">{warning}</p>)}
      </> : null}
    </div>
  </SidePanel>;
}
